"""Small hand-style board edits from the command line, applied in order, then checked after a reload.

Run with KiCad's bundled Python (it has pcbnew):

    "<KiCad install>/bin/python.exe" tools/board_edit.py IN.kicad_pcb OUT.kicad_pcb OP [OP ...]

Operations (coordinates in mm, board frame; NET is the full net name or its last path element):

    move:REF:dx,dy              move a footprint by (dx, dy)
    place:REF:x,y:rot           put a footprint at (x, y) with orientation rot (degrees), on its own side
    flip:REF:x,y:rot            put a footprint on the other side, at (x, y) with orientation rot (degrees)
    movept:NET:LAYER:x,y:x,y    move every track end of NET on LAYER (ALL: any layer) and every via of NET at
                                the first point (within 0.005 mm) to the second; nudges a via and its tracks
                                together, or a junction off a clearance hit
    viasize:NET:x,y:d:drill     change the pad and drill of the via of NET at (x, y)
    rmvia:NET:x,y               remove the via of NET at (x, y) (within 0.02 mm)
    rmtrk:NET:LAYER:x,y:x,y     remove the track of NET on LAYER with those two ends (either direction)
    via:NET:x,y[:d:drill]       add a through via (default 0.35 mm pad, 0.15 mm drill)
    trk:NET:LAYER:w:x,y;x,y;... add a polyline of width w

Add a via and the track that joins it to its net in the same run: KiCad gives a via saved without copper
of its own net the net of the copper it touches when the file is loaded (knowledge/kicad_python.md). After
saving, the tool loads OUT again and checks the net of every via and track it added; a changed net is
reported and the exit status is 2. The input board is never overwritten unless OUT is the same path.
Run DRC on OUT before taking the result (knowledge/routing_completion.md, "Verify before writing").
"""
import math
import sys

import pcbnew

F, MM = pcbnew.FromMM, pcbnew.ToMM


def find_net(board, name):
    # the full name as a str, then the board's own object: net objects taken from GetNetsByName().values()
    # have given an item another net
    full = [str(n.GetNetname()) for n in board.GetNetsByName().values()
            if n.GetNetname() == name or n.GetNetname().split("/")[-1] == name]
    if len(full) != 1:
        sys.exit(f"net {name!r}: {len(full)} matches {full}")
    net = board.FindNet(full[0])
    assert net and net.GetNetname() == full[0], name
    return net


def same_net(item, name):
    return item.GetNetname() == name or item.GetNetname().split("/")[-1] == name


def pt(s):
    return tuple(map(float, s.split(",")))


def near(v, p, tol=0.02):
    return math.dist((MM(v.x), MM(v.y)), p) < tol


def apply(board, ops):
    gone = []
    for op in ops:
        kind, *a = op.split(":")
        if kind == "move":
            fp = next((f for f in board.GetFootprints() if f.GetReference() == a[0]), None)
            if fp is None:
                sys.exit(f"no footprint {a[0]}")
            dx, dy = pt(a[1])
            fp.Move(pcbnew.VECTOR2I(F(dx), F(dy)))
            print("moved", a[0])
        elif kind == "place":
            fp = next((f for f in board.GetFootprints() if f.GetReference() == a[0]), None)
            if fp is None:
                sys.exit(f"no footprint {a[0]}")
            x, y = pt(a[1])
            fp.SetPosition(pcbnew.VECTOR2I(F(x), F(y)))
            fp.SetOrientationDegrees(float(a[2]))
            print("placed", a[0])
        elif kind == "flip":
            fp = next((f for f in board.GetFootprints() if f.GetReference() == a[0]), None)
            if fp is None:
                sys.exit(f"no footprint {a[0]}")
            flip = pcbnew.FLIP_DIRECTION_TOP_BOTTOM if hasattr(pcbnew, "FLIP_DIRECTION_TOP_BOTTOM") else False
            fp.Flip(fp.GetPosition(), flip)
            x, y = pt(a[1])
            fp.SetPosition(pcbnew.VECTOR2I(F(x), F(y)))
            fp.SetOrientationDegrees(float(a[2]))
            print("flipped", a[0], "to", "bottom" if fp.IsFlipped() else "top")
        elif kind == "movept":
            p, q = pt(a[2]), pt(a[3])
            to = pcbnew.VECTOR2I(F(q[0]), F(q[1]))
            n = 0
            for t in board.GetTracks():
                if not same_net(t, a[0]):
                    continue
                if t.GetClass() == "PCB_VIA":
                    if near(t.GetPosition(), p, 0.005):
                        t.SetPosition(to)
                        n += 1
                    continue
                if a[1] != "ALL" and t.GetLayer() != board.GetLayerID(a[1]):
                    continue
                if near(t.GetStart(), p, 0.005):
                    t.SetStart(to)
                    n += 1
                if near(t.GetEnd(), p, 0.005):
                    t.SetEnd(to)
                    n += 1
            if not n:
                sys.exit(f"movept: nothing of {a[0]} at {a[2]}")
            print("movept", n)
        elif kind == "viasize":
            hit = [t for t in board.GetTracks() if t.GetClass() == "PCB_VIA" and same_net(t, a[0])
                   and near(t.GetPosition(), pt(a[1]))]
            if len(hit) != 1:
                sys.exit(f"viasize: {len(hit)} vias of {a[0]} at {a[1]}")
            hit[0].SetWidth(F(float(a[2])))
            hit[0].SetDrill(F(float(a[3])))
            print("viasize", a[1])
        elif kind == "rmvia":
            hit = [t for t in board.GetTracks() if t.GetClass() == "PCB_VIA" and same_net(t, a[0])
                   and near(t.GetPosition(), pt(a[1]))]
            gone += hit
            print("rmvia", len(hit))
        elif kind == "rmtrk":
            layer, p, q = board.GetLayerID(a[1]), pt(a[2]), pt(a[3])
            hit = [t for t in board.GetTracks() if t.GetClass() == "PCB_TRACK" and t.GetLayer() == layer
                   and same_net(t, a[0])
                   and ((near(t.GetStart(), p) and near(t.GetEnd(), q))
                        or (near(t.GetStart(), q) and near(t.GetEnd(), p)))]
            gone += hit
            print("rmtrk", len(hit))
        elif kind == "via":
            v = pcbnew.PCB_VIA(board)
            x, y = pt(a[1])
            v.SetPosition(pcbnew.VECTOR2I(F(x), F(y)))
            v.SetWidth(F(float(a[2]) if len(a) > 2 else 0.35))
            v.SetDrill(F(float(a[3]) if len(a) > 3 else 0.15))
            v.SetNet(find_net(board, a[0]))
            board.Add(v)
            assert same_net(v, a[0]), (a[0], v.GetNetname())
            print("via", a[1])
        elif kind == "trk":
            layer, w = board.GetLayerID(a[1]), float(a[2])
            ps = [pt(s) for s in a[3].split(";")]
            for p, q in zip(ps, ps[1:]):
                t = pcbnew.PCB_TRACK(board)
                t.SetStart(pcbnew.VECTOR2I(F(p[0]), F(p[1])))
                t.SetEnd(pcbnew.VECTOR2I(F(q[0]), F(q[1])))
                t.SetWidth(F(w))
                t.SetLayer(layer)
                t.SetNet(find_net(board, a[0]))
                board.Add(t)
                assert same_net(t, a[0]), (a[0], t.GetNetname())
            print("trk", len(ps) - 1)
        else:
            sys.exit(f"unknown operation {op!r}")
    for t in gone:
        board.Remove(t)


def reload_check(path, ops):
    board = pcbnew.LoadBoard(path)
    bad = []
    for op in ops:
        kind, *a = op.split(":")
        if kind in ("via", "viasize"):
            p = pt(a[1])
            hit = [t for t in board.GetTracks() if t.GetClass() == "PCB_VIA" and near(t.GetPosition(), p)]
        elif kind == "movept":
            p = pt(a[3])
            hit = [t for t in board.GetTracks()
                   if near(t.GetPosition() if t.GetClass() == "PCB_VIA" else t.GetStart(), p)
                   or (t.GetClass() != "PCB_VIA" and near(t.GetEnd(), p))]
        elif kind == "trk":
            p = pt(a[3].split(";")[0])
            hit = [t for t in board.GetTracks() if t.GetClass() == "PCB_TRACK" and near(t.GetStart(), p)]
        else:
            continue
        if not any(same_net(t, a[0]) for t in hit):
            bad.append((op, [t.GetNetname() for t in hit]))
    return bad


def main(argv):
    if argv[:1] == ["--check"]:         # the reload check, run in a fresh process (see below)
        bad = reload_check(argv[1], argv[2:])
        print(repr(bad))
        return
    if len(argv) < 3:
        sys.exit(__doc__)
    src, out, ops = argv[0], argv[1], argv[2:]
    board = pcbnew.LoadBoard(src)
    apply(board, ops)
    board.Save(out)
    print("saved", out)
    # A second LoadBoard in the process that edited and saved a large board has returned a bare SwigPyObject
    # (KiCad 10), so the saved file is loaded and checked by a new process.
    import ast
    import subprocess
    r = subprocess.run([sys.executable, "-X", "utf8", __file__, "--check", out] + ops,
                       capture_output=True, text=True)
    lines = [l for l in r.stdout.splitlines() if l.startswith("[")]
    if r.returncode or not lines:
        sys.exit("reload check failed:\n" + r.stdout + r.stderr)
    bad = ast.literal_eval(lines[-1])
    if bad:
        print("NET CHANGED ON RELOAD:", bad)
        sys.exit(2)
    print("reload check ok")


if __name__ == "__main__":
    main(sys.argv[1:])
