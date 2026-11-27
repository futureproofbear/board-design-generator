"""Interface check: compare pin tables across a system ICD and the units' own tables.

    python -I tools/icd_check.py CONFIG.toml [--md OUT.md] [--quiet]

Each unit of a system checks its own pin table; nothing compares them with each other. This tool does. It reads
every source listed in the config (markdown tables or CSV), maps each row to (pin, signal, direction, level, owner)
per unit, and reports:

  name       the same pin under different signal names in different sources (declared aliases ignored)
  driver     a pin driven by more than one unit (push-pull against anything, or push-pull against a bus driver)
  safety     a safety-class signal (fire, arm, key, abort, inhibit...) sharing a pin with any other signal
  foreign    a unit table using a pin that the system ICD gives to other units only, or reserves
  direction  a unit's own table and the system ICD giving that unit opposite directions on a pin
  missing    a pin the system ICD connects to a unit that the unit's complete table leaves out
  level      both ends give a level and the levels differ (voltage, or signalling family)
  unknown    a pin in a unit table that the system ICD does not list
  owner      the system ICD names an owner that does not drive the pin (info)

Exit code 1 when any error-severity finding is not waived, so it can be a stage gate (stages.toml `run`).
Example config: examples/icd_check.example.toml. Paths in the config are relative to the config file.
"""
import argparse
import csv
import datetime
import os
import re
import sys
import tomllib
from pathlib import Path

DEFAULT_SAFETY = ["FIRE", "ARM", "KEY", "ABORT", "INH", "RBF", "SEP", "REARM", "PYRO", "DEPLOY"]
DEFAULT_GROUNDS = ["GND", "AGND", "DGND", "PGND", "SGND", "0V", "GROUND"]
DEFAULT_UNUSED = ["", "-", "—", "–", "RESERVED", "SPARE", "NC", "N/C", "NOT CONNECTED", "UNUSED", "NONE"]
SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2, "waived": 3}

PUSH_PULL = {"out", "pwr"}
BUS_DRIVE = {"od", "ts", "io"}
RECEIVE = {"in", "load"}

# first word of a direction phrase -> class
DIR_WORDS = {
    "o": "out", "out": "out", "output": "out", "drives": "out", "driver": "out",
    "i": "in", "in": "in", "input": "in", "receiver": "in",
    "io": "io", "i/o": "io", "bidir": "io", "bidirectional": "io", "inout": "io",
    "od": "od", "oc": "od",
    "p": "pwr", "source": "pwr", "supply": "pwr",
    "l": "load", "load": "load", "sink": "load",
    "g": "gnd", "gnd": "gnd", "ground": "gnd",
    "-": "none", "—": "none", "–": "none", "through": "none", "nc": "none", "n/c": "none", "none": "none",
    "x": "none", "unused": "none",
}

LEVEL_FAMILIES = [
    ("lvds", r"\blvds"), ("rs422", r"rs-?422"), ("rs485", r"rs-?485"), ("can", r"\bcan\b|11898"),
    ("sgmii", r"sgmii"), ("open-drain", r"open[- ]drain|open[- ]collector|\bod\b"),
    ("cmos", r"cmos|lvttl|\bttl\b|\bpwm\b"), ("analog", r"analog|analogue"),
    ("power", r"\bpower\b|\bsupply\b"), ("ground", r"\bground\b|\bgnd\b"),
]
COMPATIBLE_FAMILIES = [{"cmos", "open-drain"}]  # an open-drain line is read by a CMOS input


# ---------------------------------------------------------------- reading tables

def clean(cell):
    s = cell.replace("\\|", "|")
    s = re.sub(r"<br\s*/?>", " ", s)
    s = s.replace("**", "").replace("`", "").replace("~~", "")
    return re.sub(r"\s+", " ", s).strip()


def norm_header(h):
    return re.sub(r"[^a-z0-9]+", " ", clean(h).lower()).strip()


def split_md_row(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [clean(c) for c in re.split(r"(?<!\\)\|", s)]


def md_tables(lines, section=None):
    """Tables as (header, [(line_no, cells)]) inside the named section (heading text contains `section`)."""
    start, stop, level = 0, len(lines), None
    if section:
        want = section.lower()
        for i, ln in enumerate(lines):
            m = re.match(r"^(#+)\s+(.*)$", ln)
            if m and want in clean(m.group(2)).lower():
                start, level = i + 1, len(m.group(1))
                break
        else:
            raise ValueError(f"section {section!r} not found")
        for j in range(start, len(lines)):
            m = re.match(r"^(#+)\s", lines[j])
            if m and len(m.group(1)) <= level:
                stop = j
                break
    tables, i = [], start
    while i < stop:
        if lines[i].lstrip().startswith("|") and i + 1 < stop and re.match(r"^\s*\|?\s*:?-{2,}", lines[i + 1]):
            header = split_md_row(lines[i])
            rows, k = [], i + 2
            while k < stop and lines[k].lstrip().startswith("|"):
                rows.append((k + 1, split_md_row(lines[k])))
                k += 1
            tables.append((header, rows))
            i = k
        else:
            i += 1
    return tables


def find_col(header, want):
    """Index of the column named `want`: exact, then starts-with, then contains (normalised)."""
    w = norm_header(want)
    hs = [norm_header(h) for h in header]
    for test in (lambda h: h == w, lambda h: h.startswith(w), lambda h: w in h):
        for i, h in enumerate(hs):
            if h and test(h):
                return i
    return None


def as_list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def load_source(src, base):
    """Rows of one source as dicts of the mapped columns, with 'line' and 'file'."""
    path = (base / src["path"]).resolve()
    if not path.exists():
        raise FileNotFoundError(f"source {src['name']!r}: {path} not found")
    cols = src.get("columns", {})
    unit_cols = src.get("unit_columns", {})
    if path.suffix.lower() == ".csv":
        with open(path, encoding="utf-8-sig", newline="") as f:
            data = list(csv.reader(f))
        header, body = data[0], [(n + 2, [clean(c) for c in r]) for n, r in enumerate(data[1:])]
        tables = [(header, body)]
    else:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        tables = md_tables(lines, src.get("section"))
    needed = [c for k in ("pin", "signal") for c in as_list(cols.get(k))] + list(unit_cols.values())
    fits = [t for t in tables if all(find_col(t[0], c) is not None for c in needed)]
    if not fits:
        raise ValueError(f"source {src['name']!r}: no table in {path.name}"
                         f"{' section ' + repr(src.get('section')) if src.get('section') else ''} has columns {needed}")
    pick = src.get("table", 0)
    chosen = fits if pick == "all" else [fits[pick]]
    out = []
    for header, rows in chosen:
        idx = {k: [find_col(header, c) for c in as_list(v)] for k, v in cols.items()}
        for k, v in idx.items():
            if any(i is None for i in v):
                raise ValueError(f"source {src['name']!r}: column for {k!r} ({cols[k]!r}) not in {header}")
        uidx = {u: find_col(header, c) for u, c in unit_cols.items()}
        for line, cells in rows:
            cells = cells + [""] * (len(header) - len(cells))
            get = lambda ix: [cells[i] for i in ix]
            row = {"line": line, "file": path}
            for k, ix in idx.items():
                vals = get(ix)
                row[k] = ".".join(v for v in vals if v) if k == "pin" else ", ".join(v for v in vals if v)
            row["units"] = {u: cells[i] for u, i in uidx.items()}
            out.append(row)
    return out


# ---------------------------------------------------------------- normalising cells

PIN_RE = re.compile(r"^([A-Za-z][A-Za-z0-9]*?)[.:](\d+)$")


def expand_pins(text, prefix=None):
    """'H2.25/26', 'H2.1–4', 'H1.22, H1.23', 'H2.29, 30, 32', 'H1.26–H1.28' -> list of pins."""
    out = []
    cur = prefix
    for piece in re.split(r"\s*[,/;]\s*|\s+and\s+", clean(text)):
        piece = piece.strip()
        if not piece:
            continue
        m = re.match(r"^(?:([A-Za-z][A-Za-z0-9]*?)[.:])?(\d+)\s*(?:–|—|-|\.\.|\bto\b)\s*(?:([A-Za-z][A-Za-z0-9]*?)[.:])?(\d+)$",
                     piece)
        if m:
            p1 = m.group(1) or cur
            a, b = int(m.group(2)), int(m.group(4))
            if b >= a and b - a < 200:
                out += [f"{p1}.{n}" if p1 else str(n) for n in range(a, b + 1)]
                cur = m.group(3) or p1
                continue
        m = PIN_RE.match(piece)
        if m:
            cur = m.group(1)
            out.append(f"{m.group(1)}.{int(m.group(2))}")
            continue
        if re.fullmatch(r"\d+", piece):
            out.append(f"{cur}.{int(piece)}" if cur else piece)
            continue
        return out, piece  # not a pin: report it
    return out, None


def strip_parens(s):
    prev = None
    while prev != s:
        prev, s = s, re.sub(r"\([^()]*\)", "", s)
    return s.strip()


class Names:
    def __init__(self, cfg):
        c = cfg.get("check", {})
        self.unused = {u.upper() for u in c.get("unused_signals", DEFAULT_UNUSED)}
        self.suffixes = [s.upper() for s in c.get("strip_suffixes", [])]
        self.alias = {}
        for canon, alist in cfg.get("aliases", {}).items():
            for a in as_list(alist):
                self.alias[a.upper()] = canon.upper()
        pats = c.get("safety_patterns", DEFAULT_SAFETY) + c.get("extra_safety_patterns", [])
        self.safety = [re.compile(rf"^(?:{p})\d*$", re.I) for p in pats]
        self.safety_words = [w.lower() for w in c.get("safety_class_words", ["safety"])]
        self.grounds = {g.upper() for g in c.get("ground_signals", DEFAULT_GROUNDS)}

    def split(self, text, n):
        """Signal cell -> list of n names (None where not a net name), pairing 'A / B' with two pins."""
        s = strip_parens(clean(text))
        if s.upper() in self.unused:
            return ["UNUSED"] * n
        parts = [p.strip() for p in re.split(r"\s*/\s*|\s*,\s*", s) if p.strip()]
        if len(parts) > 1 and all(p.startswith("_") for p in parts[1:]):  # 'PPS_OUT1_P / _N'
            stem = parts[0].rsplit("_", 1)[0]
            parts = [parts[0]] + [stem + p for p in parts[1:]]
        if len(parts) == n:
            return [self.name(p) for p in parts]
        if len(parts) == 1:
            return [self.name(parts[0])] * n
        return [None] * n

    def name(self, p):
        p = p.strip().upper()
        if p in self.unused:
            return "UNUSED"
        if not re.fullmatch(r"[+A-Z0-9_\-\.]+", p):
            return None  # a description, not a net name
        for suf in self.suffixes:
            if p.endswith(suf) and len(p) > len(suf):
                p = p[: -len(suf)]
        return self.alias.get(p, p)

    def is_safety(self, name, klass=""):
        if name and any(rx.match(tok) for tok in re.split(r"[_\-]", name) for rx in self.safety):
            return True
        return any(w in (klass or "").lower() for w in self.safety_words)


def dir_classes(text):
    """'O (MB), I (EXP, EP)' -> {'out','in'}; 'in, open drain' -> {'in'}; 'out, tri-state' -> {'ts'}."""
    s = strip_parens(clean(text)).lower()
    if not s:
        return {"none"}
    parts = [p.strip() for p in re.split(r"[,;+]", s) if p.strip()]
    found, quals = set(), set()
    for p in parts:
        if re.match(r"^(open[- ]drain|open[- ]collector)", p):
            quals.add("od")
            continue
        if re.match(r"^tri[- ]?state", p):
            quals.add("ts")
            continue
        p = re.sub(r"^(bused|shared|wired|common)\s+", "", p)
        if re.match(r"^(open[- ]drain|open[- ]collector)", p):
            quals.add("od")
            continue
        if re.match(r"^(\d|pull|series|with\b)", p):
            continue  # a component note ('2 x buffer', '10 k pull-down'), not a direction
        w = p.split()[0]
        k = DIR_WORDS.get(w)
        if k is None and re.match(r"^(o|out)\b", w):
            k = "out"
        if k == "out" and re.search(r"tri[- ]?state", p):
            k = "ts"
        if k == "out" and re.search(r"open[- ]drain", p):
            k = "od"
        found.add(k or "other")
    if "od" in quals or "ts" in quals:
        q = "od" if "od" in quals else "ts"
        if "out" in found:
            found = (found - {"out"}) | {q}
        elif not found:
            found = {q}
    return found or {"none"}


def used(classes):
    return bool(classes - {"none"})


def level_facts(text):
    t = (text or "").lower()
    volts = {float(v) for v in re.findall(r"(\d+(?:\.\d+)?)\s*v\b", t)}
    fams = {f for f, rx in LEVEL_FAMILIES if re.search(rx, t)}
    return volts, fams


# ---------------------------------------------------------------- the check

class Use:
    __slots__ = ("source", "role", "unit", "pin", "name", "raw", "dirs", "raw_dir", "level", "owner", "file",
                 "line", "complete")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))

    def where(self, root):
        try:
            f = Path(os.path.relpath(self.file, root)).as_posix()
        except ValueError:  # another drive
            f = self.file.as_posix()
        return f"{f}:{self.line}"


def collect(cfg, base):
    names = Names(cfg)
    uses, notes = [], []
    for src in cfg.get("source", []):
        role = src.get("role", "unit")
        rows = load_source(src, base)
        for r in rows:
            pins, bad = expand_pins(r.get("pin", ""), src.get("pin_prefix"))
            if bad is not None:
                if r.get("pin", "").strip():
                    notes.append(f"{src['name']}: row at line {r['line']} has pin cell {r.get('pin')!r}, "
                                 f"part {bad!r} is not a pin; row skipped")
                continue
            if not pins:
                continue
            sigs = names.split(r.get("signal", ""), len(pins))
            common = dict(source=src["name"], role=role, raw=r.get("signal", ""), level=r.get("level", ""),
                          owner=r.get("owner", ""), file=r["file"], line=r["line"],
                          complete=bool(src.get("complete")))
            od_level = bool(re.search(r"open[- ]drain|open[- ]collector", r.get("level", ""), re.I))
            for pin, sig in zip(pins, sigs):
                if role == "system":
                    for unit, cell in r["units"].items():
                        dirs = dir_classes(cell)
                        if od_level and "out" in dirs:
                            dirs = (dirs - {"out"}) | {"od"}
                        uses.append(Use(unit=unit, pin=pin, name=sig, dirs=dirs, raw_dir=cell, **common))
                else:
                    d = r.get("direction", "")
                    # no direction column: the row still says the unit connects the pin
                    dirs = dir_classes(d) if "direction" in src.get("columns", {}) else {"other"}
                    if sig == "UNUSED":
                        dirs = {"none"}
                    elif sig in names.grounds and not used(dirs - {"other"}):
                        dirs = {"gnd"}  # a ground row needs no direction
                    if od_level and "out" in dirs:
                        dirs = (dirs - {"out"}) | {"od"}
                    uses.append(Use(unit=src["unit"], pin=pin, name=sig, dirs=dirs, raw_dir=d, **common))
    return names, uses, notes


def pin_key(p):
    m = PIN_RE.match(p)
    return (m.group(1), int(m.group(2))) if m else (p, 0)


def run_checks(cfg, base):
    names, uses, notes = collect(cfg, base)
    root = base
    by_pin = {}
    for u in uses:
        by_pin.setdefault(u.pin, []).append(u)
    complete_units = {u.unit for u in uses if u.role == "unit" and u.complete}
    findings = []

    def add(sev, check, pin, units, signals, evidence, detail, fix=""):
        findings.append(dict(severity=sev, check=check, pin=pin, units=sorted(set(units)), signals=signals,
                             evidence=sorted(set(evidence)), detail=detail, fix=fix))

    for pin in sorted(by_pin, key=pin_key):
        us = by_pin[pin]
        live = [u for u in us if used(u.dirs)]
        sys_rows = [u for u in us if u.role == "system"]
        sys_names = {u.name for u in sys_rows if u.name}
        sys_name = next(iter(sys_names)) if len(sys_names) == 1 else None
        sys_assigned = bool(sys_name) and sys_name != "UNUSED"

        # name: named uses (a unit row that uses the pin, or the system row) disagreeing
        named = {}
        for u in us:
            if u.name and u.name != "UNUSED" and (u.role == "system" or used(u.dirs)):
                named.setdefault(u.name, []).append(u)
        if len(named) > 1:
            desc = "; ".join(f"{n} ({', '.join(sorted({f'{x.source}' for x in v}))})" for n, v in sorted(named.items()))
            add("error", "name", pin, [x.unit for v in named.values() for x in v if used(x.dirs)] or
                [x.unit for v in named.values() for x in v], sorted(named), [x.where(root) for v in named.values() for x in v],
                f"different signals on one pin: {desc}",
                "agree one signal per pin in the system ICD, then change every unit table to it; declare true "
                "aliases in [aliases]")
            safe = [n for n in named if names.is_safety(n)]
            if safe:
                other = [n for n in named if n not in safe]
                add("error", "safety", pin, [x.unit for v in named.values() for x in v if used(x.dirs)],
                    sorted(named), [x.where(root) for v in named.values() for x in v],
                    f"safety-class line {', '.join(safe)} shares the pin with "
                    f"{', '.join(other) if other else 'another safety line'}",
                    "move one of the lines; a safety line gets a pin of its own, and no data line sits on it")

        # driver: per unit, union of classes over all its sources
        per_unit = {}
        for u in live:
            per_unit.setdefault(u.unit, set()).update(u.dirs)
        pp = sorted(un for un, d in per_unit.items() if d & PUSH_PULL)
        bus = sorted(un for un, d in per_unit.items() if d & BUS_DRIVE and un not in pp)
        if len(pp) >= 2 or (pp and bus):
            ev = [u.where(root) for u in live if u.unit in pp + bus and u.dirs & (PUSH_PULL | BUS_DRIVE)]
            add("error", "driver", pin, pp + bus, sorted({u.name for u in live if u.name}), ev,
                f"driven by more than one unit: push-pull {', '.join(pp)}"
                + (f"; bus drivers {', '.join(bus)}" if bus else ""),
                "one driver per pin; a shared line must be open drain (or a bus) at every driver")

        if not sys_rows:
            for u in live:
                if u.role == "unit":
                    add("warning", "unknown", pin, [u.unit], [u.name or u.raw], [u.where(root)],
                        f"{u.source} uses {pin}, which no system ICD source lists",
                        "add the pin to the system ICD or remove it from the unit table")
            continue

        sys_by_unit = {}
        for s in sys_rows:
            sys_by_unit.setdefault(s.unit, set()).update(s.dirs)
        owner = next((s.owner for s in sys_rows if s.owner), "")

        # foreign and direction: each unit table against the system row
        for u in live:
            if u.role != "unit":
                continue
            sd = sys_by_unit.get(u.unit)
            if sd is None:
                continue  # the system ICD has no column for this unit
            ev = [u.where(root)] + [s.where(root) for s in sys_rows if s.unit == u.unit][:1]
            if not used(sd):
                others = sorted(un for un, d in sys_by_unit.items() if used(d) and un != u.unit)
                drives = bool(u.dirs & (PUSH_PULL | BUS_DRIVE))
                same = u.name and u.name == sys_name
                if not sys_assigned:
                    add("warning", "foreign", pin, [u.unit], [u.name or u.raw], ev,
                        f"{u.unit} uses {pin} ({u.name or u.raw}), which the system ICD leaves reserved or spare",
                        "assign the pin to this unit in the system ICD first, or free it in the unit table")
                elif drives or not same:
                    add("error", "foreign", pin, [u.unit] + others, [u.name or u.raw, sys_name], ev,
                        f"{u.unit} {'drives' if drives else 'uses'} {pin} as {u.name or u.raw!r}; the system ICD "
                        f"gives the pin to {', '.join(others) or owner or 'another unit'} as {sys_name}",
                        "follow the system ICD, or raise a change request to it and wait for both owners")
                else:
                    add("warning", "foreign", pin, [u.unit] + others, [sys_name], ev,
                        f"{u.unit} reads {sys_name} on {pin}; the system ICD does not list {u.unit} on this pin",
                        "add the connection to the system ICD (it changes the load and the safe-state analysis)")
                continue
            a, b = sd - {"none", "other"}, u.dirs - {"none", "other"}
            if not a or not b:
                continue
            a_drv, b_drv = bool(a & (PUSH_PULL | BUS_DRIVE)), bool(b & (PUSH_PULL | BUS_DRIVE))
            a_rcv, b_rcv = bool(a & RECEIVE), bool(b & RECEIVE)
            if "io" in a | b or "gnd" in a | b:
                continue
            if (a_drv and not a_rcv and b_rcv and not b_drv) or (b_drv and not b_rcv and a_rcv and not a_drv):
                add("error", "direction", pin, [u.unit], [u.name or u.raw], ev,
                    f"{u.unit}: system ICD says {next((s.raw_dir for s in sys_rows if s.unit == u.unit), '')!r}, "
                    f"{u.source} says {u.raw_dir!r}",
                    "correct whichever side is wrong; a direction change is an ICD change")

        # missing: system says the unit connects, the unit's complete tables leave it out
        for unit, sd in sys_by_unit.items():
            if unit in complete_units and used(sd) and sd != {"other"}:
                mine = [u for u in us if u.role == "unit" and u.unit == unit]
                if not any(used(u.dirs) for u in mine):
                    ev = [s.where(root) for s in sys_rows if s.unit == unit][:1] + [u.where(root) for u in mine]
                    add("warning", "missing", pin, [unit], [sys_name or ""], ev,
                        f"system ICD connects {unit} to {pin} ({sys_name}); {unit}'s table does not",
                        "add the connection to the unit table, or correct the system ICD")

        # level: every pair of levels given on the pin
        lv = [(u, *level_facts(u.level)) for u in us if u.level and (u.role == "system" or used(u.dirs))]
        seen = set()
        for i in range(len(lv)):
            for j in range(i + 1, len(lv)):
                (u1, v1, f1), (u2, v2, f2) = lv[i], lv[j]
                if u1.source == u2.source:
                    continue
                key = (u1.source, u2.source)
                if key in seen:
                    continue
                if v1 and v2 and not (v1 & v2):
                    seen.add(key)
                    add("error", "level", pin, [u1.unit, u2.unit], [u1.name or "", u2.name or ""],
                        [u1.where(root), u2.where(root)],
                        f"voltage differs: {u1.source} {u1.level!r}, {u2.source} {u2.level!r}",
                        "agree the level; add a level shifter if the ends really differ")
                elif f1 and f2 and not (f1 & f2) and not any(f1 | f2 <= c for c in COMPATIBLE_FAMILIES):
                    seen.add(key)
                    add("warning", "level", pin, [u1.unit, u2.unit], [u1.name or "", u2.name or ""],
                        [u1.where(root), u2.where(root)],
                        f"signalling differs: {u1.source} {u1.level!r}, {u2.source} {u2.level!r}",
                        "agree the electrical standard of the line")

        # owner: the named owner should drive or source the pin
        if owner and sys_assigned:
            on = owner.strip().split()[0]
            if on in sys_by_unit and not (sys_by_unit[on] & (PUSH_PULL | BUS_DRIVE)) and "gnd" not in sys_by_unit[on]:
                add("info", "owner", pin, [on], [sys_name], [s.where(root) for s in sys_rows][:1],
                    f"owner {on} does not drive {sys_name} (its column: "
                    f"{next((s.raw_dir for s in sys_rows if s.unit == on), '')!r})",
                    "name the driving unit as owner, or record why (pull-up owner, reserved line)")

    # waivers
    for w in cfg.get("waiver", []):
        if not (w.get("reason") and w.get("ref")):
            sys.exit(f"waiver for {w.get('pin')}: needs reason and ref")
        for f in findings:
            if f["pin"] == w.get("pin") and f["check"] == w.get("check") and f["severity"] != "info":
                f["severity"] = "waived"
                f["detail"] += f" [waived: {w['reason']} ({w['ref']})]"
    findings.sort(key=lambda f: (SEVERITY_ORDER[f["severity"]], pin_key(f["pin"]), f["check"]))
    return findings, notes, uses


def to_markdown(cfg, findings, notes, uses, cfg_path):
    name = cfg.get("design", {}).get("name", cfg_path.stem)
    counts = {s: sum(f["severity"] == s for f in findings) for s in SEVERITY_ORDER}
    srcs = []
    for s in cfg.get("source", []):
        n = len({u.pin for u in uses if u.source == s["name"]})
        srcs.append(f"| {s['name']} | {s.get('role', 'unit')} | {s.get('unit', '-') if s.get('role', 'unit') == 'unit' else 'all'} "
                    f"| `{s['path']}`{' §' + s['section'] if s.get('section') else ''} | {n} |")
    lines = [f"# Interface check: {name}", "",
             f"Run {datetime.date.today().isoformat()} by `tools/icd_check.py` on `{cfg_path.name}`.", "",
             f"Errors: {counts['error']}, warnings: {counts['warning']}, info: {counts['info']}, "
             f"waived: {counts['waived']}.", "",
             "| Source | Role | Unit | File | Pins read |", "|---|---|---|---|---|", *srcs, "",
             "| # | Severity | Check | Pin | Units | Signals | Finding | Evidence | Proposed resolution |",
             "|---|---|---|---|---|---|---|---|---|"]
    for i, f in enumerate(findings, 1):
        esc = lambda s: str(s).replace("|", "\\|")
        lines.append(f"| {i} | {f['severity']} | {f['check']} | {f['pin']} | {', '.join(f['units'])} | "
                     f"{esc(', '.join(x for x in f['signals'] if x))} | {esc(f['detail'])} | "
                     f"{esc('<br>'.join(f['evidence']))} | {esc(f['fix'])} |")
    if notes:
        lines += ["", "## Rows not read", ""] + [f"- {n}" for n in notes]
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("config")
    ap.add_argument("--md", help="write the markdown report here")
    ap.add_argument("--quiet", action="store_true", help="print only the summary line")
    o = ap.parse_args(argv)
    cfg_path = Path(o.config).resolve()
    cfg = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    try:
        findings, notes, uses = run_checks(cfg, cfg_path.parent)
    except (ValueError, FileNotFoundError) as e:
        print(f"icd_check: {e}", file=sys.stderr)
        return 2
    text = to_markdown(cfg, findings, notes, uses, cfg_path)
    if o.md:
        Path(o.md).write_text(text, encoding="utf-8")
    errors = sum(f["severity"] == "error" for f in findings)
    summary = (f"icd_check: {errors} error(s), {sum(f['severity'] == 'warning' for f in findings)} warning(s), "
               f"{sum(f['severity'] == 'info' for f in findings)} info, "
               f"{sum(f['severity'] == 'waived' for f in findings)} waived")
    if o.quiet:
        print(summary)
    else:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        for f in findings:
            print(f"{f['severity'].upper():8s} {f['check']:9s} {f['pin']:8s} {f['detail']}")
        for n in notes:
            print(f"NOTE     {n}")
        print(summary)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
