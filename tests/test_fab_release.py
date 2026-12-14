"""tools/fab_stock.py (classification, offline) and tools/fab_report.py (report and manifest) on synthetic data."""
import importlib.util
import json
import subprocess
import sys
import types
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
spec = importlib.util.spec_from_file_location("fab_stock", TOOLS / "fab_stock.py")
fs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fs)

A = types.SimpleNamespace(thin=2.0, max_lead_days=30, alt={})
ROW = {"refs": ["U1"], "qty": 1, "mpn": "ABC123-TR", "maker": "M", "lcsc": "C1", "value": "", "footprint": "", "need": 6}


def j(stock, mpn="ABC123-TR", found=True, **kw):
    return {"source": "jlc", "checked": "t", "found": found, "code": "C1", "mpn": mpn, "stock": stock,
            "breaks": [(1, 0.5), (100, 0.4)], "currency": "USD", "library": "expand", **kw}


def d(stock, lead=None, found=True, cur="USD", life="Active"):
    return {"source": "dist", "checked": "t", "found": found, "stock": stock, "lead_days": lead,
            "breaks": [(1, 1.0)], "currency": cur, "lifecycle": life}


def test_same_pn():
    assert fs.same_pn("LTC7891RUFDM#PBF", "LTC7891RUFDM#TRPBF")
    assert fs.same_pn("2.54-2*5P2.54 mm pitch header", "2.54-2*5P")
    assert not fs.same_pn("RC0402FR-0710KL", "RC0402FR-0710RL")


def test_buckets_and_results():
    r = fs.assess(ROW, A, j(1000), None, None)
    assert (r["bucket"], r["result"], r["source_used"], r["unit_price"]) == ("jlc_stock", "PASS", "JLC", 0.5)
    r = fs.assess(ROW, A, j(2), d(100), d(0, found=False))
    assert (r["bucket"], r["result"], r["source_used"]) == ("global_sourcing", "WARN", "DigiKey")
    assert "single_source" in r["flags"]
    r = fs.assess(ROW, A, j(0), d(0, lead=180), d(0, found=False))
    assert (r["bucket"], r["result"]) == ("lead_time", "FAIL") and "long_lead" in r["flags"]
    r = fs.assess(ROW, A, {"source": "jlc", "checked": "t", "found": False}, d(0, found=False), d(0, found=False))
    assert (r["bucket"], r["result"]) == ("not_found", "FAIL")
    r = fs.assess(ROW, A, j(1000, mpn="OTHER99", lcsc_mismatch=True), None, None)
    assert r["result"] == "FAIL" and "lcsc_mismatch" in r["flags"]


def test_alternate_turns_fail_into_warn():
    a = types.SimpleNamespace(thin=2.0, max_lead_days=30, alt={fs.norm("ABC123-TR"): {"Alt MPN": "ABC124", "Note": "ok"}})
    r = fs.assess(ROW, a, j(0), d(0, lead=180), d(0, found=False))
    assert r["result"] == "WARN" and "ABC124" in r["notes"]


def test_usd_preferred_over_other_currency():
    r = fs.assess(ROW, A, j(0), d(100, cur="USD"), {**d(100, cur="SGD"), "breaks": [(1, 0.01)]})
    assert r["source_used"] == "DigiKey" and r["currency"] == "USD"


def test_report_and_manifest(tmp_path):
    pkg = tmp_path / "pkg"; pkg.mkdir()
    for n in ("b-gerbers.zip", "bom-jlc.csv", "cpl-jlc.csv", "FAB_NOTES.md"):
        (pkg / n).write_text(n)
    board = tmp_path / "b.kicad_pcb"; board.write_text("(kicad_pcb)")
    line = fs.assess(ROW, A, j(0), d(0, lead=180), d(0, found=False))
    stock = {"summary": {"created_utc": "2026-01-01T00:00:00Z", "boards": 5, "attrition": 0.1, "attrition_min": 5,
                         "lines": 1, "buckets": {"lead_time": 1}, "results": {"PASS": 0, "WARN": 0, "FAIL": 1},
                         "jlc_extended_lines": 0, "parts_cost": {}, "no_price_lines": 1}, "lines": [line]}
    (pkg / "stock_price_2026-01-01.json").write_text(json.dumps(stock))
    r = subprocess.run([sys.executable, "-I", str(TOOLS / "fab_report.py"), str(pkg), "--board", str(board),
                        "--stock", str(pkg / "stock_price_2026-01-01.json")], capture_output=True, text=True)
    assert r.returncode == 2, r.stdout + r.stderr
    rep = (pkg / "FAB_REPORT.md").read_text()
    assert "result=FAIL" in rep and "ABC123-TR" in rep and "status=generated" in rep
    man = (pkg / "MANIFEST.sha256").read_text().splitlines()
    assert len(man) == 5 and not any("FAB_REPORT" in m for m in man)
