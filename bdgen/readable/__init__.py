"""Readable schematics: a bdgen design drawn page by page as a person would draw it.

One A3 page per function from a unit's page plan, each circuit drawn by a recipe the way its data sheet draws it,
wires inside a page and labels only where a net leaves it; then the drawn netlist is checked pin by pin against the
design, with ERC and a drawing check (knowledge/schematic_generation.md, .claude/skills/schematic-drawing).

    python -m bdgen.readable --design <generator.py> --plan <plan.py> --out <folder>

Modules: kisch (symbols, KiCad file primitives), draw (Canvas, router, page checks, sheet writer), recipes (how a
circuit kind is drawn), pages (page composition, the recipe table, the project writer), styles (data-sheet pin
arrangements), bridge (bdgen Design -> records and groups), run (driver and checks), check_drawing (PDF-based drawing
check, runs under a Python with pymupdf), netcompare (two KiCad netlists compared). The plan interface: run.py.
"""
from .run import check, configure, draw, load_design, load_module, main  # noqa: F401
