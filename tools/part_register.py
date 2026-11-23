"""Datasheet register for a design: one row per part number, with the evidence that its footprint is right.

    python -I tools/part_register.py init   PARTS.csv REGISTER.csv
    python -I tools/part_register.py update REGISTER.csv UPDATE.json [--root DIR]
    python -I tools/part_register.py md     REGISTER.csv OUT.md
    python -I tools/part_register.py gate   REGISTER.csv [--root DIR]

init    builds the register from a placed-parts table, or adds the part numbers it does not have yet. PARTS.csv
        needs the columns ref and pn, and may have manufacturer, package (or bom_package), footprint and
        footprint_status. Existing rows keep their evidence; refs, qty, package and footprint are refreshed.
update  applies one JSON object to the row of its "pn": any register column, plus local_file (relative to
        --root, default the register's folder; several files separated by ";"), whose SHA-256 values are
        computed and stored in the same order.
md      renders the register: counts, then the parts that block the gate, then every row.
gate    exit 1 while any part needs attention: land_pattern_check not "match" (except "n/a ..." rows),
        no datasheet recorded, or a recorded local file that is missing or whose SHA-256 differs.

land_pattern_check values: match, mismatch, not done, n/a (EIA size), n/a. footprint_basis values:
custom-from-datasheet, library-from-datasheet, library-by-package-name, approx, n/a; a "match" row should
not keep the basis library-by-package-name (it was compared, so it is library-from-datasheet).
See knowledge/part_verification.md for why each column exists.
"""
import argparse
import collections
import csv
import hashlib
import io
import json
import sys
from pathlib import Path

COLS = ["pn", "manufacturer", "description", "refs", "qty", "package", "footprint", "footprint_status",
        "footprint_basis", "datasheet_title_rev", "datasheet_url", "local_file", "sha256",
        "land_pattern_check", "check_notes", "priority"]


def _read(path):
    raw = Path(path).read_bytes()
    nl = "\r\n" if b"\r\n" in raw else "\n"
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    return rows, nl


def _write(path, rows, nl="\n", cols=None):
    cols = cols or COLS
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=cols, lineterminator=nl, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({c: r.get(c, "") for c in cols})
    Path(path).write_bytes(out.getvalue().encode("utf-8"))


def _cols(rows):
    """The register's own columns first (extra columns are kept), then any standard column it lacks."""
    have = list(rows[0].keys()) if rows else []
    return have + [c for c in COLS if c not in have]


def _sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _natural(ref):
    head = ref.rstrip("0123456789")
    tail = ref[len(head):]
    return head, int(tail) if tail else 0


def cmd_init(parts_csv, reg_csv):
    parts, _ = _read(parts_csv)
    by_pn = collections.OrderedDict()
    for p in parts:
        pn = (p.get("pn") or "").strip()
        if not pn:
            continue
        by_pn.setdefault(pn, []).append(p)
    reg_path = Path(reg_csv)
    rows, nl = (_read(reg_path) if reg_path.exists() else ([], "\n"))
    have = {r["pn"]: r for r in rows}
    added = 0
    for pn, ps in by_pn.items():
        refs = sorted({p["ref"] for p in ps}, key=_natural)
        first = ps[0]
        r = have.get(pn)
        if r is None:
            r = {c: "" for c in COLS}
            r.update(pn=pn, land_pattern_check="not done", footprint_basis="library-by-package-name")
            rows.append(r)
            have[pn] = r
            added += 1
        r["refs"] = " ".join(refs)
        r["qty"] = str(len(refs))
        r["package"] = first.get("package") or first.get("bom_package") or r.get("package", "")
        r["footprint"] = first.get("footprint") or r.get("footprint", "")
        r["footprint_status"] = first.get("footprint_status") or r.get("footprint_status", "")
        if not r.get("manufacturer"):
            r["manufacturer"] = first.get("manufacturer", "")
    gone = [r["pn"] for r in rows if r["pn"] not in by_pn]
    _write(reg_path, rows, nl, _cols(rows))
    print(f"{len(rows)} rows, {added} added; not in the parts table any more: {', '.join(gone) or 'none'}")


def cmd_update(reg_csv, upd_json, root):
    rows, nl = _read(reg_csv)
    u = json.loads(Path(upd_json).read_text(encoding="utf-8"))
    hit = [r for r in rows if r["pn"] == u["pn"]]
    if len(hit) != 1:
        sys.exit(f"{u['pn']}: {len(hit)} rows in the register")
    root = Path(root) if root else Path(reg_csv).parent
    if u.get("local_file"):
        u["sha256"] = " ; ".join(_sha(root / f.strip()) for f in u["local_file"].split(";") if f.strip())
    bad = [k for k in u if k not in _cols(rows)]
    if bad:
        sys.exit(f"unknown columns: {bad}")
    hit[0].update(u)
    _write(reg_csv, rows, nl, _cols(rows))
    print(u["pn"], u.get("sha256", "")[:16], hit[0]["land_pattern_check"])


def blockers(rows, root):
    out = []
    for r in rows:
        chk = (r.get("land_pattern_check") or "").strip()
        why = []
        if chk.startswith("n/a"):
            continue
        if chk != "match":
            why.append(f"land pattern: {chk or 'not done'}")
        if not (r.get("datasheet_title_rev") or "").strip() or "MANUAL DOWNLOAD" in (r.get("local_file") or ""):
            why.append("no datasheet on file")
        lf = (r.get("local_file") or "").strip()
        if lf and "MANUAL DOWNLOAD" not in lf and not lf.lower().startswith(("held separately", "not in repo")):
            files = [f.strip() for f in lf.split(";") if f.strip()]
            shas = [h.strip() for h in (r.get("sha256") or "").split(";")]
            for k, f in enumerate(files):
                p = root / f
                if not p.exists():
                    why.append(f"local file missing: {f}")
                elif k < len(shas) and shas[k] and _sha(p) != shas[k]:
                    why.append(f"local file changed since recorded: {f}")
        if chk == "match" and r.get("footprint_basis", "").startswith("library-by-package-name"):
            why.append("basis still library-by-package-name; record it as library-from-datasheet")
        if why:
            out.append((r, why))
    return out


def cmd_gate(reg_csv, root):
    rows, _ = _read(reg_csv)
    root = Path(root) if root else Path(reg_csv).parent
    b = blockers(rows, root)
    for r, why in b:
        print(f"{r['pn']} ({r.get('refs', '')}): " + "; ".join(why))
    print(f"GATE {'FAIL' if b else 'PASS'}: {len(b)} of {len(rows)} part numbers need attention")
    sys.exit(1 if b else 0)


def cmd_md(reg_csv, out_md, root=None):
    rows, _ = _read(reg_csv)
    root = Path(root) if root else Path(reg_csv).parent
    cnt = collections.Counter((r.get("land_pattern_check") or "not done").split(" (")[0] for r in rows)
    basis = collections.Counter((r.get("footprint_basis") or "").split(":")[0] for r in rows)
    L = ["# Datasheet register", "", f"{len(rows)} part numbers. Generated by tools/part_register.py from the CSV.",
         "", "| Land-pattern check | Part numbers |", "|---|---|"]
    L += [f"| {k} | {v} |" for k, v in sorted(cnt.items())]
    L += ["", "| Footprint basis | Part numbers |", "|---|---|"]
    L += [f"| {k or '(blank)'} | {v} |" for k, v in sorted(basis.items())]
    b = blockers(rows, root)
    L += ["", f"## Needs attention ({len(b)})", ""]
    if b:
        L += ["| PN | Refs | Why |", "|---|---|---|"]
        L += [f"| {r['pn']} | {r.get('refs', '')} | {'; '.join(w)} |" for r, w in b]
    else:
        L.append("Nothing: the gate passes.")
    L += ["", "## All parts", "", "| PN | Mfr | Refs | Footprint | Basis | Datasheet | Check | Notes |",
          "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        cells = [r.get(c, "") for c in ("pn", "manufacturer", "refs", "footprint", "footprint_basis",
                                         "datasheet_title_rev", "land_pattern_check", "check_notes")]
        cells[3] = cells[3].split(":")[-1]
        L.append("| " + " | ".join(c.replace("|", "/").replace("\n", " ") for c in cells) + " |")
    Path(out_md).write_text("\n".join(L) + "\n", encoding="utf-8")
    print(out_md, dict(cnt))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("init"); a.add_argument("parts"); a.add_argument("register")
    a = sub.add_parser("update"); a.add_argument("register"); a.add_argument("json"); a.add_argument("--root")
    a = sub.add_parser("md"); a.add_argument("register"); a.add_argument("out"); a.add_argument("--root")
    a = sub.add_parser("gate"); a.add_argument("register"); a.add_argument("--root")
    o = ap.parse_args()
    if o.cmd == "init":
        cmd_init(o.parts, o.register)
    elif o.cmd == "update":
        cmd_update(o.register, o.json, o.root)
    elif o.cmd == "md":
        cmd_md(o.register, o.out, o.root)
    else:
        cmd_gate(o.register, o.root)


if __name__ == "__main__":
    main()
