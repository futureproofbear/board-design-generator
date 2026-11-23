"""DRC as a gate: run KiCad's DRC on a board and fail on violations and unconnected items.

    python -I tools/drc_gate.py BOARD.kicad_pcb [--only TYPE[,TYPE]] [--ignore TYPE[,TYPE]]
                                [--severity error|warning] [--refill] [--json OUT.json] [--cli PATH]

Runs `kicad-cli pcb drc --format json` (kicad-cli from env KICAD_CLI, else on PATH), then counts violations
by type (KiCad's "type" key, for example clearance, courtyards_overlap, diff_pair_gap_out_of_range) and the
unconnected items. --only limits the count to those types (and skips the unconnected count unless
"unconnected" is listed); --ignore drops types, for findings the design has waived in its deviations register
(cite the entry in the stages file comment). Severity: errors only by default; --severity warning counts both.
--refill refills zones first (stale fills give false clearance findings). Exit 1 when anything is counted.

KiCad must not have the board open, and only one KiCad process should run at a time.
"""
import argparse
import collections
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("board")
    ap.add_argument("--only")
    ap.add_argument("--ignore")
    ap.add_argument("--severity", choices=("error", "warning"), default="error")
    ap.add_argument("--refill", action="store_true")
    ap.add_argument("--json")
    ap.add_argument("--cli", help="path to kicad-cli (else env KICAD_CLI, else PATH)")
    o = ap.parse_args()
    cli = o.cli or os.environ.get("KICAD_CLI") or shutil.which("kicad-cli")
    if not cli:
        sys.exit("kicad-cli not found: set KICAD_CLI")
    out = Path(o.json) if o.json else Path(tempfile.mkdtemp()) / "drc.json"
    cmd = [cli, "pcb", "drc", "--format", "json", "--severity-all", "-o", str(out), o.board]
    if o.refill:
        cmd.insert(3, "--refill-zones")
    r = subprocess.run(cmd, capture_output=True, text=True)
    if not out.exists():
        sys.exit(f"kicad-cli failed ({r.returncode}): {r.stderr.strip()[-400:]}")
    d = json.loads(out.read_text(encoding="utf-8"))
    sev = {"error"} if o.severity == "error" else {"error", "warning"}
    only = set(o.only.split(",")) if o.only else None
    ignore = set(o.ignore.split(",")) if o.ignore else set()
    cnt = collections.Counter()
    for v in d.get("violations", []):
        t = v.get("type", "?")
        if v.get("severity") in sev and t not in ignore and (only is None or t in only):
            cnt[t] += 1
    unc = [u for u in d.get("unconnected_items", []) if u.get("severity", "error") in sev]
    if (only is None or "unconnected" in only) and "unconnected" not in ignore:
        if unc:
            cnt["unconnected"] = len(unc)
    for t, n in cnt.most_common():
        print(f"{t}: {n}")
    total = sum(cnt.values())
    print(f"DRC GATE {'FAIL' if total else 'PASS'}: {total} counted ({o.severity} and above"
          f"{', only ' + o.only if o.only else ''}{', ignoring ' + o.ignore if o.ignore else ''})")
    sys.exit(1 if total else 0)


if __name__ == "__main__":
    main()
