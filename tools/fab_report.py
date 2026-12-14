#!/usr/bin/env python3
"""Write the fab report and the manifest for one board release (standard library only).

    python3 tools/fab_report.py PACKAGE --board BOARD.kicad_pcb --stock PACKAGE/stock_price_<date>.json
        [--ready fab_ready.json] [--drc DRC_SUMMARY.txt] [--layout-pass REPORT.md] [--quote QUOTE.json]
        [--title "Board B P3"] [--owner LOGIN] [--vendor JLCPCB]

PACKAGE is the folder tools/fab_outputs.py wrote for one vendor (gerber zip, bom-*.csv, cpl-*.csv, FAB_NOTES.md),
with the stock snapshot from tools/fab_stock.py in it. Writes into PACKAGE:

  MANIFEST.sha256  sha256 of every file in the package except FAB_REPORT.md, MANIFEST.sha256 and signoff.md:
                   the exact file set a sign-off approves. Its own sha256 is the "manifest digest".
  FAB_REPORT.md    generated (doc header status=generated): board, commit and file hash, readiness results
                   (fab_ready --json, DRC summary, layout pass report), rules the vendor must confirm, parts
                   availability by bucket with every line that is not PASS, cost with the source and date of each
                   number, the result. Its first line after the header is a machine-readable marker:
                   <!-- fab: board=<path> board_commit=<sha> board_sha256=<sha> manifest=<digest>
                        stock_utc=<time> result=PASS|FAIL -->
                   which kaki_check reads.

--quote: JSON written by whoever read the quote: {"vendor", "source", "date", "boards", "currency", "pcb",
"assembly", "parts", "shipping", "lead_days", "notes"}; any value may be null. Without it the report says the
bare-board and assembly price is still to be quoted.

Exit 2 when the result is FAIL (a readiness FAIL, a stock FAIL, or a missing package file), 0 otherwise.
"""
import argparse
import datetime as dt
import glob
import hashlib
import json
import os
import subprocess
import sys

SKIP = {"FAB_REPORT.md", "MANIFEST.sha256", "signoff.md"}
REQUIRED = [("*-gerbers.zip", "Gerber zip"), ("bom-*.csv", "BOM"), ("cpl-*.csv", "placement file"),
            ("FAB_NOTES.md", "fab notes"), ("stock_price_*.json", "stock and price snapshot")]


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def git_commit(path):
    d = os.path.dirname(os.path.abspath(path))
    r = subprocess.run(["git", "-C", d, "log", "-1", "--format=%H", "--", os.path.abspath(path)],
                       capture_output=True, text=True)
    return r.stdout.strip() or "uncommitted"


def money(v, cur):
    return "-" if v is None else "%s %.2f" % (cur or "", v)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("package")
    ap.add_argument("--board", required=True)
    ap.add_argument("--stock", required=True)
    ap.add_argument("--ready"); ap.add_argument("--drc"); ap.add_argument("--layout-pass"); ap.add_argument("--quote")
    ap.add_argument("--title"); ap.add_argument("--owner", default="unassigned"); ap.add_argument("--vendor", default="JLCPCB")
    a = ap.parse_args()
    P = a.package
    fails, warns = [], []

    missing = [what for pat, what in REQUIRED if not glob.glob(os.path.join(P, pat))]
    fails += ["package has no %s" % m for m in missing]

    files = sorted(os.path.relpath(p, P).replace(os.sep, "/") for p in glob.glob(os.path.join(P, "**", "*"), recursive=True)
                   if os.path.isfile(p) and os.path.basename(p) not in SKIP)
    with open(os.path.join(P, "MANIFEST.sha256"), "w", encoding="utf-8", newline="\n") as f:
        for rel in files:
            f.write("%s  %s\n" % (sha(os.path.join(P, rel)), rel))
    digest = sha(os.path.join(P, "MANIFEST.sha256"))

    commit, bsha = git_commit(a.board), sha(a.board)
    st = json.load(open(a.stock, encoding="utf-8"))
    S, lines = st["summary"], st["lines"]
    if S["results"]["FAIL"]:
        fails.append("%d BOM line(s) FAIL the stock check" % S["results"]["FAIL"])
    if S["results"]["WARN"]:
        warns.append("%d BOM line(s) WARN in the stock check" % S["results"]["WARN"])

    ready = json.load(open(a.ready, encoding="utf-8")) if a.ready else None
    if ready is None:
        warns.append("no fab_ready result given (--ready)")
    else:
        fails += ["fab_ready %s: %s" % (r["check"], r["message"]) for r in ready if r["status"] == "FAIL"]
    quote = json.load(open(a.quote, encoding="utf-8")) if a.quote else None
    result = "FAIL" if fails else "PASS"
    board_rel = os.path.relpath(os.path.abspath(a.board), os.path.abspath(P)).replace(os.sep, "/")

    o = []
    w = o.append
    w('<!-- doc: title="Fab report: %s" status=generated date=%s owner=%s -->' % (
        a.title or os.path.basename(a.board), dt.date.today().isoformat(), a.owner))
    w("<!-- fab: board=%s board_commit=%s board_sha256=%s manifest=%s stock_utc=%s result=%s -->" % (
        board_rel, commit, bsha, digest, S["created_utc"], result))
    w("# Fab report: %s\n" % (a.title or os.path.basename(a.board)))
    w("Generated by `tools/fab_report.py` on %s UTC. Do not edit: re-run it.\n" % dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M"))
    w("**Result: %s**%s\n" % (result, "" if not fails else " (" + "; ".join(fails) + ")"))
    w("## Release\n")
    w("| Item | Value |\n|---|---|")
    w("| Board file | `%s` |" % board_rel)
    w("| Board commit | `%s` |" % commit)
    w("| Board file sha256 | `%s` |" % bsha)
    w("| Vendor | %s |" % a.vendor)
    w("| Boards | %d (attrition %.0f %%, at least %d extra per passive line) |" % (S["boards"], 100 * S["attrition"], S["attrition_min"]))
    w("| Files (MANIFEST.sha256) | %d |" % len(files))
    w("| Manifest digest | `%s` |" % digest)
    w("| Stock snapshot | `%s`, %s |" % (os.path.basename(a.stock), S["created_utc"]))
    w("\nA sign-off approves this manifest digest. Any change to the board or to a file here changes it, and the sign-off no longer applies.\n")

    w("## Readiness\n")
    if ready:
        w("From `fab_ready.py --json`:\n")
        w("| Check | Status | Message |\n|---|---|---|")
        for r in ready:
            w("| %s | %s | %s |" % (r["check"], r["status"], r["message"].replace("|", "/")))
        confirm = [it for r in ready if r["check"] == "rules" and r["status"] == "WARN" for it in r.get("items", [])]
        w("\n**Rules beyond the vendor's file, for the vendor to confirm in writing:** %s\n" % (", ".join(confirm) or "none"))
    else:
        w("No `fab_ready.py --json` result was given.\n")
    if a.drc:
        w("DRC summary (`%s`):\n\n```\n%s\n```\n" % (os.path.basename(a.drc), open(a.drc, encoding="utf-8").read().strip()[:4000]))
    if a.layout_pass:
        w("Layout pass report: `%s`\n" % os.path.relpath(os.path.abspath(a.layout_pass), os.path.abspath(P)).replace(os.sep, "/"))

    w("## Parts availability\n")
    w("%d lines. Buckets: %s. Results: %d PASS, %d WARN, %d FAIL.\n" % (
        S["lines"], ", ".join("%s %d" % kv for kv in sorted(S["buckets"].items())),
        S["results"]["PASS"], S["results"]["WARN"], S["results"]["FAIL"]))
    w("Sources: JLCPCB parts search (public, no sign-in), DigiKey API v4 and Mouser API v1 for lines JLC cannot fill. "
      "Each line's time is in the snapshot CSV. JLC's API has no Global Sourcing, pre-order or lead-time calls.\n")
    bad = [l for l in lines if l["result"] != "PASS"]
    if bad:
        w("| Result | Bucket | Part number | Refs | Need | JLC stock | DigiKey | Mouser | Flags and notes |\n|---|---|---|---|---|---|---|---|---|")
        for l in sorted(bad, key=lambda l: (l["result"] != "FAIL", l["bucket"])):
            w("| %s | %s | %s | %s | %d | %s | %s | %s | %s |" % (
                l["result"], l["bucket"], l["mpn"], l["refs"], l["need"],
                "-" if l["jlc_stock"] is None else l["jlc_stock"],
                "-" if l["digikey_stock"] is None else "%s%s" % (l["digikey_stock"], " (%s d lead)" % l["digikey_lead_days"] if l["digikey_lead_days"] else ""),
                "-" if l["mouser_stock"] is None else "%s%s" % (l["mouser_stock"], " (%s d lead)" % l["mouser_lead_days"] if l["mouser_lead_days"] else ""),
                (l["flags"] + " " + l["notes"]).strip().replace("|", "/")))
        w("")
    else:
        w("Every line PASSes.\n")

    w("## Cost\n")
    w("| Item | Amount | Source |\n|---|---|---|")
    for cur, v in S["parts_cost"].items():
        w("| Parts, all boards (%d line(s) without a price) | %s | stock snapshot %s |" % (S["no_price_lines"], money(v, cur), S["created_utc"]))
    w("| JLC extended-library lines (each carries a loading fee) | %d | stock snapshot |" % S["jlc_extended_lines"])
    if quote:
        cur = quote.get("currency")
        for k, label in (("pcb", "Bare boards"), ("assembly", "Assembly"), ("parts", "Parts (quote)"), ("shipping", "Shipping")):
            if k in quote:
                w("| %s | %s | %s, %s |" % (label, money(quote.get(k), cur), quote.get("source", "?"), quote.get("date", "?")))
        tot = sum(quote.get(k) or 0 for k in ("pcb", "assembly", "parts", "shipping"))
        w("| Total quoted | %s | |" % money(tot, cur))
        if quote.get("boards"):
            w("| Per board | %s | |" % money(tot / quote["boards"], cur))
        if quote.get("lead_days"):
            w("| Lead time | %s days | %s |" % (quote["lead_days"], quote.get("source", "")))
        if quote.get("notes"):
            w("\nQuote notes: %s" % quote["notes"])
    else:
        w("| Bare boards and assembly | to be quoted | none yet: add `--quote` |")
    w("")

    w("## Files\n")
    w("Every file below is in `MANIFEST.sha256`.\n")
    for rel in files:
        w("- `%s`" % rel)
    w("")
    if warns:
        w("## Warnings\n")
        for x in warns:
            w("- " + x)
        w("")
    open(os.path.join(P, "FAB_REPORT.md"), "w", encoding="utf-8", newline="\n").write("\n".join(o) + "\n")
    print("FAB_REPORT.md: %s; manifest %s (%d files)" % (result, digest[:12], len(files)))
    for x in fails:
        print("FAIL", x)
    for x in warns:
        print("WARN", x)
    return 2 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
