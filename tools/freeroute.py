"""Route a bdgen board with Freerouting, via Specctra DSN/SES.

Run this file **as a script**, with KiCad's bundled Python -- it is the only
interpreter that has `pcbnew`:

    "<KiCad install>/bin/python.exe" \
        tools/freeroute.py out/fab/alpha15.kicad_pcb --strip --passes 4

Why this exists
---------------
`bdgen.layout.route` is a greedy grid maze router with no congestion history.
Its own module docstring says why it stalls: at 0.8 mm ball pitch the escape
channel between two vias is narrower than one grid cell, and capped rip-up
cannot resolve a mutual deadlock between nets of equal criticality. Both are
properties of the algorithm rather than of the board -- DECISIONS D-026,
D-033, D-034, D-042. The dogbone fanout of D-044 addressed the first and took
the mean from 50.6% to 55.9%; Freerouting is a mature rip-up-and-reroute
autorouter with real congestion handling, and is the cheapest way to find out
how much of the rest is genuinely blocked.

Two pcbnew constraints this file is shaped around, both found by hitting them
----------------------------------------------------------------------------
* **Import it into `__main__`.** SWIG initialises against the importing
  module. Pulled in via `from freeroute import ...` from another
  interpreter's `__main__`, `LoadBoard` hands back a bare `SwigPyObject`
  with none of `BOARD`'s methods on it. Moving the import to module scope
  does not help -- module scope is the problem. Run this file as a script.
* **A board object does not survive being asked about after being mutated.**
  `GetTracks()` after `Remove()` raises from inside `Tracks()`. So pcbnew is
  used only to load, mutate, export and save; every *count* is taken from a
  file with `bdgen.sexpr` instead.

An earlier version of this docstring blamed the first symptom on "`LoadBoard`
works once per process". That was wrong -- it was the mutation, not the
second load -- and it is recorded here because a plausible wrong explanation
in a comment is worse than none.

What this does NOT do
---------------------
It does not touch `bdgen`, and nothing here is wired into the pipeline. The
result is written beside the input as a separate board so the framework's own
result stays intact and comparable. This is a measurement tool until the
numbers justify more.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time

import pcbnew

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from bdgen import sexpr

# Java and the Freerouting jar: BDGEN_JAVA / BDGEN_FREEROUTING_JAR, else java on the PATH and
# ~/tools/freerouting/freerouting-2.3.0.jar. Freerouting runs locally: no board leaves the machine.
JAVA = os.environ.get("BDGEN_JAVA") or shutil.which("java") or "java"
JAR = os.environ.get("BDGEN_FREEROUTING_JAR") or os.path.expanduser("~/tools/freerouting/freerouting-2.3.0.jar")


def copper(path: str) -> dict:
    """Track/via/arc counts of a board *file*, via bdgen's own parser.

    Counting is deliberately not done through pcbnew. Two attempts were, and
    each cost a run to find:

    * ``board.GetTracks()`` called after ``board.Remove(...)`` raises
      ``TypeError: 'SwigPyObject' object is not iterable`` from inside
      ``Tracks()``. The container wrapper does not survive mutation of the
      board, so a count taken after stripping is impossible this way.
    * before that, a regex looked for ``\\n\\t(segment`` while bdgen emits
      two-space indentation. It matched nothing, called a fully routed board
      empty, and so let a "stripped" board through with every trace still on
      it -- which cost a 90-minute Freerouting run on the wrong input.

    ``sexpr.walk`` is indentation-agnostic and was cross-checked against
    pcbnew's own count on the same file: both report 1654 tracks and 526 vias.
    pcbnew remains the right tool for *mutating* a board and for the DSN/SES
    round trip. It is the wrong tool for asking a question about a file.
    """
    node = sexpr.parse_one(open(path, encoding="utf-8").read())
    out = {"track": 0, "via": 0, "arc": 0}
    for n in sexpr.walk(node):
        h = sexpr.head(n)
        if h == "segment":
            out["track"] += 1
        elif h == "via":
            out["via"] += 1
        elif h == "arc":
            out["arc"] += 1
    return out


def strip(board) -> int:
    """Remove every track, via and arc, in place.

    Freerouting is asked to route from the *placement*, not to tidy up
    bdgen's copper, so the comparison is like-for-like: same parts, same
    positions, same netlist, no traces. The SWIG "memory leak of type
    PCB_VIA *" lines this prints are ownership transfer, not a fault.
    """
    n = 0
    for t in list(board.GetTracks()):
        board.Remove(t)
        n += 1
    return n


def env_flag(name: str) -> bool:
    """A boolean environment setting: 1, true, yes, on (any case) are true; unset, empty, 0, false, no, off are
    false (bool("0") is True, so a plain bool() would read "0" as on)."""
    v = os.environ.get(name, "").strip().lower()
    if v in ("", "0", "false", "no", "off"):
        return False
    if v in ("1", "true", "yes", "on"):
        return True
    raise SystemExit("%s=%r: expected 1/0, true/false, yes/no or on/off" % (name, v))


def extra_args() -> list:
    """Freerouting 2.x settings from BDGEN_FREEROUTING_ARGS, as --key=value words."""
    return [a for a in os.environ.get("BDGEN_FREEROUTING_ARGS", "").split() if a]


def via_in_pad(dsn: str) -> int:
    """Allow vias under SMD pads in a KiCad-exported DSN, in place.

    KiCad writes every via padstack with ``(attach off)``, which in Specctra
    forbids placing that via inside an SMD pad, and writes no ``via_at_smd``
    control. Set both: ``(attach on)`` on the via padstacks and
    ``(control (via_at_smd on))`` in the structure. Only for a build that fills
    and caps vias in pads; on an open via the solder wicks away.
    """
    import re
    text = open(dsn, encoding="utf-8").read()
    n = 0

    def attach(m):
        nonlocal n
        n += 1
        return m.group(0).replace("(attach off)", "(attach on)")
    text = re.sub(r'\(padstack "Via[^"]*"[^()]*(?:\([^()]*(?:\([^()]*\))?[^()]*\)\s*)*', attach, text)
    if "via_at_smd" not in text:
        text = re.sub(r'(\n\s*)\(via "Via',
                      lambda m: m.group(1) + "(control (via_at_smd on))" + m.group(1) + '(via "Via', text, count=1)
    open(dsn, "w", encoding="utf-8").write(text)
    return n


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("board")
    ap.add_argument("--outdir", default="out/freeroute")
    ap.add_argument("--passes", type=int, default=4)
    ap.add_argument("--threads", type=int, default=0)
    ap.add_argument("--strip", action="store_true",
                    help="route from the placement rather than from bdgen's "
                         "copper")
    ap.add_argument("--timeout", type=int, default=10800)
    ap.add_argument("--via-in-pad", action="store_true",
                    default=env_flag("BDGEN_FREEROUTING_VIA_IN_PAD"),
                    help="allow vias inside SMD pads (filled and capped via-in-pad build)")
    args = ap.parse_args()

    for tool, what in ((JAVA, "java"), (JAR, "freerouting jar")):
        if not os.path.isfile(tool):
            print("missing %s: %s" % (what, tool))
            return 2

    os.makedirs(args.outdir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(args.board))[0]

    # The one and only load.
    print("input:  %s" % copper(args.board))
    board = pcbnew.LoadBoard(args.board)
    if args.strip:
        print("strip:  %d item(s) removed" % strip(board))

    work = os.path.join(args.outdir, stem + "-fr.kicad_pcb")
    board.Save(work)
    print("before: %s" % copper(work))
    for ext in (".kicad_pro", ".kicad_dru"):
        side = os.path.splitext(args.board)[0] + ext
        if os.path.isfile(side):
            shutil.copy(side, os.path.splitext(work)[0] + ext)

    dsn = os.path.join(args.outdir, stem + ".dsn")
    if not pcbnew.ExportSpecctraDSN(board, dsn):
        print("DSN export failed")
        return 3
    if args.via_in_pad:
        print("via-in-pad: %d via padstack(s) set to attach" % via_in_pad(dsn))
    print("dsn:    %s (%.1f MB)" % (dsn, os.path.getsize(dsn) / 1048576))

    ses = os.path.join(args.outdir, stem + ".ses")
    if os.path.isfile(ses):
        os.remove(ses)
    # Headless: with the GUI active, an exception inside Freerouting opens a modal dialog nobody sees and the
    # process blocks until the timeout, with no .ses (knowledge/routing_flow.md).
    cmd = [JAVA, "-Djava.awt.headless=true", "-jar", JAR, "-de", dsn, "-do", ses, "-mp", str(args.passes)]
    if args.threads:
        cmd += ["-mt", str(args.threads)]
    # Freerouting 2.x settings as --key=value (e.g. --router.fanout.enabled=false), from the environment
    cmd += extra_args()
    print("freerouting -mp %d, timeout %ds ..." % (args.passes, args.timeout))
    t0 = time.time()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=args.timeout)
        rc, dt = proc.returncode, time.time() - t0
        print("exited %d in %.0fs" % (rc, dt))
        for line in (proc.stdout or "").strip().splitlines()[-16:]:
            print("   " + line)
    except subprocess.TimeoutExpired as exc:
        dt = time.time() - t0
        print("TIMED OUT after %.0fs" % dt)
        partial = (exc.stdout or b"")
        if isinstance(partial, bytes):
            partial = partial.decode("utf-8", "replace")
        for line in partial.strip().splitlines()[-16:]:
            print("   " + line)

    if not os.path.isfile(ses):
        print("no .ses produced -- nothing to import")
        return 5
    print("ses:    %s (%.1f MB)" % (ses, os.path.getsize(ses) / 1048576))

    if not pcbnew.ImportSpecctraSES(board, ses):
        print("SES import failed")
        return 6
    routed = os.path.join(args.outdir, stem + "-routed.kicad_pcb")
    board.Save(routed)
    print("after:  %s" % copper(routed))
    print("routed board: %s" % routed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
