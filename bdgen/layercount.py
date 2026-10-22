"""How many copper layers a design needs, and whether a board declares enough.

This module exists because of a gap rather than a requirement. The carrier
board never declared a layer count at all -- it inherited ``Board``'s default
of four -- and the mezzanine's docstring described the carrier as "four layer"
in prose, in a different file, with nothing comparing the two. Neither the
default nor the prose was a decision, and nothing in the framework would have
objected to either.

The estimate is not new engineering. It applies the model already written down
and sourced in :mod:`alpha15_stackup` (examples/alpha15), which set the monolithic board's
ten layers:

1. **BGA escape.** At 0.8 mm pitch a 0.45 mm via pad leaves 0.35 mm between
   pads, which fits one 0.09 mm trace with 0.09 mm clearance either side --
   *one escaped ball row per signal layer*. A part's escape demand is a
   property of its package, so it does not shrink when the board does.
2. **Reference integrity.** Every signal layer needs a plane adjacent to it, or
   return current has nowhere to go at a layer change.
3. **Power distribution.** A rail carrying real current wants copper area, and
   a plane split many ways stops being a reference for anything routed over it.

Each of those is a lower bound; the answer is the largest. The estimate is
deliberately a *minimum*, and it is reported with the term that set it, because
"you need eight" is not useful without "because of the BGA escape".
"""
from __future__ import annotations

import math

#: Ball rows one signal layer can escape, per the stackup's sourced geometry:
#: one 0.09 mm trace fits between 0.45 mm via pads at 0.8 mm pitch, giving
#: "one escaped row per signal layer per side" -- two rows per layer.
ROWS_PER_SIGNAL_LAYER = 2

#: Below this ball count a part is not a fine-pitch escape problem -- it is a
#: QFP or a connector, and it routes out laterally without consuming a layer.
FINE_PITCH_MIN_PINS = 200

#: A rail over this many milliamps wants plane or pour copper rather than a
#: trace, so it competes for a plane layer.
PLANE_RAIL_MA = 1000.0

#: How many rails one power layer can be divided into before the splits stop
#: being a usable reference for anything routed over them.
RAILS_PER_PLANE = 6


def _pad_rings(pads) -> dict:
    """``{pad number: ring index}``, counting inwards from the footprint edge.

    Measured off the real pad coordinates rather than inferred from the pin
    count.  Inferring was wrong in a way worth keeping a note about: treating
    every 200-pin part as a 14x14 grid made a two-row SO-DIMM edge connector
    look like the hardest escape on the board, and it named that connector as
    the reason the carrier needed twelve layers.  A 200-pin connector and a
    200-ball array are the same integer and completely different problems, and
    only the geometry knows which one is on the board.
    """
    pts = [(p.number, p.x, p.y) for p in pads if p.electrical]
    if len(pts) < 2:
        return {n: 0 for n, _x, _y in pts}

    # pitch: the median nearest-neighbour spacing, which is robust to the
    # stray mounting or shield pad sitting away from the array
    nn = []
    for i, (_n, x, y) in enumerate(pts):
        best = float("inf")
        for j, (_m, u, v) in enumerate(pts):
            if i == j:
                continue
            d = math.hypot(x - u, y - v)
            if d < best:
                best = d
        if best < float("inf"):
            nn.append(best)
    nn.sort()
    pitch = nn[len(nn) // 2] if nn else 1.0
    if pitch <= 0.0:
        pitch = 1.0

    xs = [x for _n, x, _y in pts]
    ys = [y for _n, _x, y in pts]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    rings = {}
    for n, x, y in pts:
        depth = min(x - x0, x1 - x, y - y0, y1 - y)
        rings[n] = int(round(depth / pitch))
    return rings


def _geom_for(design, ref: str):
    from bdgen.layout import geometry
    inst = design.instances.get(ref)
    fp = getattr(inst, "footprint", "") or getattr(inst.part, "footprint", "")
    if not fp:
        return None
    try:
        return geometry.load(fp)
    except Exception:
        return None


def escape_demand(design) -> dict:
    """Signal layers needed to escape the densest part, and which part sets it.

    Counts only the rows that actually carry signals. A ball row is escaped for
    free if everything in it is power or ground, because those drop straight to
    a plane -- which is why a 784-ball package does not need 14 signal layers.
    """
    worst = {"ref": "", "rows": 0, "signal_pins": 0, "signal_layers": 1}
    for ref, inst in sorted(design.instances.items()):
        pins = inst.part.pins
        if len(pins) < FINE_PITCH_MIN_PINS:
            continue
        geom = _geom_for(design, ref)
        if geom is None or not geom.pads:
            continue
        rings = _pad_rings(geom.pads)
        # The escape demand is set by the deepest ring that carries a signal.
        # Power and ground balls do not escape at all -- they drop straight to
        # a plane -- which is why a 784-ball package does not need 14 layers.
        deepest, signal = 0, 0
        for p in pins:
            net = design.net_of(ref, p.number)
            if net is None or net.is_power or net.name.upper().startswith("GND"):
                continue
            signal += 1
            deepest = max(deepest, rings.get(p.number, 0))
        if not signal:
            continue
        rows = deepest + 1
        layers = max(1, int(math.ceil(rows / float(ROWS_PER_SIGNAL_LAYER))))
        if layers > worst["signal_layers"]:
            worst = {"ref": ref, "rows": rows, "signal_pins": signal,
                     "signal_layers": layers, "pins": len(pins)}
    return worst


def rail_demand(design) -> dict:
    """Plane layers the power distribution wants."""
    heavy = []
    for name, rail in sorted(design.rails.items()):
        if rail.kind == "input":
            continue
        if float(getattr(rail, "budget_ma", 0.0) or 0.0) >= PLANE_RAIL_MA:
            heavy.append(name)
    total = len([r for r in design.rails.values() if r.kind != "input"])
    planes = max(1, int(math.ceil(total / float(RAILS_PER_PLANE))))
    return {"rails": total, "heavy": heavy, "power_planes": planes}


def estimate(design, via_in_pad: bool = False) -> dict:
    """Minimum copper layers, with the term that set it.

    Signal layers come from the escape demand; every signal layer needs an
    adjacent plane, and the outer two signal layers can share references with
    the inner ones, so the plane count is ``signal + 1`` for a symmetric stack.
    Power planes are counted inside that total, not on top of it -- a power
    plane references the signal layer beside it just as a ground plane does,
    provided it is not split under one.
    """
    esc = escape_demand(design)
    rails = rail_demand(design)

    if via_in_pad:
        # The row-depth model does not survive this process choice, and saying
        # so is more useful than adjusting it. "One escaped row per signal
        # layer per side" is arithmetic about *dogbone* geometry: a via beside
        # the ball, a channel between via pads, one 0.09 mm trace through it.
        # With the via inside the pad there is no dogbone and no channel at the
        # ball -- every ball reaches every layer directly -- so ring depth
        # stops gating anything.
        #
        # What gates it instead is how many escapes fit radially between via
        # antipads at the package perimeter, per layer. That is a real
        # constraint and it is NOT modelled here: doing it properly needs the
        # antipad geometry and a per-layer channel count, and inventing a
        # figure would be worse than reporting the gap. So the escape term is
        # withdrawn rather than satisfied, and the count falls to the power
        # distribution, which is modelled.
        esc = dict(esc, signal_layers=2, suspended="via_in_pad",
                   note="row-depth model withdrawn; channel capacity unmodelled")

    signal = max(2, esc["signal_layers"])
    planes = max(signal + 1, rails["power_planes"] + 2)
    total = signal + planes
    # Fabricators build even counts; an odd stack is unbalanced and warps.
    if total % 2:
        total += 1

    if esc.get("suspended"):
        driver = ("power distribution: %d rails want %d plane(s). BGA escape "
                  "not counted -- via-in-pad declared, and the row-depth model "
                  "does not apply to it (channel capacity is unmodelled)"
                  % (rails["rails"], rails["power_planes"]))
    elif esc["signal_layers"] >= rails["power_planes"]:
        driver = ("BGA escape: %s needs %d signal layer(s) for %d signal balls "
                  "over %d row(s)" % (esc["ref"] or "-", esc["signal_layers"],
                                      esc.get("signal_pins", 0), esc["rows"]))
    else:
        driver = ("power distribution: %d rails want %d plane(s)"
                  % (rails["rails"], rails["power_planes"]))

    return {"layers": total, "signal_layers": signal, "plane_layers": planes,
            "driver": driver, "escape": esc, "power": rails}


def check(design, board) -> dict:
    """Compare a board's declared layer count against the estimate."""
    est = estimate(design, via_in_pad=bool(getattr(board, "via_in_pad", False)))
    declared = int(getattr(board, "layers", 0) or 0)
    est["declared"] = declared
    est["sufficient"] = declared >= est["layers"]
    return est


def text(design, board=None) -> str:
    est = check(design, board) if board is not None else estimate(design)
    out = ["LAYER DEMAND -- %s" % design.name, "=" * 60,
           "minimum        : %d layers (%d signal + %d plane)"
           % (est["layers"], est["signal_layers"], est["plane_layers"]),
           "set by         : %s" % est["driver"]]
    e = est["escape"]
    if e["ref"]:
        out.append("densest part   : %s, %d pins, %d signal, %d row(s)"
                   % (e["ref"], e.get("pins", 0), e.get("signal_pins", 0),
                      e["rows"]))
    p = est["power"]
    out.append("rails          : %d (%d over %.0f mA: %s)"
               % (p["rails"], len(p["heavy"]), PLANE_RAIL_MA,
                  ", ".join(p["heavy"]) or "none"))
    if "declared" in est:
        out.append("declared       : %d -- %s"
                   % (est["declared"],
                      "ok" if est["sufficient"] else "NOT ENOUGH"))
    return "\n".join(out)
