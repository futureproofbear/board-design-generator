"""Congestion estimate for a placement, before anything is routed.

The placement objective has terms for wirelength, overlap, board containment
and bin density. It has none for **routability** -- how much routing demand
crosses each region against how much channel that region has -- and the cost
of that shows up as a 6.3-point spread in routing completion across four
placement seeds (D-070) that the placer cannot see and can only be sampled
for.

Density is not a substitute, and that is measured rather than asserted:
spreading the placement evens the bin occupancy and makes routing *worse*,
monotonically, by 7.6 points (D-073). Occupancy says where the parts are.
Congestion says where the wires have to go, which is a different map -- a
sparse region crossed by forty nets is congested and a dense region whose
parts talk only to each other is not.

The estimator is RUDY (Spindler & Johannes, *Fast and Accurate Routing Demand
Estimation for Global Placement*, DATE 2007): each net spreads its own
wirelength uniformly over its bounding box, so a net contributes
``(w + h) / (w * h)`` of demand per unit area to every bin its box covers.
It needs no routing, costs one pass over the netlist, and is the standard
cheap proxy a modern placer optimises against.

What it is for here is **screening**: rank candidate placements without
routing them. Whether it actually ranks them correctly on this board is an
empirical question with a known answer to check against -- four seeds whose
completion has been measured -- and :func:`validate` is that check.
"""

from __future__ import annotations

import math


DEFAULT_BINS = 16


class CongestionMap:
    """Per-bin routing demand and supply, in millimetres of track."""

    def __init__(self, x0, y0, w, h, bins):
        self.x0 = x0
        self.y0 = y0
        self.w = w
        self.h = h
        self.n = bins
        self.cw = w / bins
        self.ch = h / bins
        self.demand = [[0.0] * bins for _ in range(bins)]
        self.supply = [[0.0] * bins for _ in range(bins)]

    # -- scalars a caller can rank placements by -----------------------
    @property
    def overflow(self) -> float:
        """Total demand that exceeds supply, in mm of track.

        The quantity that matters: a bin with twice the channel it needs does
        not make up for a neighbour with half, because a track cannot be
        routed in the wrong bin. Summing only the *excess* is what keeps this
        from averaging a real problem away.
        """
        return sum(max(0.0, self.demand[i][j] - self.supply[i][j])
                   for i in range(self.n) for j in range(self.n))

    @property
    def overflow_ratio(self) -> float:
        """Overflow as a fraction of total demand -- scale free."""
        total = sum(self.demand[i][j]
                    for i in range(self.n) for j in range(self.n))
        return self.overflow / total if total else 0.0

    @property
    def peak(self) -> float:
        """Worst bin's demand/supply ratio."""
        out = 0.0
        for i in range(self.n):
            for j in range(self.n):
                s = self.supply[i][j]
                if s > 0:
                    out = max(out, self.demand[i][j] / s)
        return out

    def text(self) -> str:
        rows = ["demand / supply per bin (>1.00 is oversubscribed):"]
        for i in range(self.n):
            rows.append("   " + " ".join(
                "%5.2f" % (self.demand[i][j] / self.supply[i][j]
                           if self.supply[i][j] > 0 else 0.0)
                for j in range(self.n)))
        rows.append("overflow %.0f mm, ratio %.3f, peak %.2f"
                    % (self.overflow, self.overflow_ratio, self.peak))
        return "\n".join(rows)


def rudy(layout, ctx, *, bins: int = DEFAULT_BINS, layers: int = 4,
         pitch_mm: float = 0.1178, nets=None) -> CongestionMap:
    """Routing demand and channel supply per bin, from a placement alone.

    ``layers`` and ``pitch_mm`` describe the routing resource the board
    actually has -- four signal layers on a 0.1178 mm lattice here -- so
    supply is in the same units as demand and the two can be subtracted.

    Courtyards are taken out of supply on the outer layer only: a part blocks
    the surface it sits on, and routing under it on an inner layer is normal.
    """
    u = layout.board.usable
    cm = CongestionMap(u.x0, u.y0, u.w, u.h, bins)

    # -- supply: channel-millimetres per bin ---------------------------
    # A bin of area A offers `A / pitch` mm of track per layer: `pitch` is the
    # centre-to-centre spacing a track needs, so one square millimetre carries
    # `1 / pitch` millimetres of it.
    bin_area = cm.cw * cm.ch
    per_layer = bin_area / pitch_mm
    for i in range(bins):
        for j in range(bins):
            cm.supply[i][j] = per_layer * layers

    for ref, p in layout.placements.items():
        if ref not in getattr(ctx, "keepout", {}):
            continue
        b = ctx.keepout_box(p)
        for i in range(bins):
            by0 = u.y0 + i * cm.ch
            by1 = by0 + cm.ch
            for j in range(bins):
                bx0 = u.x0 + j * cm.cw
                bx1 = bx0 + cm.cw
                ox = min(b.x1, bx1) - max(b.x0, bx0)
                oy = min(b.y1, by1) - max(b.y0, by0)
                if ox > 0 and oy > 0:
                    # one layer's worth of that area, not all four
                    cm.supply[i][j] -= (ox * oy) / pitch_mm
    for i in range(bins):
        for j in range(bins):
            cm.supply[i][j] = max(cm.supply[i][j], 1e-9)

    # -- demand: RUDY --------------------------------------------------
    names = list(nets if nets is not None else ctx.routable_nets)
    for name in names:
        pads = ctx.net_pads.get(name) or ()
        xs, ys = [], []
        for pd in pads:
            pl = layout.placements.get(pd.ref)
            if pl is None:
                continue
            x, y = ctx.pad_xy(pl, pd)
            xs.append(x)
            ys.append(y)
        if len(xs) < 2:
            continue
        nx0, nx1 = min(xs), max(xs)
        ny0, ny1 = min(ys), max(ys)
        w = max(nx1 - nx0, pitch_mm)
        h = max(ny1 - ny0, pitch_mm)
        # The net's own wirelength, spread over its bounding box: HPWL per
        # unit area. A net whose pads sit on top of each other is a point
        # source and a net crossing the board is a thin smear -- which is the
        # behaviour wanted, because the second one is the net that gets in
        # everyone's way.
        per_area = (w + h) / (w * h)
        for i in range(bins):
            by0 = u.y0 + i * cm.ch
            by1 = by0 + cm.ch
            oy = min(ny1, by1) - max(ny0, by0)
            if oy <= 0:
                continue
            for j in range(bins):
                bx0 = u.x0 + j * cm.cw
                bx1 = bx0 + cm.cw
                ox = min(nx1, bx1) - max(nx0, bx0)
                if ox > 0:
                    cm.demand[i][j] += per_area * ox * oy
    return cm


def validate(measured: dict, estimated: dict) -> dict:
    """Rank correlation between predicted congestion and measured completion.

    ``measured`` maps a label to routing completion, ``estimated`` the same
    labels to an overflow figure. Returns Spearman rho and whether the
    estimator picked the placement that actually routed best.

    This exists because an estimator nobody checked is a number, not a
    prediction -- and this project has been caught before by a metric that
    looked authoritative and measured the wrong thing.
    """
    keys = [k for k in measured if k in estimated]
    if len(keys) < 3:
        return {"n": len(keys), "rho": None, "picks_best": None}

    def ranks(vals):
        order = sorted(range(len(vals)), key=lambda i: vals[i])
        out = [0.0] * len(vals)
        for pos, i in enumerate(order):
            out[i] = pos
        return out

    mv = [measured[k] for k in keys]
    ev = [estimated[k] for k in keys]
    rm, re_ = ranks(mv), ranks(ev)
    n = len(keys)
    d2 = sum((rm[i] - re_[i]) ** 2 for i in range(n))
    rho = 1.0 - 6.0 * d2 / (n * (n * n - 1))
    best_measured = max(keys, key=lambda k: measured[k])
    best_predicted = min(keys, key=lambda k: estimated[k])
    return {"n": n, "rho": round(rho, 3),
            "picks_best": best_predicted == best_measured,
            "best_measured": best_measured,
            "best_predicted": best_predicted}
