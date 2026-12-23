import numpy as np
import pytest

from bowsim.gui import items as scene
from bowsim.gui.document import Document
from bowsim.schema.models import LumpedLoad, Section


def two_wires():
    doc = Document()
    doc.edit(lambda p: scene.add_wire(p, [((0.0, 0.0, 10.0), None), ((10.0, 0.0, 10.0), None)]))
    doc.edit(lambda p: scene.add_wire(p, [((0.0, 5.0, 10.0), None), ((10.0, 5.0, 8.0), None)]))
    return doc


def node_at(doc, *xyz):
    return next(n.id for n in doc.project.antenna.nodes if np.allclose(n.xyz, xyz))


def plan(xyz):
    return np.asarray(xyz[:2]) * 20


def test_a_node_dropped_on_another_joins_the_wires():
    doc = two_wires()
    moved, target = node_at(doc, 0, 5, 10), node_at(doc, 0, 0, 10)

    node, wire = scene.drop_target(doc.project, moved, plan, (2, 3), 9)
    assert (node, wire) == (target, None)
    assert doc.edit(lambda p: scene.drop_node(p, moved, (0, 0, 10), None, node, wire))

    assert [c.from_ for c in doc.project.antenna.conductors] == [target, target]
    assert moved not in [n.id for n in doc.project.antenna.nodes]


def test_the_other_end_of_the_same_wire_is_not_a_target():
    doc = two_wires()

    assert scene.drop_target(doc.project, node_at(doc, 0, 0, 10), plan, plan((10, 0, 10)), 9)[0] is None


def test_a_node_dropped_on_a_wire_splits_it_and_keeps_what_sits_on_it():
    doc = two_wires()

    def prepare(p):
        p.antenna.lumped_loads.append(LumpedLoad(id="r", type="resistor", conductor_id="w1", position_norm=0.8, r_ohm=50))
        p.antenna.conductors[0].sections = [Section(fraction=0.5, diameter_mm=20), Section(fraction=0.5, diameter_mm=10)]

    assert doc.edit(prepare)
    moved = node_at(doc, 0, 5, 10)
    node, wire = scene.drop_target(doc.project, moved, plan, plan((4, 0, 0)), 9)
    assert node is None and wire == ("w1", pytest.approx(0.4))

    assert doc.edit(lambda p: scene.drop_node(p, moved, (4, 0, 10), None, node, wire))

    antenna = doc.project.antenna
    wires = {c.id: c for c in antenna.conductors}
    assert wires["w1"].to == moved and wires["w3"].from_ == moved and wires["w2"].from_ == moved
    assert (antenna.feed.conductor_id, antenna.feed.position_norm) == ("w3", pytest.approx(1 / 6, abs=1e-3))
    assert (antenna.lumped_loads[0].conductor_id, antenna.lumped_loads[0].position_norm) == ("w3", pytest.approx(2 / 3, abs=1e-3))
    assert [s.diameter_mm for s in wires["w1"].sections] == [20]
    assert [round(s.fraction, 3) for s in wires["w3"].sections] == [0.167, 0.833]


def test_a_wire_drawn_from_the_middle_of_another_is_joined_to_it():
    doc = two_wires()

    assert doc.edit(lambda p: scene.add_wire(p, [((5.0, 0.0, 10.0), None), ((5.0, -5.0, 10.0), None)]))

    assert len(doc.project.antenna.conductors) == 4
    junction = node_at(doc, 5, 0, 10)
    assert sum(junction in (c.from_, c.to) for c in doc.project.antenna.conductors) == 3


def test_detaching_gives_each_wire_its_own_end():
    doc = two_wires()
    target = node_at(doc, 0, 0, 10)
    doc.edit(lambda p: scene.join_nodes(p, node_at(doc, 0, 5, 10), target))

    assert doc.edit(lambda p: scene.detach(p, target))

    first, second = doc.project.antenna.conductors
    assert first.from_ == target and second.from_ != target
    assert not doc.edit(lambda p: scene.detach(p, target))
