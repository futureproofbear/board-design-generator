"""bdgen.sim: circuit simulation for power electronics, driven from Python.

A design repo writes a test case (a netlist built from its own design values), and this package runs it,
reads the waveforms back, checks them against pass/fail limits and writes a report. Nothing here is specific
to one design. See knowledge/power_simulation.md for the method and the lessons behind it.

    from bdgen.sim import run_ltspice, Waveforms, Check, Report, blocks, models

- runner:    find and run LTspice (batch) or ngspice; read .raw files (ASCII and binary).
- waveforms: time-window statistics, final values, settling time.
- checks:    named pass/fail checks and a Markdown/JSON report.
- models:    vendor model registry (where a model comes from, its pin order, how it was checked); a FET model
             check against datasheet RDS(on), CISS and COSS.
- blocks:    netlist building blocks for things vendors do not model: a solar string fitted to its
             datasheet point, a single-pole op-amp, an ideal diode, a shunt reference.
"""
from bdgen.sim.runner import (SimulationError, SimulatorNotFound, find_ltspice, read_raw, run_ltspice,  # noqa: F401
                              run_ngspice, write_netlist)
from bdgen.sim.waveforms import Waveforms  # noqa: F401
from bdgen.sim.checks import Check, Report  # noqa: F401
from bdgen.sim import blocks, models  # noqa: F401
