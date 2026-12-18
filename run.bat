@echo off
rem Starts BowSim. The NEC-2 solver (PyNEC) is installed by uv; to use an external nec2++ instead,
rem set BOWSIM_NEC2 to its full path before running this file.
cd /d "%~dp0"
uv run bowsim-gui %*
