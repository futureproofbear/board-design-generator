"""Compare two KiCad netlists (kicadsexpr): components (reference, value, footprint, description, fields, library
part) and connectivity (the set of pins of every net), and the net names.

    python -m bdgen.readable.netcompare REFERENCE.net NEW.net [--names]

Prints every difference; exit status 1 if components or pin sets differ. Net names: a name may differ only in the
sheet path a local net carries ("/<sheet>/NAME"); --names lists every net whose name changed."""
import re
import sys


def blocks(text, head):
    pat = re.compile(r"\(" + head + r"\s")
    i = 0
    while True:
        m = pat.search(text, i)
        if not m:
            return
        i = m.start()
        depth, j = 0, i
        while True:
            c = text[j]
            if c == '"':
                j += 1
                while text[j] != '"':
                    j += 2 if text[j] == "\\" else 1
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        yield text[i:j + 1]
        i = j + 1


def s1(rx, t, default=None):
    m = re.search(rx, t, re.S)
    return m.group(1) if m else default


def parse(path):
    t = open(path, encoding="utf-8").read()
    ci, li = t.index("(components"), t.index("(libparts")
    comps = {}
    for c in blocks(t[ci:li], "comp"):
        ref = s1(r'\(ref "([^"]*)"\)', c)
        fields = dict(re.findall(r'\(field\s+\(name "([^"]*)"\)\s*(?:"((?:\\.|[^"\\])*)")?', c))
        lib = s1(r'\(libsource\s+\(lib "([^"]*)"\)\s*\(part "([^"]*)"\)', c)
        part = re.search(r'\(libsource\s+\(lib "([^"]*)"\)\s*\(part "([^"]*)"\)\s*\(description "((?:\\.|[^"\\])*)"\)', c)
        comps[ref] = dict(value=s1(r'\(value "((?:\\.|[^"\\])*)"\)', c), footprint=s1(r'\(footprint "([^"]*)"\)', c),
                          description=s1(r'\(description "((?:\\.|[^"\\])*)"\)', c), fields=fields,
                          lib=part.groups() if part else None)
    ni = t.index("(nets")
    nets = {}
    for n in blocks(t[ni:], "net"):
        name = s1(r'\(name "((?:\\.|[^"\\])*)"\)', n)
        nodes = frozenset(re.findall(r'\(node\s+\(ref "([^"]+)"\)\s*\(pin "([^"]+)"\)', n))
        nets[name] = nodes
    return comps, nets


def base(name):
    return name.rsplit("/", 1)[-1] if name.startswith("/") else name


def main():
    a, b = sys.argv[1], sys.argv[2]
    ca, na = parse(a)
    cb, nb = parse(b)
    bad = 0
    for ref in sorted(set(ca) | set(cb)):
        if ref not in cb:
            print(f"component {ref}: only in the reference")
            bad += 1
        elif ref not in ca:
            print(f"component {ref}: only in the new netlist")
            bad += 1
        else:
            for k in ("value", "footprint", "description", "fields", "lib"):
                if ca[ref][k] != cb[ref][k]:
                    print(f"component {ref} {k}: {ca[ref][k]!r} -> {cb[ref][k]!r}")
                    bad += 1
    sa = {v: k for k, v in na.items()}
    sb = {v: k for k, v in nb.items()}
    for ps in sorted(set(sa) - set(sb), key=lambda p: sa[p]):
        print(f"net {sa[ps]}: pin set only in the reference: {sorted(ps)[:8]}{' ...' if len(ps) > 8 else ''}")
        bad += 1
    for ps in sorted(set(sb) - set(sa), key=lambda p: sb[p]):
        print(f"net {sb[ps]}: pin set only in the new netlist: {sorted(ps)[:8]}{' ...' if len(ps) > 8 else ''}")
        bad += 1
    renamed = [(sa[ps], sb[ps]) for ps in set(sa) & set(sb) if sa[ps] != sb[ps]]
    base_changed = [(x, y) for x, y in renamed if base(x) != base(y)]
    print(f"components: {len(ca)} reference, {len(cb)} new; nets: {len(na)} reference, {len(nb)} new")
    print(f"nets with the same pins: {len(set(sa) & set(sb))}; renamed: {len(renamed)} "
          f"(sheet path only: {len(renamed) - len(base_changed)}, name itself: {len(base_changed)})")
    for x, y in sorted(base_changed):
        print(f"  name changed: {x} -> {y}")
    if "--names" in sys.argv:
        for x, y in sorted(renamed):
            print(f"  {x} -> {y}")
    print("RESULT:", "IDENTICAL" if bad == 0 else f"{bad} DIFFERENCES")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
