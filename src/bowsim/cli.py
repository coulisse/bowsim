"""Command line interface, meant for automation and tests."""

from __future__ import annotations

import argparse
import os
import platform
import sys
import time
from pathlib import Path

from bowsim import paths
from bowsim.antenna import templates
from bowsim.core_em.deck import read_deck, write_deck
from bowsim.core_em.engine import EngineError, make_engine
from bowsim.core_em.mesher import mesh
from bowsim.core_em.validator import check_project
from bowsim.schema.catalogues import BANDS, band_frequencies
from bowsim.schema.models import Project, ProjectMeta
from bowsim.schema.station import Library, adopt_old_files, load_antenna


def _frequencies(args, preset: str) -> list[float]:
    values = list(args.freq or [])
    for band in args.band or []:
        values += band_frequencies(band, preset)
    if not values:
        raise ValueError("give at least one --freq or --band")
    return values


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bowsim", description="HF antenna simulator (NEC-2 front end)")
    sub = parser.add_subparsers(dest="command", required=True)

    def command(name: str, help_text: str, project: bool = True) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_text)
        if project:
            p.add_argument("project", type=Path)
            p.add_argument("--preset", choices=["draft", "balanced", "high_accuracy"])
            p.add_argument("--freq", type=float, action="append", help="MHz, repeatable")
            p.add_argument("--band", type=int, action="append", choices=sorted(BANDS), help="metres, repeatable")
        return p

    command("validate", "check a project before simulating")
    p = command("simulate", "simulate and export the results")
    p.add_argument("--out", type=Path, default=Path("results"))
    p.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    p.add_argument("--no-convergence", action="store_true")
    p.add_argument("--elevation", type=float, default=20.0, help="elevation of the azimuth cut in the PNG")
    p.add_argument("--azimuth", type=float, default=0.0, help="azimuth of the elevation cut in the PNG")
    p = command("export-nec", "write the NEC deck of one frequency")
    p.add_argument("--out", type=Path, required=True)
    p = command("benchmark", "time draft evaluations")
    p.add_argument("--runs", type=int, default=10)
    p = command("import-nec", "convert a .nec file into a project", project=False)
    p.add_argument("source", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p = command("template", "create a project from an antenna template", project=False)
    p.add_argument("name", choices=sorted(templates.TEMPLATES))
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--height", type=float, default=10.0)
    p.add_argument("--set", action="append", default=[], metavar="PARAM=VALUE")
    args = parser.parse_args(argv)

    try:
        return _run(args)
    except (ValueError, EngineError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


def _run(args) -> int:
    if args.command == "template":
        values = {k: float(v) for k, v in (item.split("=", 1) for item in args.set)}
        antenna = templates.build(args.name, (0.0, 0.0, args.height), **values)
        Project(project_meta=ProjectMeta(name=args.name), antenna=antenna).save(args.out)
        print(f"wrote {args.out}")
        return 0
    if args.command == "import-nec":
        antenna, f_mhz, warnings = read_deck(args.source.read_text(encoding="utf-8", errors="replace"))
        Project(project_meta=ProjectMeta(name=args.source.stem), antenna=antenna).save(args.out)
        for w in warnings:
            print(f"warning: {w}")
        print(f"wrote {args.out}" + (f" (file frequency {f_mhz:g} MHz)" if f_mhz else ""))
        return 0

    adopt_old_files(paths.data_directory(), paths.documents_directory())
    project, problem = load_antenna(args.project, Library(paths.stations_directory()))
    if problem:
        print(f"warning: {problem}", file=sys.stderr)
    preset = args.preset or project.project_meta.quality_preset
    frequencies = _frequencies(args, preset)

    if args.command == "validate":
        errors = 0
        for f in frequencies:
            issues = check_project(project, f, preset)
            errors += sum(i.level == "error" for i in issues)
            print(f"{f:g} MHz: {len(issues)} issue(s)")
            for i in issues:
                print(f"  {i.level}: {i.message}")
        return 1 if errors else 0
    if args.command == "export-nec":
        if len(frequencies) != 1:
            raise ValueError("export-nec takes exactly one frequency (loads depend on frequency)")
        model = mesh(project, frequencies[0], preset)
        args.out.write_text(write_deck(model, frequencies[0], project.environment.ground_type), encoding="ascii")
        for w in model.warnings + model.assumptions:
            print(f"note: {w}")
        print(f"wrote {args.out}")
        return 0

    from bowsim.core_em import simulate as sim

    if args.command == "benchmark":
        engine = make_engine()
        f = frequencies[0]
        sim.evaluate(project, f, engine, "draft")  # warm up the Numba cache
        start = time.perf_counter()
        for _ in range(args.runs):
            result = sim.evaluate(project, f, engine, "draft")
        each = (time.perf_counter() - start) / args.runs
        cpu = platform.processor() or platform.machine()
        try:
            cpu = next(l.split(":", 1)[1].strip() for l in Path("/proc/cpuinfo").read_text().splitlines()
                       if l.startswith("model name"))
        except (OSError, StopIteration):
            pass
        print(f"CPU: {cpu} ({os.cpu_count()} logical cores)\n{result.segments} segments, "
              f"{each:.3f} s per draft evaluation, {60 / each:.0f} evaluations/min on one process")
        return 0

    from bowsim.core_em.export import export_all

    results = sim.simulate(project, frequencies, preset, args.workers, not args.no_convergence,
                           lambda done, total: print(f"{done}/{total}", file=sys.stderr))
    export_all(args.out, results, args.elevation, args.azimuth)
    for r in results:
        s, ref = r.full, r.reference
        print(f"\n{r.f_mhz:g} MHz  Z_feed {s.z_feed.real:.1f}{s.z_feed.imag:+.1f}j  SWR feed {s.swr_feed:.2f} "
              f"radio {s.swr_shack:.2f}  efficiency {100 * s.efficiency:.1f} % ({s.efficiency_db:.1f} dB)")
        print(f"  max gain {s.max_gain_dbi:.2f} dBi at {s.takeoff_deg:.0f} deg (reference {ref.max_gain_dbi:.2f}), "
              f"common mode max {s.max_common_mode_a:.3f} A, at shack {s.shack_current_a:.3f} A")
        for item in s.included:
            print(f"  included: {item['id']} ({item['method']}: {item['parts']})")
        for item in s.excluded:
            print(f"  excluded: {item['id']}: {item['reason']}")
        for w in s.warnings:
            print(f"  warning: {w}")
        for a in s.assumptions:
            print(f"  assumption: {a}")
    print(f"\nresults written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
