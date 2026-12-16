"""Is a board's stack-up symmetric about its centre? Plain Python, reads the .kicad_pcb text.

    python -X utf8 tools/stackup_check.py BOARD.kicad_pcb [--cu-tol-um 3] [--di-tol 0.05]

Fabs press a multilayer from cores and prepreg and expect copper weight and dielectric thickness to mirror about
the centre (L1 = Ln, L2 = Ln-1, ...): an unbalanced build bows and twists. Run it when the stack-up is chosen,
before impedance is solved and the board is routed: changing a copper weight later moves every impedance on that
layer. `fab_ready.py` runs the same check before the order.

  copper      mirror layers have the same thickness within --cu-tol-um
  dielectric  mirror gaps have the same thickness within --di-tol (fraction) and the same type (core, prepreg)

Copper *area* balance (pours against bare layers) is a separate check. Exit 0 when symmetric, 1 when not, 2 when the
board file holds no readable stack-up.
"""
import re
import sys


def blocks(text, head):
    """Balanced s-expressions starting with `head`; quoted strings are skipped."""
    out, i = [], text.find(head)
    while i >= 0:
        depth, j, quoted = 0, i, False
        while j < len(text):
            c = text[j]
            if c == '"' and text[j - 1] != "\\":
                quoted = not quoted
            elif not quoted and c == "(":
                depth += 1
            elif not quoted and c == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        out.append(text[i:j + 1])
        i = text.find(head, j + 1)
    return out


def read(text):
    """(copper [(name, mm)], gaps [(mm, type)]) top to bottom, or None. Sublayers of one gap are added up."""
    st = blocks(text, "(stackup")
    if not st:
        return None
    cu, gaps = [], []
    for b in blocks(st[0], "(layer "):
        name = re.match(r'\(layer "([^"]+)"', b)
        th = [float(x) for x in re.findall(r"\(thickness ([\d.]+)", b)]
        if not name or not th:
            continue
        kind = re.search(r'\(type "([^"]+)"', b)
        kind = kind.group(1).lower() if kind else ""
        if name.group(1).endswith(".Cu"):
            cu.append((name.group(1), th[0]))
        elif name.group(1).startswith("dielectric"):
            gaps.append((sum(th), kind))
    return (cu, gaps) if len(cu) >= 2 and len(gaps) == len(cu) - 1 else None


def findings(cu, gaps, cu_tol_um=3.0, di_tol=0.05):
    """One line per mirror pair that does not match."""
    out, n = [], len(cu)
    for i in range(n // 2):
        a, b = cu[i][1] * 1000, cu[n - 1 - i][1] * 1000
        if abs(a - b) > cu_tol_um:
            out.append("copper L%d %.0f um against L%d %.0f um" % (i + 1, a, n - i, b))
    for i in range(len(gaps) // 2):
        (a, ka), (b, kb) = gaps[i], gaps[-1 - i]
        where = "L%d-L%d and L%d-L%d" % (i + 1, i + 2, n - 1 - i, n - i)
        if abs(a - b) > di_tol * max(a, b):
            out.append("dielectric %s: %.3f mm against %.3f mm" % (where, a, b))
        if ka != kb:
            out.append("dielectric %s: %s against %s" % (where, ka or "no type", kb or "no type"))
    return out


def main(a):
    if len(a) < 2:
        sys.exit(__doc__)
    opt = lambda n, d: float(a[a.index(n) + 1]) if n in a else d
    s = read(open(a[1], encoding="utf-8").read())
    if not s:
        print("FAIL  no readable stack-up in the board file")
        return 2
    bad = findings(*s, cu_tol_um=opt("--cu-tol-um", 3.0), di_tol=opt("--di-tol", 0.05))
    for x in bad:
        print("FAIL ", x)
    print("Result: %s, %d copper layers" % ("not symmetric" if bad else "pass, symmetric", len(s[0])))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
