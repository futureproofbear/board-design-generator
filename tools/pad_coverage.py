"""Footprint pads that no symbol pin covers, and symbol pins with no pad.

    python -I tools/pad_coverage.py NETLIST.net --lib DIR [--lib DIR ...] [--allow FILE] [--refs U1,U2]

NETLIST is KiCad's s-expression netlist (kicad-cli sch export netlist). Each component's footprint
("Lib:Name") is read from LIB.pretty/Name.kicad_mod under one of the --lib roots (a root holds *.pretty
folders: KiCad's share/kicad/footprints and the design's own library folder). KiCad lists every symbol pin
in the netlist, unconnected ones as "unconnected-(...)" nets, so a footprint pad whose number never appears
there has no symbol pin at all: it is left floating on the board whatever the schematic shows. That is how a
ground ball dropped from a pin table goes unnoticed (knowledge/part_verification.md).

Reported per component:
  pads without a pin   numbered pads of the footprint with no symbol pin (unnamed pads and NPTH are ignored)
  pins without a pad   symbol pins whose number the footprint does not have (wrong footprint or pin table)

--allow FILE: lines "REF PADS [reason]" (or "FOOTPRINT PADS [reason]", or "REF *"), PADS one pad or a
comma-separated list, for pads that are expected to have no pin: balls the datasheet marks NC or reserved
(cite the table), mechanical pads numbered like signals. Text after # is a comment. Keep each entry to what
the datasheet says: an allow line written to silence a finding hides exactly the error this check exists
for. Exit 1 on any finding not allowed.
"""
import argparse
import re
import sys
from pathlib import Path


def _blocks(text, head):
    """Top-level-ish '(head ...)' blocks, by paren matching from each occurrence."""
    out = []
    i = 0
    key = "(" + head
    while True:
        i = text.find(key, i)
        if i < 0:
            return out
        if text[i + len(key)] not in " \t\r\n":
            i += 1
            continue
        depth, j = 0, i
        while j < len(text):
            c = text[j]
            if c == '"':
                j = text.index('"', j + 1)
                while text[j - 1] == "\\":
                    j = text.index('"', j + 1)
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        out.append(text[i:j + 1])
        i = j + 1


def read_netlist(path):
    text = Path(path).read_text(encoding="utf-8")
    comps = {}
    for b in _blocks(text, "comp"):
        ref = re.search(r'\(ref "([^"]+)"\)', b)
        fp = re.search(r'\(footprint "([^"]*)"\)', b)
        if ref:
            comps[ref.group(1)] = {"footprint": fp.group(1) if fp else "", "pins": set()}
    for b in _blocks(text, "net"):
        for m in re.finditer(r'\(node\s+\(ref\s+"([^"]+)"\)\s+\(pin\s+"([^"]+)"\)', b):
            if m.group(1) in comps:
                comps[m.group(1)]["pins"].add(m.group(2))
    return comps


def footprint_pads(fp, roots, cache):
    if fp in cache:
        return cache[fp]
    lib, _, name = fp.partition(":")
    for r in roots:
        f = Path(r) / f"{lib}.pretty" / f"{name}.kicad_mod"
        if f.exists():
            pads = set()
            for m in re.finditer(r'\(pad "([^"]*)" (\w+)', f.read_text(encoding="utf-8")):
                num, kind = m.group(1), m.group(2)
                if num and kind != "np_thru_hole":
                    pads.add(num)
            cache[fp] = pads
            return pads
    cache[fp] = None
    return None


def read_allow(path):
    allow = set()
    if not path:
        return allow
    for ln in Path(path).read_text(encoding="utf-8").splitlines():
        f = ln.split("#")[0].split()
        if len(f) >= 2:
            for pad in f[1].split(","):
                if pad:
                    allow.add((f[0], pad))
    return allow


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("netlist")
    ap.add_argument("--lib", action="append", required=True)
    ap.add_argument("--allow")
    ap.add_argument("--refs")
    o = ap.parse_args()
    comps = read_netlist(o.netlist)
    allow = read_allow(o.allow)
    only = set(o.refs.split(",")) if o.refs else None
    cache, findings, unresolved = {}, 0, []
    for ref in sorted(comps):
        if only and ref not in only:
            continue
        c = comps[ref]
        if not c["footprint"]:
            continue
        pads = footprint_pads(c["footprint"], o.lib, cache)
        if pads is None:
            unresolved.append(f"{ref} {c['footprint']}")
            continue
        if (ref, "*") in allow:
            continue
        name = c["footprint"].split(":")[-1]
        ok = lambda p: (ref, p) in allow or (name, p) in allow or (c["footprint"], p) in allow
        no_pin = sorted(p for p in pads - c["pins"] if not ok(p))
        no_pad = sorted(p for p in c["pins"] - pads if not ok(p))
        if no_pin or no_pad:
            findings += len(no_pin) + len(no_pad)
            msg = [f"{ref} ({name}):"]
            if no_pin:
                msg.append(f"pads without a pin {' '.join(no_pin)}")
            if no_pad:
                msg.append(f"pins without a pad {' '.join(no_pad)}")
            print(" ".join(msg))
    for u in unresolved:
        print(f"footprint not found: {u}")
    print(f"PAD COVERAGE {'FAIL' if findings or unresolved else 'PASS'}: {findings} findings, "
          f"{len(unresolved)} footprints not found")
    sys.exit(1 if findings or unresolved else 0)


if __name__ == "__main__":
    main()
