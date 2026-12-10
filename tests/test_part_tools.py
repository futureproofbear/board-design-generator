"""tools/part_register.py and tools/pad_coverage.py on small synthetic fixtures."""
import csv
import hashlib
import json
import subprocess
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"


def run(tool, *args):
    return subprocess.run([sys.executable, "-I", str(TOOLS / tool), *map(str, args)], capture_output=True, text=True)


NETLIST = """(export (version "E")
  (components
    (comp (ref "U1")
      (value "X")
      (footprint "Test:QFN4"))
    (comp (ref "U2")
      (value "Y")
      (footprint "Test:QFN4")))
  (nets
    (net (code "1") (name "GND")
      (node
        (ref "U1")
        (pin "1"))
      (node (ref "U2") (pin "1")))
    (net (code "2") (name "A")
      (node (ref "U1") (pin "2"))
      (node (ref "U2") (pin "2")))
    (net (code "3") (name "B")
      (node (ref "U1") (pin "3"))
      (node (ref "U2") (pin "3"))
      (node (ref "U2") (pin "4")))
    (net (code "4") (name "unconnected-(U2-NC-Pad9)")
      (node (ref "U2") (pin "9")))))
"""

FOOTPRINT = """(footprint "QFN4"
  (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))
  (pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu"))
  (pad "3" smd rect (at 2 0) (size 1 1) (layers "F.Cu"))
  (pad "4" smd rect (at 3 0) (size 1 1) (layers "F.Cu"))
  (pad "" smd rect (at 1 1) (size 0.5 0.5) (layers "F.Paste"))
  (pad "" np_thru_hole circle (at 5 5) (size 1 1) (drill 1) (layers "*.Cu")))
"""


def fixture(tmp_path):
    lib = tmp_path / "lib" / "Test.pretty"
    lib.mkdir(parents=True)
    (lib / "QFN4.kicad_mod").write_text(FOOTPRINT, encoding="utf-8")
    net = tmp_path / "design.net"
    net.write_text(NETLIST, encoding="utf-8")
    return net, tmp_path / "lib"


def test_pad_without_pin_and_pin_without_pad(tmp_path):
    net, lib = fixture(tmp_path)
    r = run("pad_coverage.py", net, "--lib", lib)
    assert r.returncode == 1
    assert "U1 (QFN4): pads without a pin 4" in r.stdout          # a ball dropped from the pin table
    assert "U2 (QFN4): pins without a pad 9" in r.stdout           # a symbol pin the footprint lacks
    assert "unnamed" not in r.stdout


def test_allow_list_with_comma_pads(tmp_path):
    net, lib = fixture(tmp_path)
    allow = tmp_path / "allow.txt"
    allow.write_text("U1 4  # NC per table\nU2 9,7  # comment\n", encoding="utf-8")
    r = run("pad_coverage.py", net, "--lib", lib, "--allow", allow)
    assert r.returncode == 0, r.stdout
    assert "PAD COVERAGE PASS" in r.stdout


def test_register_init_update_gate(tmp_path):
    parts = tmp_path / "parts.csv"
    with parts.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["ref", "pn", "bom_package", "footprint", "footprint_status"])
        w.writerows([["U1", "PART-A", "QFN-4", "Test:QFN4", "exact"],
                     ["U2", "PART-A", "QFN-4", "Test:QFN4", "exact"],
                     ["R1", "RES-0402", "0402", "R:R_0402", "exact"]])
    reg = tmp_path / "register.csv"
    assert run("part_register.py", "init", parts, reg).returncode == 0
    rows = list(csv.DictReader(reg.open(encoding="utf-8")))
    assert {r["pn"]: r["refs"] for r in rows} == {"PART-A": "U1 U2", "RES-0402": "R1"}

    # passives: n/a; the IC still blocks the gate
    (tmp_path / "upd0.json").write_text(json.dumps({"pn": "RES-0402", "land_pattern_check": "n/a (EIA size)"}))
    assert run("part_register.py", "update", reg, tmp_path / "upd0.json").returncode == 0
    g = run("part_register.py", "gate", reg)
    assert g.returncode == 1 and "PART-A" in g.stdout and "RES-0402" not in g.stdout

    pdf = tmp_path / "pdf" / "a.pdf"
    pdf.parent.mkdir()
    pdf.write_bytes(b"%PDF-1.4 test")
    (tmp_path / "upd1.json").write_text(json.dumps({
        "pn": "PART-A", "local_file": "pdf/a.pdf", "datasheet_title_rev": "Maker A data sheet rev 1",
        "land_pattern_check": "match", "footprint_basis": "library-from-datasheet: Maker A rev 1 p9"}))
    assert run("part_register.py", "update", reg, tmp_path / "upd1.json").returncode == 0
    rows = {r["pn"]: r for r in csv.DictReader(reg.open(encoding="utf-8"))}
    assert rows["PART-A"]["sha256"] == hashlib.sha256(b"%PDF-1.4 test").hexdigest()
    assert run("part_register.py", "gate", reg).returncode == 0

    # a changed file on disk fails the gate
    pdf.write_bytes(b"%PDF-1.4 other")
    g = run("part_register.py", "gate", reg)
    assert g.returncode == 1 and "changed since recorded" in g.stdout

    md = tmp_path / "register.md"
    assert run("part_register.py", "md", reg, md).returncode == 0
    assert "Needs attention (1)" in md.read_text(encoding="utf-8")


STAGES_TOML = """
[design]
name = "fixture"

[[gate]]
stage = "requirements"
name = "requirements agreed"
signoff = "req.md"
contains = "Status: agreed"

[[gate]]
stage = "part-selection"
name = "always passes"
run = "python -c \\"import sys; sys.exit(0)\\""

[[gate]]
stage = "part-intake"
name = "fails"
run = "python -c \\"import sys; print('boom'); sys.exit(1)\\""
"""


def test_stage_gate_stops_at_first_failure(tmp_path):
    (tmp_path / "stages.toml").write_text(STAGES_TOML, encoding="utf-8")
    (tmp_path / "req.md").write_text("Status: agreed\n", encoding="utf-8")
    r = run("stage_gate.py", "status", "--design", tmp_path)
    assert r.returncode == 1
    assert "Board stage: **1 Part selection**" in r.stdout
    assert "| 2 | Part intake: symbols, pin tables, footprints | fail |" in r.stdout
    assert "| 3 | Schematic | not run |" in r.stdout
    assert "boom" in r.stdout


def test_stage_gate_signoff_and_missing_gates(tmp_path):
    (tmp_path / "stages.toml").write_text(STAGES_TOML, encoding="utf-8")
    (tmp_path / "req.md").write_text("draft\n", encoding="utf-8")
    r = run("stage_gate.py", "status", "--design", tmp_path, "--all")
    assert "Board stage: none passed" in r.stdout
    assert "| 3 | Schematic | no gates |" in r.stdout
