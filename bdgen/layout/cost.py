"""The placement cost model.

One implementation, shared by every placer.  That is the point: if the
analytic placer optimises a different wirelength than the genetic placer
reports, comparing them is meaningless, and if either optimises a different
pad position than the router uses, both are optimising a fiction.

Four terms, each from a named source:

``hpwl``
    Half-perimeter wirelength over **pad** positions.  Universal, and the one
    number every paper in this area reports.

``wa``
    Weighted-average wirelength (Hsu et al., adopted by NS-Place eq. in
    sec. III.C).  A smooth, differentiable surrogate for HPWL:

        Wa(e)_x = sum_i x_i e^{x_i/c} / sum_i e^{x_i/c}
                  - sum_i x_i e^{-x_i/c} / sum_i e^{-x_i/c}

    As ``c -> 0`` this converges to HPWL from below.  HPWL itself has zero
    gradient for every pin that is not currently the extreme one, which is why
    a gradient placer cannot use it directly.

``density``
    Bin-based smoothed overlap (NS-Place eq. 3, after APlace).  Spreads
    components without the hard non-overlap constraint that makes the problem
    combinatorial.

``net_separation``
    The distinctive term from Cheng, Ho & Holtz, *Net Separation-Oriented PCB
    Placement via Margin Maximization* (arXiv:2210.14259).  Rectilinear
    congestion estimates are pessimistic; this instead models a net's routing
    region as the **convex hull of its pins** and penalises pairs of hulls that
    are not separated by a margin.  The formulation is an SVM: for nets ``e``
    and ``e'`` with pin matrices ``A_e``, ``A_e'``,

        f = ||(-A_e u + (gamma+1))_+||^2 + ||(A_e' u - (gamma-1))_+||^2

    minimised over the separating hyperplane ``(u, gamma)``.  Zero exactly when
    the hulls are separated with unit margin.  Their reported effect is the
    reason it is here: up to 25% shorter routed wirelength, 50% fewer vias and
    79% fewer design-rule violations against wirelength-minimal placement.

Overlap and board containment are also here, as the constraint terms the
genetic and refinement placers treat as objectives.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from bdgen.layout.model import ROTATIONS, BOTTOM


# --------------------------------------------------------------------------
# Vectorised state
# --------------------------------------------------------------------------

class PlacementState:
    """Placement as flat numpy arrays, with pad positions derivable.

    Component order is ``ctx.refs``.  ``rot`` is an index into
    :data:`bdgen.layout.model.ROTATIONS`, and ``side`` is 0 for top, 1 for
    bottom -- both integer, because both are discrete decisions and treating
    them as continuous is how a placer ends up asking for a 37-degree rotation.
    """

    def __init__(self, ctx, layout=None):
        self.ctx = ctx
        self.refs = list(ctx.refs)
        self.n = len(self.refs)
        self.idx = {r: i for i, r in enumerate(self.refs)}

        self.x = np.zeros(self.n)
        self.y = np.zeros(self.n)
        self.rot = np.zeros(self.n, dtype=np.int64)
        self.side = np.zeros(self.n, dtype=np.int64)
        self.locked = np.zeros(self.n, dtype=bool)

        # courtyard, in footprint-local coordinates, as half-extents about the
        # footprint origin plus the courtyard's own offset from that origin
        self.cw = np.zeros(self.n)
        self.ch = np.zeros(self.n)
        self.cox = np.zeros(self.n)
        self.coy = np.zeros(self.n)
        for i, ref in enumerate(self.refs):
            k = ctx.keepout[ref]
            self.cw[i] = k.w
            self.ch[i] = k.h
            self.cox[i] = k.cx
            self.coy[i] = k.cy

        # flat pad table, grouped by net
        nets = ctx.signal_nets
        self.nets = list(nets)
        owner, lx, ly, start = [], [], [], []
        for name in self.nets:
            start.append(len(owner))
            for pd in ctx.net_pads[name]:
                owner.append(self.idx[pd.ref])
                lx.append(pd.local_x)
                ly.append(pd.local_y)
        self.pad_owner = np.asarray(owner, dtype=np.int64)
        self.pad_lx = np.asarray(lx, dtype=float)
        self.pad_ly = np.asarray(ly, dtype=float)
        self.net_start = np.asarray(start + [len(owner)], dtype=np.int64)
        self.net_size = np.diff(self.net_start)

        # Per-net importance for the wirelength objective.  Defaults to 1.0 for
        # every net, so nothing changes unless a caller asks for weighting.
        #
        # Counting nets equally is a real modelling error, not a simplification.
        # The AD9747 DAC on this board has 32 LVCMOS bus nets to the FPGA and 2
        # analogue output nets to its SMA connectors; unweighted, the digital
        # bus outvotes the analogue outputs 16:1 and the placer puts a 250 MSPS
        # analogue output 90 mm from the connector it drives.  The bus needs
        # length *matching* and tolerates length; the analogue output does not
        # tolerate any.
        self.net_weight = np.ones(len(self.nets))
        weights = getattr(ctx, "net_weights", None)
        if weights:
            self.net_weight = np.array(
                [net_weight_for(ctx.design, n, weights) for n in self.nets])

        # component -> the net indices it touches.  Needed so a single-component
        # move can be scored by recomputing only the nets it can affect; a
        # rotation sweep that re-evaluates the whole board per trial costs
        # about a thousand full evaluations per pass.
        self.comp_nets = [[] for _ in range(self.n)]
        for k in range(len(self.nets)):
            a, b = self.net_start[k], self.net_start[k + 1]
            for i in set(self.pad_owner[a:b].tolist()):
                self.comp_nets[i].append(k)

        # Aux-to-parent associations, when the context carries them.  Built
        # here so every placer and every evaluate() call sees the same table --
        # a term only some code paths know about is worse than no term.
        self.assoc_aux = np.zeros(0, dtype=np.int64)
        self.assoc_parent = np.zeros(0, dtype=np.int64)
        self.assoc_aux_local = np.zeros((0, 2))
        self.assoc_parent_pads = []
        pairs = getattr(ctx, "ownership", None)
        if pairs:
            build_associations(self, pairs)

        self.matched_sets = []
        msets = getattr(ctx, "matched", None)
        if msets:
            build_matched(self, msets)

        self.between = []
        bitems = getattr(ctx, "between", None)
        if bitems:
            build_between(self, bitems)

        # Functional-block regions from :mod:`bdgen.layout.floorplan`, when a
        # floorplan has been attached.  Absent by default, so a design with no
        # declared blocks -- and every existing caller -- carries no term.
        self.region_i = np.zeros(0, dtype=np.int64)
        self.region_box = np.zeros((0, 4))
        self.region_of = {}
        regions = getattr(ctx, "block_regions", None)
        if regions:
            build_regions(self, regions)

        self.cluster = None

        if layout is not None:
            self.load(layout)

    # -- transfer ---------------------------------------------------------
    def load(self, layout) -> "PlacementState":
        for ref, p in layout.placements.items():
            i = self.idx.get(ref)
            if i is None:
                continue
            self.x[i] = p.x
            self.y[i] = p.y
            self.rot[i] = int(round((p.rotation % 360.0) / 90.0)) % 4
            self.side[i] = 1 if p.side == BOTTOM else 0
            self.locked[i] = p.locked
        if any(p.cluster >= 0 for p in layout.placements.values()):
            self.cluster = np.array(
                [layout.placements[r].cluster if r in layout.placements else -1
                 for r in self.refs], dtype=np.int64)
        return self

    def store(self, layout) -> None:
        from bdgen.layout.model import Placement, TOP
        for i, ref in enumerate(self.refs):
            old = layout.placements.get(ref)
            p = Placement(
                ref=ref, x=float(self.x[i]), y=float(self.y[i]),
                rotation=ROTATIONS[int(self.rot[i]) % 4],
                side=BOTTOM if self.side[i] else TOP,
                locked=bool(self.locked[i]),
                cluster=old.cluster if old else -1)
            layout.placements[ref] = p

    def copy(self) -> "PlacementState":
        s = PlacementState.__new__(PlacementState)
        s.__dict__.update(self.__dict__)
        for k in ("x", "y", "rot", "side"):
            setattr(s, k, getattr(self, k).copy())
        return s

    # -- derived geometry -------------------------------------------------
    def _rot_terms(self):
        """cos/sin per component, and the y-mirror factor for flipped parts.

        The negation is KiCad's rotation sense, not an error -- see the note in
        :func:`bdgen.layout.geometry.transform`.  This must stay identical to
        that function: it is the vectorised copy of it, and the two disagreeing
        means the placer optimises one geometry and the board is built to
        another.
        """
        a = np.radians(-np.asarray(ROTATIONS)[self.rot % 4])
        mirror = np.where(self.side == 1, -1.0, 1.0)
        a = a * mirror                        # flipped parts negate rotation
        return np.cos(a), np.sin(a), mirror

    def pad_xy(self):
        """Board coordinates of every pad in the flat table."""
        ca, sa, mirror = self._rot_terms()
        o = self.pad_owner
        lx = self.pad_lx
        ly = self.pad_ly * mirror[o]
        return (self.x[o] + lx * ca[o] - ly * sa[o],
                self.y[o] + lx * sa[o] + ly * ca[o])

    def courtyard_boxes(self):
        """``(x0, y0, x1, y1)`` arrays for every component's courtyard."""
        ca, sa, mirror = self._rot_terms()
        ox = self.cox
        oy = self.coy * mirror
        cx = self.x + ox * ca - oy * sa
        cy = self.y + ox * sa + oy * ca
        # a quarter turn swaps width and height
        swap = (self.rot % 2) == 1
        w = np.where(swap, self.ch, self.cw)
        h = np.where(swap, self.cw, self.ch)
        return cx - 0.5 * w, cy - 0.5 * h, cx + 0.5 * w, cy + 0.5 * h


# --------------------------------------------------------------------------
# Wirelength
# --------------------------------------------------------------------------

#: Default importance by net class.  A weight is a statement about how much a
#: millimetre costs on that net, so the ordering is the one an SI engineer would
#: give: the analogue signal chain and clocks first, buses that only need
#: matching in the middle, and rails last because they are planes, not traces.
#: What a millimetre costs on a *point-to-point supply*: a rail with one
#: regulator and one or two consumers, rather than a distribution rail.
#:
#: The distinction is what makes this derivable at all. ``VDD_3V3`` on this board
#: touches dozens of parts and pulls in every direction at once; weighting it
#: would be meaningless. ``VDD_1V0_PHY`` touches exactly two active parts, U33
#: and the PHY it feeds, and it was placed with **65.4 mm** between them -- a
#: 1.0 V core rail, where that length is IR drop the regulator cannot sense and
#: transient response the decoupling cannot supply.
#:
#: Measured on this design before the change: U33 to U8 65.4 mm, U30 to U6
#: 46.5 mm, U28 to U4 43.5 mm, U29 to U5 25.1 mm. Every one of these rails is a
#: low-noise LDO placed specifically to be quiet at a converter or a reference,
#: and none of them was near it.
#:
#: Lower than a port net, because a supply has decoupling to help it and a
#: signal does not.
SUPPLY_NET_WEIGHT = 45.0

#: Above this many *active* members a rail is a distribution net, not a
#: point-to-point supply, and weighting it pulls parts in contradictory
#: directions.
#:
#: Four, not three. At three, ``VDD_3V3_CLK`` was excluded -- U29 feeding U5 and
#: Y1, with the temperature sensor on the same rail, is four active parts -- and
#: that is the single rail on this board whose whole reason for existing is to be
#: quiet at the clock block. A threshold that excludes the motivating case is the
#: wrong threshold. ``VDD_3V3`` at dozens of members is still nowhere near it.
SUPPLY_NET_MAX_ACTIVE = 4


def supply_nets(design) -> dict:
    """``{net_name: weight}`` for rails that go from one regulator to one load.

    Uses the declared power tree rather than guessing from names: a rail counts
    only if ``Rail.source_ref`` names a part that is actually in the design, so
    an input rail arriving through a connector is left alone -- there is nothing
    on this board for it to be near.
    """
    out = {}
    for name, rail in getattr(design, "rails", {}).items():
        src = getattr(rail, "source_ref", "")
        if not src or src not in design.instances:
            continue
        net = design.nets.get(name)
        if net is None:
            continue
        active = {c.ref for c in net.connections
                  if c.ref[:1].upper() in ("U", "Q", "Y", "J")}
        if 2 <= len(active) <= SUPPLY_NET_MAX_ACTIVE:
            out[name] = SUPPLY_NET_WEIGHT
    return out


#: What a millimetre costs on a *port* net: one joining a connector to the
#: device that drives it. Same tier as a frequency source, and for related
#: reasons.
#:
#: Three things make these nets matter more than their net class suggests. The
#: connector's position is fixed by the enclosure, so the device has to come to
#: it and the optimiser is the only thing that can move. They are where cables
#: leave the board, so a long stub is the board's radiating antenna and its
#: receiving one. And they are short nets with two or three nodes, so weighting
#: them heavily buys adjacency almost free -- nothing else is competing for that
#: position.
#:
#: On this design every one of them sat at the ``default`` weight of 1.0, except
#: the Ethernet MDI pairs at 4.0. The results were what that implies: the USB
#: ULPI PHY placed 23.3 mm from the USB-A host it drives, and the USB-UART bridge
#: **58.8 mm** from the micro USB connector it exists to serve. Neither is a
#: placer failure -- the placer was told those nets were worth a millimetre of
#: anything else.
PORT_NET_WEIGHT = 25.0

#: A net with more nodes than this is a bus or a plane, not a port.
PORT_NET_MAX_NODES = 5


def _is_connector_ref(design, ref: str) -> bool:
    inst = design.instances.get(ref)
    if inst is None:
        return False
    if ref[:1].upper() == "J":
        return True
    fp = (inst.footprint or inst.part.footprint or "").lower()
    return fp.startswith("connector") or ":conn" in fp


def port_nets(design) -> dict:
    """``{net_name: weight}`` for nets joining a connector to a device.

    Requires exactly one connector on the net, so a net running between two
    connectors -- a jumper, or a signal passed straight through -- is left alone:
    both ends are already fixed and pulling them together is meaningless.

    Skips anything with more than ``PORT_NET_MAX_NODES`` nodes, which keeps
    supplies, grounds and buses out. A connector's power pins share a net with
    dozens of parts; its signal pins do not.
    """
    out = {}
    for name, net in design.nets.items():
        refs = {c.ref for c in net.connections}
        if len(refs) > PORT_NET_MAX_NODES or len(refs) < 2:
            continue
        conns = [r for r in refs if _is_connector_ref(design, r)]
        if len(conns) != 1:
            continue
        actives = [r for r in refs - set(conns)
                   if r[:1].upper() in ("U", "Q", "Y")]
        if not actives:
            continue
        out[name] = PORT_NET_WEIGHT
    return out


#: What a millimetre costs on the output net of a frequency source: above the
#: generic ``clock`` class, below the RF signal path.
#:
#: The first version of this was 80.0, placed *above* RF on the argument that an
#: oscillator's load capacitance is part of its tuning, so a long output net
#: pulls the frequency and degrades the phase noise of everything derived from
#: it. That argument is sound for a **bare crystal with external load
#: capacitors** -- and this board has none. Y1 through Y4 are all oscillator
#: *modules*: an ABLNO VCXO, two TCXOs and a SiT9365 LVDS part, each with an
#: internal driver and a buffered output. Their output nets are not part of any
#: resonant circuit, and nothing about their length detunes anything.
#:
#: The real reasons to keep them short are EMI -- a fast clock on a long trace is
#: the best antenna on most boards -- edge integrity, and the fact that crosstalk
#: onto a clock costs jitter on every derived signal rather than one bit error.
#: Those are worth more than a generic net and less than the analogue path they
#: would interfere with, which is where 25.0 sits.
#:
#: The 80.0 was caught by ``test_placement_beats_a_random_layout``, which the
#: change pushed 0.9% past its threshold: weighting three nets at 80 included
#: ``ETH_REFCLK_P/N``, and pulling a 784-ball BGA toward a 3.2 mm oscillator is
#: expensive in every other net that BGA touches. A weight that has to drag the
#: largest part on the board is a weight making a claim it cannot support.
FREQUENCY_SOURCE_WEIGHT = 25.0

#: Library part keys that denote a frequency source.
FREQUENCY_SOURCE_KEYS = ("XTAL", "XTAL_VCXO", "XTAL_LVDS", "OSC", "TCXO",
                         "VCXO", "XO")

#: Substrings in an MPN or footprint that denote one, for parts that did not
#: come from a key above.
FREQUENCY_SOURCE_TOKENS = ("TCXO", "VCXO", "OSCILLATOR", "CRYSTAL", "XTAL")


def is_frequency_source(inst) -> bool:
    """Whether an instance generates a frequency rather than consuming one."""
    key = (getattr(inst.part, "key", "") or "").upper()
    if key in FREQUENCY_SOURCE_KEYS:
        return True
    hay = "%s %s" % ((inst.part.mpn or ""),
                     (inst.footprint or inst.part.footprint or ""))
    return any(t in hay.upper() for t in FREQUENCY_SOURCE_TOKENS)


def frequency_source_nets(design) -> dict:
    """``{net_name: weight}`` for every output net of every frequency source.

    Only *output* pins, so the tuning-voltage and supply nets of a VCXO are not
    swept up with the clock it generates -- those have their own, different
    requirements, and giving a control voltage the weight of a clock would pull
    the loop filter into the oscillator instead of the other way round.
    """
    out = {}
    for ref, inst in design.instances.items():
        if not is_frequency_source(inst):
            continue
        for pin in inst.part.pins:
            name = (pin.name or "").upper()
            if "OUT" not in name:
                continue
            net = design.net_of(ref, pin.number)
            if net is not None:
                out[net.name] = FREQUENCY_SOURCE_WEIGHT
    return out


DEFAULT_NET_WEIGHTS = {
    "analog": 40.0,
    "rf": 40.0,
    "clock": 12.0,
    "ddr4_clk": 8.0,
    "lvds": 4.0,
    "sgmii": 4.0,
    "ddr4_data": 2.0,
    "ddr4_addr": 1.5,
    "default": 1.0,
    "power": 0.25,
}


def net_weight_for(design, name: str, table: dict) -> float:
    """Weight for one net: an exact name match wins, then its net class.

    Name-first because criticality is a property of the *signal*, not of the
    impedance class it happens to share.  ``RF_DAC_OUT0`` and a general-purpose
    GPIO are both in net class ``default`` on this board, and they are not
    remotely equally important.
    """
    if name in table:
        return float(table[name])
    net = design.nets.get(name)
    cls = net.net_class if net is not None else "default"
    if cls in table:
        return float(table[cls])
    return float(table.get("default", 1.0))


def _per_net(values, start, reducer):
    """Segmented reduce over the flat pad table."""
    if len(values) == 0:
        return np.zeros(len(start) - 1)
    return reducer(values, start[:-1])


def hpwl(st: PlacementState) -> float:
    """Total half-perimeter wirelength over pad positions, in mm."""
    px, py = st.pad_xy()
    if len(px) == 0:
        return 0.0
    s = st.net_start
    xmax = np.maximum.reduceat(px, s[:-1])
    xmin = np.minimum.reduceat(px, s[:-1])
    ymax = np.maximum.reduceat(py, s[:-1])
    ymin = np.minimum.reduceat(py, s[:-1])
    keep = st.net_size > 1
    return float(np.sum((xmax - xmin)[keep] + (ymax - ymin)[keep]))


def weighted_hpwl(st: PlacementState) -> float:
    """HPWL with each net scaled by its importance.

    Reported alongside plain ``hpwl`` rather than replacing it: the unweighted
    number is what every paper in this area quotes, so it has to stay
    comparable, while the weighted one is what the placer is actually
    minimising.
    """
    px, py = st.pad_xy()
    if len(px) == 0:
        return 0.0
    s = st.net_start
    span = ((np.maximum.reduceat(px, s[:-1]) - np.minimum.reduceat(px, s[:-1]))
            + (np.maximum.reduceat(py, s[:-1])
               - np.minimum.reduceat(py, s[:-1])))
    keep = st.net_size > 1
    return float(np.sum((span * st.net_weight)[keep]))


def hpwl_per_net(st: PlacementState) -> dict:
    px, py = st.pad_xy()
    s = st.net_start
    out = {}
    if len(px) == 0:
        return out
    xmax = np.maximum.reduceat(px, s[:-1])
    xmin = np.minimum.reduceat(px, s[:-1])
    ymax = np.maximum.reduceat(py, s[:-1])
    ymin = np.minimum.reduceat(py, s[:-1])
    for k, name in enumerate(st.nets):
        if st.net_size[k] > 1:
            out[name] = float((xmax[k] - xmin[k]) + (ymax[k] - ymin[k]))
    return out


def build_associations(st: PlacementState, pairs) -> None:
    """Precompute the pad-level pull from each aux component to its parent.

    ``pairs`` is ``[(aux_ref, parent_ref)]``.  For each pair the shared supply
    net is found and both parts' pads on it are recorded, so the objective is
    the distance between the *pads* that actually carry the current -- not
    between component centroids.  That distinction is the whole point: a
    decoupling capacitor exists to close a loop from a supply pin, through the
    cap, back to ground, and it is the loop's *area* that determines whether it
    works.  Centroid distance is a poor proxy for that on a 23 mm BGA whose
    supply pads are spread across the package.

    A parent may have many pads on the net -- U1 has dozens of VDD balls -- so
    all of them are kept and the nearest is chosen at evaluation time.  Anchoring
    to an arbitrary one would let the placer satisfy the term by moving a cap
    towards a ball on the far side of the die.
    """
    ctx = st.ctx
    design = ctx.design
    st.assoc_aux = []
    st.assoc_parent = []
    st.assoc_aux_local = []
    st.assoc_parent_pads = []

    for aux, parent in pairs:
        if aux not in st.idx or parent not in st.idx:
            continue
        shared = [n for n, net in design.nets.items()
                  if any(c.ref == aux for c in net.connections)
                  and any(c.ref == parent for c in net.connections)]
        # prefer the supply net over ground: the cap's job is to hold that rail
        # up locally, and the rail pad is the one whose distance sets the loop
        rails = [n for n in shared if not _is_gnd_name(n)]
        chosen = (rails or shared)
        if not chosen:
            continue
        name = sorted(chosen)[0]
        net = design.nets[name]
        aux_pads = [ctx.pads.get(aux, {}).get(c.pin)
                    for c in net.connections if c.ref == aux]
        par_pads = [ctx.pads.get(parent, {}).get(c.pin)
                    for c in net.connections if c.ref == parent]
        aux_pads = [p for p in aux_pads if p is not None]
        par_pads = [p for p in par_pads if p is not None]
        if not aux_pads or not par_pads:
            continue
        st.assoc_aux.append(st.idx[aux])
        st.assoc_parent.append(st.idx[parent])
        st.assoc_aux_local.append((aux_pads[0].x, aux_pads[0].y))
        st.assoc_parent_pads.append(
            np.array([(p.x, p.y) for p in par_pads], dtype=float))

    st.assoc_aux = np.asarray(st.assoc_aux, dtype=np.int64)
    st.assoc_parent = np.asarray(st.assoc_parent, dtype=np.int64)
    st.assoc_aux_local = np.asarray(st.assoc_aux_local, dtype=float) \
        if len(st.assoc_aux_local) else np.zeros((0, 2))


def build_matched(st: PlacementState, sets) -> None:
    """Precompute pad references for each matched-distance set.

    ``sets`` is ``[[(a, b), (c, d), ...], ...]`` -- a list of sets, each a list
    of part pairs whose separations must be equal. Stored the same way as the
    association table: the pad on the net the two parts share, so the quantity
    optimised is the length that will actually be routed.
    """
    ctx = st.ctx
    design = ctx.design
    st.matched_sets = []

    for group in sets:
        entries = []
        for a, b in group:
            if a not in st.idx or b not in st.idx:
                continue
            shared = [n for n, net in design.nets.items()
                      if any(c.ref == a for c in net.connections)
                      and any(c.ref == b for c in net.connections)]
            rails = [n for n in shared if not _is_gnd_name(n)]
            chosen = rails or shared
            if not chosen:
                continue
            net = design.nets[sorted(chosen)[0]]
            pa = [ctx.pads.get(a, {}).get(c.pin)
                  for c in net.connections if c.ref == a]
            pb = [ctx.pads.get(b, {}).get(c.pin)
                  for c in net.connections if c.ref == b]
            pa = [q for q in pa if q is not None]
            pb = [q for q in pb if q is not None]
            if not pa or not pb:
                continue
            entries.append((st.idx[a], st.idx[b],
                            np.array([pa[0].x, pa[0].y], dtype=float),
                            np.array([(q.x, q.y) for q in pb], dtype=float)))
        if len(entries) >= 2:
            st.matched_sets.append(entries)


def matched_distances(st: PlacementState) -> list:
    """Per set, the list of realised pad-to-pad distances."""
    out = []
    for entries in getattr(st, "matched_sets", ()):
        out.append([_matched_one(st, e)[0] for e in entries])
    return out


def _matched_one(st: PlacementState, entry):
    """``(distance, unit_vector, i, j)`` for one matched pair."""
    ca, sa, mirror = st._rot_terms()
    i, j, alocal, bpads = entry
    alx = alocal[0]
    aly = alocal[1] * mirror[i]
    ax = st.x[i] + alx * ca[i] - aly * sa[i]
    ay = st.y[i] + alx * sa[i] + aly * ca[i]
    blx = bpads[:, 0]
    bly = bpads[:, 1] * mirror[j]
    bx = st.x[j] + blx * ca[j] - bly * sa[j]
    by = st.y[j] + blx * sa[j] + bly * ca[j]
    d = np.hypot(ax - bx, ay - by)
    t = int(np.argmin(d))
    dist = float(d[t])
    if dist < 1e-9:
        return dist, (0.0, 0.0), i, j
    return dist, ((ax - bx[t]) / dist, (ay - by[t]) / dist), i, j


def matched_cost(st: PlacementState, grad: bool = False):
    """Squared spread of distances within each matched set.

    ``sum over sets, sum over pairs, (d_i - min(d))^2``.

    About the **minimum**, not the mean, and that is the whole design of it.

    Penalising deviation from the mean satisfies equality just as cheaply by
    lengthening the short path as by shortening the long one -- and lengthening
    is cheaper, because nothing resists it. Measured: with a mean-referenced
    penalty at weight 12, the two AD9747 output paths went from 15.6/23.2 mm to
    53.9/64.0 mm. The set became no more equal (spread 7.6 -> 10.0) and the DAC
    ended up on the far side of the board. The term had made retreat the cheapest
    way to comply.

    Referencing the minimum makes the gradient one-sided: the shortest member of
    a set is never pushed outward, and every other member is pulled in towards
    it. Equality is then only ever reached by improving, and the term cannot
    fight the anchor constraints that hold the set short in the first place.

    This is what ``layout.matched_distance`` was reporting and nothing was
    acting on: the two AD9747 output channels came out 17.45 mm and 12.41 mm,
    both individually short enough and 5 mm out of step, which on a 16-bit
    250 MSPS converter is a channel-to-channel gain and phase error created
    entirely by layout.
    """
    sets = getattr(st, "matched_sets", ())
    if not sets:
        return (0.0, np.zeros(st.n), np.zeros(st.n)) if grad else 0.0

    total = 0.0
    gx = np.zeros(st.n) if grad else None
    gy = np.zeros(st.n) if grad else None

    for entries in sets:
        got = [_matched_one(st, e) for e in entries]
        ds = np.array([g[0] for g in got])
        floor = float(ds.min())
        dev = ds - floor
        total += float(np.sum(dev ** 2))
        if not grad:
            continue
        # The floor is held fixed for the gradient step -- the same alternating
        # treatment net_separation gives its separator, and for the same reason:
        # differentiating through the min would make the shortest member push
        # outward to reduce the others' deviation, which is the pathology this
        # formulation exists to avoid.
        for (dist, (ux, uy), i, j), dv in zip(got, dev):
            if dist < 1e-9 or dv <= 0.0:
                continue
            c = 2.0 * float(dv)
            gx[i] += c * ux
            gy[i] += c * uy
            gx[j] -= c * ux
            gy[j] -= c * uy
    return (total, gx, gy) if grad else total


def _is_gnd_name(name: str) -> bool:
    n = (name or "").upper()
    return n.startswith("GND") or n in ("VSS", "AGND", "DGND", "PGND",
                                        "EARTH", "VSSA")


def association_cost(st: PlacementState, grad: bool = False):
    """Total aux-to-parent pad distance, and optionally its gradient.

    Linear in distance rather than squared.  A squared penalty is dominated by
    the few worst pairs and stops pulling once a cap is "close enough", which
    is the wrong shape here: 2 mm versus 1 mm matters as much proportionally as
    50 mm versus 25 mm, because loop inductance is roughly linear in loop
    length.
    """
    n = len(getattr(st, "assoc_aux", ()))
    if n == 0:
        return (0.0, np.zeros(st.n), np.zeros(st.n)) if grad else 0.0

    ca, sa, mirror = st._rot_terms()
    ai, pi = st.assoc_aux, st.assoc_parent

    # aux pad in board coordinates
    alx = st.assoc_aux_local[:, 0]
    aly = st.assoc_aux_local[:, 1] * mirror[ai]
    ax = st.x[ai] + alx * ca[ai] - aly * sa[ai]
    ay = st.y[ai] + alx * sa[ai] + aly * ca[ai]

    total = 0.0
    gx = np.zeros(st.n) if grad else None
    gy = np.zeros(st.n) if grad else None

    for k in range(n):
        j = pi[k]
        pads = st.assoc_parent_pads[k]
        plx = pads[:, 0]
        ply = pads[:, 1] * mirror[j]
        px = st.x[j] + plx * ca[j] - ply * sa[j]
        py = st.y[j] + plx * sa[j] + ply * ca[j]
        dx = ax[k] - px
        dy = ay[k] - py
        d = np.hypot(dx, dy)
        m = int(np.argmin(d))
        dist = float(d[m])
        total += dist
        if grad and dist > 1e-9:
            ux, uy = dx[m] / dist, dy[m] / dist
            gx[ai[k]] += ux
            gy[ai[k]] += uy
            gx[j] -= ux
            gy[j] -= uy

    if grad:
        return total, gx, gy
    return total


def cohesion_cost(st: PlacementState, grad: bool = False):
    """Pull every component towards the centroid of its own cluster.

    Placement has a premise that wirelength alone does not express: components
    that belong to the same functional block belong near one another, whether or
    not many nets happen to run between them.  A DAC, its reference, its
    supply decoupling and the connector it drives are one block; the fact that
    the DAC also has 32 bus nets to the FPGA does not make it part of the FPGA's
    block.

    :mod:`bdgen.layout.cluster` already computes those blocks well -- component
    association score 1.0, cut weight 18 out of a total edge weight of ~1750 --
    and until this term existed the global placer read ``Placement.cluster`` and
    did nothing with it, so the clustering stage's entire output was discarded
    before any coordinate was chosen.

    Linear in distance, so the pull does not fade as a block tightens, and
    normalised by cluster size so a 73-member cluster does not out-pull a
    3-member one purely by weight of numbers.
    """
    cl = getattr(st, "cluster", None)
    if cl is None:
        return (0.0, np.zeros(st.n), np.zeros(st.n)) if grad else 0.0

    x0, y0, x1, y1 = st.courtyard_boxes()
    cx = 0.5 * (x0 + x1)
    cy = 0.5 * (y0 + y1)

    total = 0.0
    gx = np.zeros(st.n) if grad else None
    gy = np.zeros(st.n) if grad else None

    for cid in np.unique(cl):
        if cid < 0:
            continue
        m = np.nonzero(cl == cid)[0]
        if len(m) < 2:
            continue
        mx = float(cx[m].mean())
        my = float(cy[m].mean())
        dx = cx[m] - mx
        dy = cy[m] - my
        d = np.hypot(dx, dy)
        total += float(d.sum()) / len(m)
        if grad:
            nz = d > 1e-9
            scale = 1.0 / len(m)
            gx[m[nz]] += scale * dx[nz] / d[nz]
            gy[m[nz]] += scale * dy[nz] / d[nz]
    return (total, gx, gy) if grad else total


def build_regions(st: PlacementState, regions: dict) -> None:
    """Resolve ``{ref: (x0, y0, x1, y1)}`` to index and box arrays."""
    idx, boxes = [], []
    for ref, box in sorted(regions.items()):
        i = st.idx.get(ref)
        if i is None:
            continue
        idx.append(i)
        boxes.append([float(v) for v in box])
    st.region_i = np.asarray(idx, dtype=np.int64)
    st.region_box = np.asarray(boxes, dtype=float).reshape(len(boxes), 4)
    #: ``{component index: (x0, y0, x1, y1)}`` -- the same table by lookup, for
    #: the legaliser's free-space search, which scores one candidate position
    #: for one part at a time and cannot use the vectorised form.
    st.region_of = {int(i): tuple(b) for i, b in zip(idx, boxes)}


def region_cost(st: PlacementState, grad: bool = False):
    """How far each part's courtyard sticks out of its functional block's region.

    One-sided and linear: a part pays for the millimetres of overhang on each
    axis and pays exactly nothing anywhere inside the rectangle.  That is what
    makes a region a *bound* rather than a target -- inside it, wirelength,
    association and cohesion still decide where the part goes, so a block does
    not spread to fill the area it was given.  D-047 measured what spreading
    costs this router: four points of routing completion for a 15% rise in
    wirelength, so a term that filled regions would be re-running a settled
    experiment.

    Measured on the *courtyard box*, not the origin, because the thing that has
    to be inside the region is the part's footprint.  The gradient is therefore
    on the box's edges, which for a rotated part is still the component's own
    x/y translation -- rotation is swept discretely and is not differentiated
    here, the same treatment every other geometric term in this file gives it.

    Linear rather than squared for the reason :func:`association_cost` gives:
    a squared penalty stops pulling once a part is "nearly" inside, and the
    last two millimetres of overhang are exactly the ones that decide whether a
    block reads as one region or two.
    """
    n = len(getattr(st, "region_i", ()))
    if n == 0:
        return (0.0, np.zeros(st.n), np.zeros(st.n)) if grad else 0.0

    x0, y0, x1, y1 = st.courtyard_boxes()
    i = st.region_i
    rx0, ry0, rx1, ry1 = (st.region_box[:, 0], st.region_box[:, 1],
                          st.region_box[:, 2], st.region_box[:, 3])

    left = np.maximum(rx0 - x0[i], 0.0)
    right = np.maximum(x1[i] - rx1, 0.0)
    top = np.maximum(ry0 - y0[i], 0.0)
    bottom = np.maximum(y1[i] - ry1, 0.0)
    total = float(np.sum(left + right + top + bottom))
    if not grad:
        return total

    gx = np.zeros(st.n)
    gy = np.zeros(st.n)
    # moving the component right decreases `left` and increases `right`
    np.add.at(gx, i, np.where(right > 0.0, 1.0, 0.0)
              - np.where(left > 0.0, 1.0, 0.0))
    np.add.at(gy, i, np.where(bottom > 0.0, 1.0, 0.0)
              - np.where(top > 0.0, 1.0, 0.0))
    return total, gx, gy


def region_outliers(st: PlacementState, tol: float = 0.0) -> list:
    """``[(ref, overhang_mm)]`` for parts outside their region, worst first."""
    n = len(getattr(st, "region_i", ()))
    if n == 0:
        return []
    x0, y0, x1, y1 = st.courtyard_boxes()
    i = st.region_i
    rx0, ry0, rx1, ry1 = (st.region_box[:, 0], st.region_box[:, 1],
                          st.region_box[:, 2], st.region_box[:, 3])
    over = np.maximum.reduce([rx0 - x0[i], x1[i] - rx1,
                              ry0 - y0[i], y1[i] - ry1])
    out = [(st.refs[int(i[k])], float(over[k]))
           for k in range(n) if over[k] > tol]
    out.sort(key=lambda t: -t[1])
    return out


def between_cost(st: PlacementState, grad: bool = False):
    """Distance from each constrained part to the segment it must lie on.

    ``sum over constraints of d(centre(ref), segment(a, b))``, linear.

    Distance to the *segment* rather than to a point, so anywhere along the line
    satisfies it. The gradient acts **only on ``ref``**: the endpoints are
    reference points, not participants, and get no reaction.

    That asymmetry is the whole point, and getting it wrong was instructive.
    With a symmetric reaction -- the physically natural choice, and what every
    other pairwise term here does -- "put T1 between the clock generator and the
    ADC" pulled the clock generator towards the sensor and tore it away from the
    connectors its own anchors held it to: U5 to J6 went from 6.3 mm to 46.5 mm.
    The endpoints' positions are set by their own constraints; a sensor
    measuring a thermal gradient has no business moving the things making it.

    ``bias`` clamps the target to a sub-segment when "between" means "between,
    but nearer one end".
    """
    items = getattr(st, "between", ())
    if not items:
        return (0.0, np.zeros(st.n), np.zeros(st.n)) if grad else 0.0

    x0, y0, x1, y1 = st.courtyard_boxes()
    cx = 0.5 * (x0 + x1)
    cy = 0.5 * (y0 + y1)

    total = 0.0
    gx = np.zeros(st.n) if grad else None
    gy = np.zeros(st.n) if grad else None

    for i, ia, ib, bias in items:
        ax, ay = cx[ia], cy[ia]
        bx, by = cx[ib], cy[ib]
        vx, vy = bx - ax, by - ay
        L2 = vx * vx + vy * vy
        if L2 < 1e-12:
            t = 0.0
        else:
            t = ((cx[i] - ax) * vx + (cy[i] - ay) * vy) / L2
        # the admissible band around the declared bias
        lo, hi = min(bias, 0.5), max(bias, 0.5)
        t = float(np.clip(t, lo, hi)) if hi > lo else float(bias)
        px, py = ax + t * vx, ay + t * vy
        dx, dy = px - cx[i], py - cy[i]
        d = math.hypot(dx, dy)
        total += d
        if grad and d > 1e-9:
            # one-sided: only `ref` moves
            gx[i] -= dx / d
            gy[i] -= dy / d
    return (total, gx, gy) if grad else total


def between_distances(st: PlacementState) -> list:
    """``[(ref, a, b, distance_to_segment_mm)]``, for reporting and rules."""
    items = getattr(st, "between", ())
    if not items:
        return []
    x0, y0, x1, y1 = st.courtyard_boxes()
    cx = 0.5 * (x0 + x1)
    cy = 0.5 * (y0 + y1)
    out = []
    for i, ia, ib, bias in items:
        ax, ay, bx, by = cx[ia], cy[ia], cx[ib], cy[ib]
        vx, vy = bx - ax, by - ay
        L2 = vx * vx + vy * vy
        t = 0.0 if L2 < 1e-12 else (
            ((cx[i] - ax) * vx + (cy[i] - ay) * vy) / L2)
        lo, hi = min(bias, 0.5), max(bias, 0.5)
        t = float(np.clip(t, lo, hi)) if hi > lo else float(bias)
        px, py = ax + t * vx, ay + t * vy
        out.append((st.refs[i], st.refs[ia], st.refs[ib],
                    math.hypot(px - cx[i], py - cy[i])))
    return out


def build_between(st: PlacementState, items) -> None:
    """Resolve ``[(ref, a, b, bias)]`` name tuples to indices."""
    st.between = []
    for ref, a, b, bias in items:
        if ref in st.idx and a in st.idx and b in st.idx:
            st.between.append((st.idx[ref], st.idx[a], st.idx[b], float(bias)))


def cluster_spread(st: PlacementState) -> dict:
    """Per-cluster RMS radius, for reporting how tight the blocks came out."""
    cl = getattr(st, "cluster", None)
    if cl is None:
        return {}
    x0, y0, x1, y1 = st.courtyard_boxes()
    cx = 0.5 * (x0 + x1)
    cy = 0.5 * (y0 + y1)
    out = {}
    for cid in np.unique(cl):
        if cid < 0:
            continue
        m = np.nonzero(cl == cid)[0]
        if len(m) < 2:
            continue
        d = np.hypot(cx[m] - cx[m].mean(), cy[m] - cy[m].mean())
        out[int(cid)] = float(np.sqrt((d ** 2).mean()))
    return out


def association_distances(st: PlacementState) -> list:
    """``[(aux_ref, parent_ref, pad_distance_mm)]``, for reporting and rules."""
    n = len(getattr(st, "assoc_aux", ()))
    if n == 0:
        return []
    ca, sa, mirror = st._rot_terms()
    ai, pi = st.assoc_aux, st.assoc_parent
    alx = st.assoc_aux_local[:, 0]
    aly = st.assoc_aux_local[:, 1] * mirror[ai]
    ax = st.x[ai] + alx * ca[ai] - aly * sa[ai]
    ay = st.y[ai] + alx * sa[ai] + aly * ca[ai]
    out = []
    for k in range(n):
        j = pi[k]
        pads = st.assoc_parent_pads[k]
        plx = pads[:, 0]
        ply = pads[:, 1] * mirror[j]
        px = st.x[j] + plx * ca[j] - ply * sa[j]
        py = st.y[j] + plx * sa[j] + ply * ca[j]
        d = float(np.min(np.hypot(ax[k] - px, ay[k] - py)))
        out.append((st.refs[ai[k]], st.refs[j], d))
    return out


def local_cost(st: PlacementState, i: int, board, overlap_w: float = 40.0,
               outside_w: float = 80.0, clearance: float = 0.0) -> float:
    """Cost attributable to one component: its nets' HPWL plus its collisions.

    Used by the discrete rotation/side sweeps.  Moving one component can only
    change the HPWL of nets it touches, its own overlap with others, and its own
    board containment -- so scoring those three exactly is both far cheaper than
    a full evaluation and, for a single-component decision, equivalent to one.

    The smooth global terms (density, net separation) are deliberately left out:
    a quarter turn of one part perturbs them negligibly, and including them
    would mean re-sampling net pairs per trial, which makes successive trials
    incomparable.
    """
    ks = st.comp_nets[i]
    total = 0.0
    if ks:
        ca, sa, mirror = st._rot_terms()
        for k in ks:
            a, b = st.net_start[k], st.net_start[k + 1]
            if b - a < 2:
                continue
            o = st.pad_owner[a:b]
            lx = st.pad_lx[a:b]
            ly = st.pad_ly[a:b] * mirror[o]
            px = st.x[o] + lx * ca[o] - ly * sa[o]
            py = st.y[o] + lx * sa[o] + ly * ca[o]
            # Weighted, like the main objective. Unweighted, the rotation and
            # side sweeps decide orientation on raw net count while positions
            # are optimised on importance -- and the two then disagree. The
            # AD9747's orientation was being chosen by its 32-bit parallel bus
            # while its position was being chosen by its 2 analogue outputs, so
            # it faced the FPGA with its output pads on the far edge from the
            # connectors they drive.
            total += st.net_weight[k] * (
                (px.max() - px.min()) + (py.max() - py.min()))

    x0, y0, x1, y1 = st.courtyard_boxes()
    # overlap of i against every other same-side component
    same = (st.side == st.side[i])
    same[i] = False
    dx = np.minimum(x1, x1[i]) - np.maximum(x0, x0[i]) + clearance
    dy = np.minimum(y1, y1[i]) - np.maximum(y0, y0[i]) + clearance
    inter = np.where(same & (dx > 0) & (dy > 0), dx * dy, 0.0)
    total += overlap_w * float(inter.sum())

    u = board.usable
    ow = max(0.0, u.x0 - x0[i]) + max(0.0, x1[i] - u.x1)
    oh = max(0.0, u.y0 - y0[i]) + max(0.0, y1[i] - u.y1)
    total += outside_w * (ow * (y1[i] - y0[i]) + oh * (x1[i] - x0[i]))
    return total


def wa_wirelength(st: PlacementState, c: float = 1.0, grad: bool = False):
    """Weighted-average wirelength, and optionally its pad gradients.

    ``c`` is the smoothing length in millimetres.  Large ``c`` gives a soft,
    well-conditioned objective that underestimates HPWL; small ``c`` tracks
    HPWL closely but conditions badly.  NS-Place anneals it; here it is a
    parameter the caller schedules.

    The exponentials are shifted by each net's maximum before exponentiating,
    which is required and not optional: pad coordinates run to ~100 mm, so
    ``exp(100/1)`` overflows and the objective silently becomes NaN.
    """
    px, py = st.pad_xy()
    s = st.net_start
    total = 0.0
    gx = np.zeros_like(px) if grad else None
    gy = np.zeros_like(py) if grad else None

    for axis, p, g in (("x", px, gx), ("y", py, gy)):
        for sign in (1.0, -1.0):
            v = sign * p / c
            # per-net max shift for numerical stability
            vmax = np.maximum.reduceat(v, s[:-1])
            vs = v - np.repeat(vmax, st.net_size)
            e = np.exp(vs)
            se = np.add.reduceat(e, s[:-1])
            spe = np.add.reduceat(p * e, s[:-1])
            se = np.where(se == 0.0, 1.0, se)
            wa = spe / se
            keep = st.net_size > 1
            total += sign * float(np.sum((wa * st.net_weight)[keep]))
            if grad:
                # d/dp_i [ sum p e^{sp/c} / sum e^{sp/c} ]
                #   = e_i/se * (1 + s*(p_i - wa)/c)
                wa_rep = np.repeat(wa, st.net_size)
                se_rep = np.repeat(se, st.net_size)
                w_rep = np.repeat(st.net_weight, st.net_size)
                g += sign * w_rep * (e / se_rep) * (
                    1.0 + sign * (p - wa_rep) / c)

    if grad:
        return total, gx, gy
    return total


# --------------------------------------------------------------------------
# Density
# --------------------------------------------------------------------------

@dataclass
class DensityGrid:
    """Bin geometry for the density penalty."""
    nx: int
    ny: int
    x0: float
    y0: float
    bw: float
    bh: float

    @classmethod
    def for_board(cls, board, target_bins: int = 32):
        u = board.usable
        nx = max(4, int(round(math.sqrt(target_bins * u.w / max(u.h, 1e-9)))))
        ny = max(4, int(round(target_bins * target_bins / max(nx, 1))))
        ny = max(4, min(ny, 4 * nx))
        return cls(nx, ny, u.x0, u.y0, u.w / nx, u.h / ny)


def density(st: PlacementState, grid: DensityGrid, grad: bool = False):
    """Smoothed bin-overlap density penalty, NS-Place eq. 3.

    ``Theta_x(b, i)`` is the piecewise-quadratic bell used by APlace: exactly
    the bin overlap for a component narrower than a bin, smoothly tapering to
    zero at twice the bin width.  The penalty is the squared deviation of each
    bin's occupancy from the board average, so it equalises rather than merely
    caps -- which is what stops a placer piling everything into one corner and
    calling the rest of the board empty.
    """
    x0b, y0b, x1b, y1b = st.courtyard_boxes()
    cx = 0.5 * (x0b + x1b)
    cy = 0.5 * (y0b + y1b)
    w = np.maximum(x1b - x0b, 1e-6)
    h = np.maximum(y1b - y0b, 1e-6)

    bins = np.zeros((grid.ny, grid.nx))
    gx = np.zeros(st.n) if grad else None
    gy = np.zeros(st.n) if grad else None

    # component area normalised so its total contribution equals its own area
    areas = w * h
    bx = grid.x0 + (np.arange(grid.nx) + 0.5) * grid.bw
    by = grid.y0 + (np.arange(grid.ny) + 0.5) * grid.bh

    def theta(d, bw):
        """Piecewise-quadratic overlap kernel and its derivative wrt d."""
        out = np.zeros_like(d)
        dd = np.abs(d)
        m1 = dd <= 0.5 * bw
        m2 = (dd > 0.5 * bw) & (dd <= bw)
        out[m1] = 1.0 - 2.0 * dd[m1] ** 2 / bw ** 2
        out[m2] = 2.0 * (dd[m2] - bw) ** 2 / bw ** 2
        dout = np.zeros_like(d)
        dout[m1] = -4.0 * d[m1] / bw ** 2
        dout[m2] = 4.0 * (dd[m2] - bw) * np.sign(d[m2]) / bw ** 2
        return out, dout

    # accumulate per component; n is a few hundred so the loop is cheap and
    # far clearer than a 3-d broadcast
    tx_all, dtx_all, ty_all, dty_all = [], [], [], []
    for i in range(st.n):
        tx, dtx = theta(cx[i] - bx, max(grid.bw, w[i]))
        ty, dty = theta(cy[i] - by, max(grid.bh, h[i]))
        norm = (tx.sum() * ty.sum()) or 1.0
        scale = areas[i] / norm
        bins += scale * np.outer(ty, tx)
        if grad:
            tx_all.append((tx, dtx, scale))
            ty_all.append((ty, dty, 0.0))

    mean = areas.sum() / (grid.nx * grid.ny)
    dev = bins - mean
    # Normalised to a dimensionless relative variance.  The raw sum of squared
    # bin deviations is in mm^4 and ran to 1.2e5 on this board against a
    # wirelength of 2.2e4 mm, so a nominal lambda_D of 1 was silently a weight
    # of about 5 -- the placer would spread parts at the cost of any wirelength
    # at all.  Dividing by (mean^2 * bins) makes 1.0 mean "bin occupancy
    # deviates from the average by 100% RMS", which is a weight a caller can
    # reason about.
    nbins = grid.nx * grid.ny
    norm = max(mean * mean * nbins, 1e-12)
    value = float(np.sum(dev ** 2) / norm)

    if grad:
        for i in range(st.n):
            tx, dtx, scale = tx_all[i]
            ty, dty, _ = ty_all[i]
            gx[i] = 2.0 * scale * float(np.sum(dev * np.outer(ty, dtx))) / norm
            gy[i] = 2.0 * scale * float(np.sum(dev * np.outer(dty, tx))) / norm
        return value, gx, gy
    return value


# --------------------------------------------------------------------------
# Net separation -- the margin-maximisation term
# --------------------------------------------------------------------------

def _net_boxes(st: PlacementState):
    px, py = st.pad_xy()
    s = st.net_start
    if len(px) == 0:
        z = np.zeros(len(st.nets))
        return z, z, z, z, px, py
    return (np.minimum.reduceat(px, s[:-1]), np.minimum.reduceat(py, s[:-1]),
            np.maximum.reduceat(px, s[:-1]), np.maximum.reduceat(py, s[:-1]),
            px, py)


def candidate_net_pairs(st: PlacementState, margin: float = 0.0,
                        max_pairs: int = 6000, seed: int = 0) -> list:
    """Net pairs whose pin bounding boxes overlap.

    Cheng's ``Ns`` sums over all net pairs.  At 316 signal nets that is 50k
    SVM solves per gradient step, and all but a few thousand are between nets
    already far apart, where the term is exactly zero and contributes no
    gradient.  Two reductions, in order:

    1. **Bounding-box filter.**  Disjoint pin bounding boxes cannot have
       intersecting convex hulls, so those pairs are exactly zero.  This
       changes the runtime, not the objective.
    2. **Uniform subsample** when more than ``max_pairs`` survive.  Cheng
       normalises ``Ns`` by the pair count, so the mean over a uniform sample
       is an unbiased estimate of the mean over all of them -- this is
       stochastic gradient descent over the net-pair index, not an
       approximation of the term itself.  It matters because on an unconverged
       placement almost everything overlaps: a random start on this board
       produced over 20k overlapping pairs, and one evaluation took 5.6 s.

    The sample is drawn from a seeded generator, so a given placement always
    yields the same estimate and two runs stay comparable.
    """
    x0, y0, x1, y1, _, _ = _net_boxes(st)
    keep = np.nonzero(st.net_size > 1)[0]
    # sweep along x over inflated boxes
    order = keep[np.argsort(x0[keep])]
    pairs = []
    active = []
    for k in order:
        lo = x0[k] - margin
        active = [j for j in active if x1[j] + margin >= lo]
        for j in active:
            if (y1[j] + margin >= y0[k] - margin
                    and y0[j] - margin <= y1[k] + margin):
                pairs.append((int(j), int(k)))
        active.append(k)

    if max_pairs and len(pairs) > max_pairs:
        rng = np.random.default_rng(seed)
        pick = rng.choice(len(pairs), size=max_pairs, replace=False)
        pairs = [pairs[i] for i in sorted(pick)]
    return pairs


def _solve_separator(a, b, iters: int = 6):
    """Minimise ``f`` over ``(u, gamma)`` for two pin sets.

    ``a`` and ``b`` are ``(k, 2)`` pin-coordinate arrays.  Warm-started from
    the centroid difference -- which is the exact optimum whenever the two
    sets are already well separated, so most pairs converge immediately -- then
    refined by projected subgradient steps.  ``u`` is kept unit-norm, which
    fixes the scale so that ``gamma +/- 1`` is a margin in millimetres.
    """
    ca = a.mean(axis=0)
    cb = b.mean(axis=0)
    u = ca - cb
    nu = math.hypot(u[0], u[1])
    if nu < 1e-9:
        u = np.array([1.0, 0.0])
    else:
        u = u / nu

    for _ in range(iters):
        pa = a @ u
        pb = b @ u
        # optimal gamma given u: centre the margin band between the sets
        gamma = 0.5 * (pa.min() + pb.max())
        sa = (gamma + 1.0) - pa          # want <= 0
        sb = pb - (gamma - 1.0)          # want <= 0
        ha = np.maximum(sa, 0.0)
        hb = np.maximum(sb, 0.0)
        if ha.max(initial=0.0) <= 0.0 and hb.max(initial=0.0) <= 0.0:
            break
        # subgradient wrt u
        gu = -2.0 * (ha[:, None] * a).sum(axis=0) + \
              2.0 * (hb[:, None] * b).sum(axis=0)
        gn = math.hypot(gu[0], gu[1])
        if gn < 1e-12:
            break
        u = u - 0.05 * gu / gn
        nu = math.hypot(u[0], u[1])
        u = u / (nu if nu > 1e-12 else 1.0)

    pa = a @ u
    pb = b @ u
    gamma = 0.5 * (pa.min() + pb.max())
    ha = np.maximum((gamma + 1.0) - pa, 0.0)
    hb = np.maximum(pb - (gamma - 1.0), 0.0)
    f = float(np.sum(ha ** 2) + np.sum(hb ** 2))
    return f, u, gamma, ha, hb


def net_separation(st: PlacementState, pairs=None, grad: bool = False,
                   margin: float = 0.0):
    """Cheng's net-separation regulariser, and optionally its pad gradients.

    Returns ``value`` or ``(value, gx, gy)`` over the flat pad table.  The
    gradient of ``f`` with respect to a pin ``a_i`` of the positive-side net is
    ``-2 (s_i)_+ u`` and of a pin of the negative-side net ``+2 (t_j)_+ u``, so
    descending it slides the two hulls apart along the separator normal.

    **This is a partial derivative at fixed (u, gamma), and that is correct.**
    A plain finite-difference check disagrees with it by roughly 2x, because
    perturbing a pin also moves the separator that pin helps define -- gamma is
    the midpoint of the two hulls' extreme projections, so it follows the pin
    at about half the rate.  Cheng handles exactly this by alternating
    minimisation (their sec. III.D closes on the point: "due to the reliance of
    the above gradient on gamma, and the reliance of gamma on pin coordinates
    A_e, we adopt an alternating minimization method"), which is what
    :func:`bdgen.layout.analytic.place` does -- solve for the separator, then
    step the coordinates with it held fixed.  Verified against a
    separator-frozen finite difference to 6 significant figures; do not
    "correct" it towards the total derivative.
    """
    px, py = st.pad_xy()
    s = st.net_start
    if pairs is None:
        pairs = candidate_net_pairs(st, margin=margin)
    if not pairs:
        if grad:
            return 0.0, np.zeros_like(px), np.zeros_like(py)
        return 0.0

    total = 0.0
    gx = np.zeros_like(px) if grad else None
    gy = np.zeros_like(py) if grad else None

    # One (k, 2) view per net that appears in any pair, built once.  Rebuilding
    # these inside the loop was the dominant cost: at 6000 pairs it is 12000
    # column_stack calls per evaluation.
    pts: dict = {}
    for j, k in pairs:
        for t in (j, k):
            if t not in pts:
                a, b = s[t], s[t + 1]
                pts[t] = np.column_stack((px[a:b], py[a:b]))

    for j, k in pairs:
        f, u, _gamma, ha, hb = _solve_separator(pts[j], pts[k])
        if f <= 0.0:
            continue
        total += f
        if grad:
            aj, bj = s[j], s[j + 1]
            ak, bk = s[k], s[k + 1]
            gx[aj:bj] += -2.0 * ha * u[0]
            gy[aj:bj] += -2.0 * ha * u[1]
            gx[ak:bk] += 2.0 * hb * u[0]
            gy[ak:bk] += 2.0 * hb * u[1]

    scale = 1.0 / max(len(pairs), 1)
    total *= scale
    if grad:
        return total, gx * scale, gy * scale
    return total


# --------------------------------------------------------------------------
# Constraint terms
# --------------------------------------------------------------------------

def overlap_area(st: PlacementState, clearance: float = 0.0,
                 per_pair: bool = False):
    """Total courtyard overlap area in mm^2, optionally the offending pairs.

    Parts on opposite sides of the board do not collide, which is exactly the
    freedom that makes side assignment worth optimising -- and exactly the
    assumption that produced Ngo's most consequential artefact: because his
    routability model treated cross-side connections as automatically
    routable, the optimiser learned to hide nets by splitting them across
    sides.  Overlap is honest about sides; the routability proxy below is not
    allowed to be.
    """
    x0, y0, x1, y1 = st.courtyard_boxes()
    n = st.n
    total = 0.0
    pairs = []
    order = np.argsort(x0)
    active = []
    for oi in order:
        lo = x0[oi]
        active = [j for j in active if x1[j] + clearance >= lo]
        for j in active:
            if st.side[j] != st.side[oi]:
                continue
            dx = min(x1[j], x1[oi]) - max(x0[j], x0[oi]) + clearance
            dy = min(y1[j], y1[oi]) - max(y0[j], y0[oi]) + clearance
            if dx > 0.0 and dy > 0.0:
                total += dx * dy
                if per_pair:
                    pairs.append((st.refs[min(j, oi)], st.refs[max(j, oi)],
                                  float(dx * dy)))
        active.append(oi)
    if per_pair:
        return total, pairs
    return total


def overlap_gradient(st: PlacementState, clearance: float = 0.0):
    """Exact gradient of total courtyard overlap area w.r.t. component centres.

    For an overlapping pair the intersection area is ``dx * dy``, so

        d(dx*dy)/dx_i = -dy * sign(cx_i - cx_j)

    and symmetrically in y.  Pushing along both axes at once is deliberate:
    using only the axis of minimum penetration -- the separating-axis
    convention -- makes the term non-smooth exactly where components are
    nearly square, and the placer chatters.
    """
    x0, y0, x1, y1 = st.courtyard_boxes()
    cx = 0.5 * (x0 + x1)
    cy = 0.5 * (y0 + y1)
    gx = np.zeros(st.n)
    gy = np.zeros(st.n)

    order = np.argsort(x0)
    active = []
    for oi in order:
        oi = int(oi)
        lo = x0[oi] - clearance
        active = [j for j in active if x1[j] + clearance >= lo]
        for j in active:
            if st.side[j] != st.side[oi]:
                continue
            dx = min(x1[j], x1[oi]) - max(x0[j], x0[oi]) + clearance
            dy = min(y1[j], y1[oi]) - max(y0[j], y0[oi]) + clearance
            if dx <= 0.0 or dy <= 0.0:
                continue
            sx = 1.0 if cx[oi] >= cx[j] else -1.0
            sy = 1.0 if cy[oi] >= cy[j] else -1.0
            gx[oi] -= dy * sx
            gx[j] += dy * sx
            gy[oi] -= dx * sy
            gy[j] += dx * sy
        active.append(oi)
    return gx, gy


def overlap_ratio(st: PlacementState, clearance: float = 0.0) -> float:
    """Overlap area as a fraction of total courtyard area.

    The scale-free legality measure a weight schedule can be driven by:
    0 is legal, and 1 would mean every courtyard fully buried in another.
    """
    total = float(np.sum((st.cw * st.ch)))
    return overlap_area(st, clearance) / max(total, 1e-9)


def outside_area(st: PlacementState, board,
                 include_locked: bool = False) -> float:
    """Courtyard area falling outside the usable board region, in mm^2.

    Locked placements are excluded by default. They are placement *inputs* --
    an anchored connector is where the mechanical design says it is -- so
    counting them here measures the declaration, not the placer, and the placer
    cannot act on the result either way.

    It also stops a correct board scoring badly: an end-launch connector's
    courtyard legitimately extends past the outline, and with six of them this
    board reported 220 mm^2 "outside" while every free component was properly
    inside. ``layout.outside_board`` still checks the locked parts, against the
    outline plus a connector-body allowance, so a genuinely misplaced anchor is
    caught by the rule rather than hidden here.
    """
    x0, y0, x1, y1 = st.courtyard_boxes()
    u = board.usable
    inside_w = np.clip(np.minimum(x1, u.x1) - np.maximum(x0, u.x0), 0.0, None)
    inside_h = np.clip(np.minimum(y1, u.y1) - np.maximum(y0, u.y0), 0.0, None)
    out = (x1 - x0) * (y1 - y0) - inside_w * inside_h
    if not include_locked:
        out = np.where(st.locked, 0.0, out)
    return float(np.sum(out))


# --------------------------------------------------------------------------
# Mechanical keepouts
# --------------------------------------------------------------------------
#
# A keepout is the same statement as the board outline -- a region a courtyard
# may not occupy -- made about an interior rectangle instead of the exterior
# one, so it is scored, differentiated and legalised the same way and weighted
# with ``Weights.outside``.  What it is *not* is a preference: a mounting hole
# is a hole, and a component on it does not exist.
#
# These functions take keepouts as an argument rather than reading the state,
# so they are usable on a layout the features were never applied to -- which
# is how the "before" number in a before/after comparison gets measured.  The
# objects are duck-typed on three members, and :mod:`bdgen.layout.mechanical`
# defines them:
#
#   ``k.box``               a :class:`~bdgen.layout.geometry.Box`, board-
#                           relative mm.  The *only* geometry read here: a
#                           circular keepout arrives already widened to its
#                           circumscribed square, so the cost term, the
#                           legaliser and ``layout.keepout`` cannot disagree
#                           about what shape it is.
#   ``k.invert``            False: the named parts must stay out.  True: they
#                           must stay in -- the containment half of a shield
#                           can.
#   ``k.applies_to(ref, side)``  membership, including the layer set.

def _keepout_masks(st: PlacementState, keepouts) -> list:
    """``[(keepout, mask)]`` for keepouts that constrain at least one part.

    Cached on the state and keyed on the side assignment, because side is the
    only thing a rotation sweep can change that membership depends on, and
    :func:`keepout_exit` is called once per legalisation round -- up to 400
    times, over a few thousand Python-level membership tests each.
    """
    # Keyed on the names rather than on ``id(keepouts)``: a caller that
    # rebuilds the tuple -- ``Mechanical.placement_keepouts()`` does, every
    # call -- can land on a recycled id and read another set's masks.
    key = (tuple(k.name for k in keepouts), tuple(k.invert for k in keepouts),
           st.side.tobytes())
    cached = getattr(st, "_keepout_cache", None)
    if cached is not None and cached[0] == key:
        return cached[1]
    from bdgen.layout.model import TOP
    out = []
    for k in keepouts:
        m = np.fromiter(
            (k.applies_to(r, BOTTOM if s else TOP)
             for r, s in zip(st.refs, st.side)), dtype=bool, count=st.n)
        if m.any():
            out.append((k, m))
    st._keepout_cache = (key, out)
    return out


def keepout_area(st: PlacementState, keepouts, include_locked: bool = False,
                 per_part: bool = False):
    """Courtyard area intruding declared keepouts, in mm^2.

    For an ordinary keepout that is the courtyard's intersection with the
    keepout box.  For an inverted one -- a shield can's containment half --
    it is the courtyard area falling *outside* the box, which is the same
    quantity :func:`outside_area` measures against the board.

    Locked placements are excluded by default, following ``outside_area``:
    they are placement *inputs*, so counting them measures the declaration
    rather than the placer, and the placer cannot act on the result either
    way.  ``layout.keepout`` checks every placement including the locked
    ones, so an anchored connector sitting on a mounting hole is caught by
    the rule rather than hidden here -- and that case is a mechanical clash
    in the declaration, not a placement error, which is exactly why the two
    want reporting separately.
    """
    x0, y0, x1, y1 = st.courtyard_boxes()
    own = (x1 - x0) * (y1 - y0)
    total = 0.0
    hits = []
    for k, mask in _keepout_masks(st, keepouts):
        b = k.box
        iw = np.clip(np.minimum(x1, b.x1) - np.maximum(x0, b.x0), 0.0, None)
        ih = np.clip(np.minimum(y1, b.y1) - np.maximum(y0, b.y0), 0.0, None)
        a = own - iw * ih if k.invert else iw * ih
        a = np.where(mask, a, 0.0)
        if not include_locked:
            a = np.where(st.locked, 0.0, a)
        total += float(np.sum(a))
        if per_part:
            for i in np.nonzero(a > 1e-9)[0]:
                hits.append((st.refs[int(i)], k.name, float(a[int(i)])))
    if per_part:
        return total, hits
    return total


def keepout_gradient(st: PlacementState, keepouts):
    """Gradient of :func:`keepout_area` w.r.t. component centres.

    **Along the shortest exit, and here that is the right choice** -- which
    is the opposite of what :func:`overlap_gradient` does, so the difference
    is worth stating.  Two overlapping courtyards repel each other, and
    resolving such a pair on the axis of least penetration alone makes the
    term non-smooth exactly where components are nearly square: each part
    keeps re-deciding which way to go as the other moves, and the placer
    chatters.  A keepout does not move.  Its exit axis for a given part
    changes only when that part crosses the keepout's diagonal, and on the
    far side of the diagonal the shorter exit is genuinely the shorter exit,
    so pushing on both axes at once merely takes a longer route out.

    The magnitude is the other dimension of the intersection.  Checked
    against a finite difference of :func:`keepout_area` on 29 cases: it is
    the **exact** derivative for one keepout when exactly one courtyard edge
    lies inside the keepout's span on the moving axis.

    **Everywhere else the metric is flat and this deliberately is not.**  The
    intersection extent along an axis is
    ``min(hi) - max(lo)``, whose derivative under translation is
    ``[hi inside] - [lo inside]`` -- zero both when the courtyard spans the
    keepout on that axis and when it lies wholly within the keepout's span on
    that axis.  A 0402 dropped in the middle of an 8 mm standoff clearance is
    in the second case on both axes: the area does not change however it
    moves, so a gradient faithful to the metric would leave it sitting on the
    mounting hole for ever.  That is the same stationary point HPWL has for
    every non-extreme pin, and the reason :func:`wa_wirelength` exists; here
    it is the common case rather than a corner case, so the term keeps
    pushing at the strength of the intersection's other extent.  With several
    keepouts the per-keepout axis choices are summed, which is a descent
    direction but not the exact total derivative.

    So this is a *direction that gets parts out*, not a faithful gradient of
    the reported metric, and the divergence is stated here rather than found
    later in a placement that would not converge.

    For an inverted keepout the containment form is used instead: gradient
    linear in the overhang, matching :func:`bdgen.layout.analytic.
    _boundary_gradient`, which is the shape this codebase already uses for
    "get back inside a box".  Locked parts get zero: they cannot move, and a
    gradient they cannot act on only adds noise to the trust-region scale.
    """
    x0, y0, x1, y1 = st.courtyard_boxes()
    cx = 0.5 * (x0 + x1)
    cy = 0.5 * (y0 + y1)
    gx = np.zeros(st.n)
    gy = np.zeros(st.n)

    for k, mask in _keepout_masks(st, keepouts):
        b = k.box
        if k.invert:
            gx += mask * (np.where(x0 < b.x0, x0 - b.x0, 0.0)
                          + np.where(x1 > b.x1, x1 - b.x1, 0.0))
            gy += mask * (np.where(y0 < b.y0, y0 - b.y0, 0.0)
                          + np.where(y1 > b.y1, y1 - b.y1, 0.0))
            continue
        iw = np.minimum(x1, b.x1) - np.maximum(x0, b.x0)
        ih = np.minimum(y1, b.y1) - np.maximum(y0, b.y0)
        hit = mask & (iw > 0.0) & (ih > 0.0)
        if not hit.any():
            continue
        # how far the courtyard would have to travel to clear the box
        exit_x = np.minimum(b.x1 - x0, x1 - b.x0)
        exit_y = np.minimum(b.y1 - y0, y1 - b.y0)
        use_x = hit & (exit_x <= exit_y)
        use_y = hit & ~use_x
        sx = np.where(cx >= b.cx, 1.0, -1.0)
        sy = np.where(cy >= b.cy, 1.0, -1.0)
        gx -= np.where(use_x, ih * sx, 0.0)
        gy -= np.where(use_y, iw * sy, 0.0)

    free = ~st.locked
    return gx * free, gy * free


def keepout_exit(st: PlacementState, keepouts):
    """Displacement per component that clears the keepout *set*, in mm.

    A *displacement*, not a gradient: the legaliser needs to know how far to
    move a part, not how steeply the cost falls.  Along the shortest exit,
    for the same reason the legaliser separates pairs along one assigned axis
    -- least disruption to what global placement decided.

    **Shortest exit from the whole set, not from one box, and that is what
    costs the extra loop here.**  The ALPHA15's six shield cans sit on a grid
    with 1.2 to 1.4 mm between neighbours, and every courtyard on the board
    is wider than that.  Clearing one can therefore drops the part into the
    next, whose own shortest exit is straight back where it came from: the
    first version of this function left five parts oscillating between two
    positions for ever, at 0.57 mm2 of intrusion each, and reported a
    plateau instead of convergence.  So each candidate direction is extended
    until it clears *every* applicable keepout, and the cheapest of the four
    wins.  Rectilinear and monotone, so it terminates.

    Locked parts get zero: they cannot move, and a displacement they will not
    take is worse than none, because the caller cannot tell the difference.
    """
    x0, y0, x1, y1 = st.courtyard_boxes()
    dx = np.zeros(st.n)
    dy = np.zeros(st.n)

    blockers = []
    for k, mask in _keepout_masks(st, keepouts):
        if k.invert:
            b = k.box
            # containment is one-step and independent: slide the courtyard
            # back inside on each axis it has left
            px = (np.where(x0 < b.x0, b.x0 - x0, 0.0)
                  + np.where(x1 > b.x1, b.x1 - x1, 0.0))
            py = (np.where(y0 < b.y0, b.y0 - y0, 0.0)
                  + np.where(y1 > b.y1, b.y1 - y1, 0.0))
            dx = np.where(mask, px, dx)
            dy = np.where(mask, py, dy)
        else:
            blockers.append((k.box, mask))

    if not blockers:
        free = ~st.locked
        return dx * free, dy * free

    hit = np.zeros(st.n, dtype=bool)
    for b, mask in blockers:
        hit |= mask & (np.minimum(x1, b.x1) - np.maximum(x0, b.x0) > 0.0) \
            & (np.minimum(y1, b.y1) - np.maximum(y0, b.y0) > 0.0)

    for i in np.nonzero(hit & ~st.locked)[0]:
        i = int(i)
        mine = [b for b, mask in blockers if mask[i]]
        a = (x0[i], y0[i], x1[i], y1[i])
        best = None
        for axis, sign in ((0, 1.0), (0, -1.0), (1, 1.0), (1, -1.0)):
            need = _exit_along(a, mine, axis, sign)
            if need is None:
                continue
            if best is None or need < best[0]:
                best = (need, axis, sign)
        if best is None:
            continue
        need, axis, sign = best
        if axis == 0:
            dx[i] = sign * need
        else:
            dy[i] = sign * need

    free = ~st.locked
    return dx * free, dy * free


def _exit_along(box, boxes, axis: int, sign: float, rounds: int = 12):
    """How far ``box`` must slide along ``axis``/``sign`` to clear ``boxes``.

    Iterated to a fixpoint rather than taken from the first obstacle, because
    clearing one keepout can put the courtyard inside the next -- see
    :func:`keepout_exit`.  ``None`` when it cannot be cleared within the
    round budget, which the caller reads as "not this direction".
    """
    lo, hi = (box[0], box[2]) if axis == 0 else (box[1], box[3])
    perp = (box[1], box[3]) if axis == 0 else (box[0], box[2])
    need = 0.0
    for _ in range(rounds):
        grew = False
        for b in boxes:
            pb = (b.y0, b.y1) if axis == 0 else (b.x0, b.x1)
            if min(perp[1], pb[1]) - max(perp[0], pb[0]) <= 0.0:
                continue                       # not in the way at all
            ab = (b.x0, b.x1) if axis == 0 else (b.y0, b.y1)
            a0, a1 = lo + sign * need, hi + sign * need
            if min(a1, ab[1]) - max(a0, ab[0]) <= 0.0:
                continue                       # already clear of this one
            want = (ab[1] - lo) if sign > 0 else (hi - ab[0])
            if want > need:
                need = want
                grew = True
        if not grew:
            return need
    return None


def keepout_boxes_for(st: PlacementState, i: int, keepouts) -> tuple:
    """``(blocked, required)`` boxes for one component, for a trial position.

    Split so a caller testing candidate positions -- the legaliser's
    free-space search -- can ask the two questions separately: a box the
    courtyard must not touch, and a box it must fit inside.
    """
    from bdgen.layout.model import TOP
    side = BOTTOM if st.side[i] else TOP
    ref = st.refs[i]
    blocked, required = [], []
    for k in keepouts:
        if not k.applies_to(ref, side):
            continue
        (required if k.invert else blocked).append(k.box)
    return blocked, required


def net_crossings(st: PlacementState, limit: int = 400) -> int:
    """Crossings between nets' minimum spanning trees, as a routability proxy.

    A count of how many times one net's star topology crosses another's.  Not
    a router -- Ngo is explicit that a proxy has to be light and that accuracy
    against the true router is the thing that matters, and his A*/Delaunay
    proxy still dominated his runtime at 4x the cost of HPWL alone.  This is
    the cheap end of that trade: it is monotone in the quantity
    ``net_separation`` bounds, so it is useful for *reporting* a placement and
    for ranking candidates, and the real router is the arbiter.
    """
    px, py = st.pad_xy()
    s = st.net_start
    segs = []
    order = np.argsort(-st.net_size)
    for k in order[:limit]:
        if st.net_size[k] < 2:
            continue
        a, b = s[k], s[k + 1]
        cx = px[a:b].mean()
        cy = py[a:b].mean()
        for t in range(a, b):
            segs.append((k, cx, cy, px[t], py[t]))
    count = 0
    for i in range(len(segs)):
        ki, ax, ay, bx, by = segs[i]
        for j in range(i + 1, len(segs)):
            kj, cx2, cy2, dx2, dy2 = segs[j]
            if ki == kj:
                continue
            if _crosses(ax, ay, bx, by, cx2, cy2, dx2, dy2):
                count += 1
    return count


def _orient(ax, ay, bx, by, cx, cy) -> float:
    return (by - ay) * (cx - bx) - (bx - ax) * (cy - by)


def _crosses(ax, ay, bx, by, cx, cy, dx, dy) -> bool:
    d1 = _orient(ax, ay, bx, by, cx, cy)
    d2 = _orient(ax, ay, bx, by, dx, dy)
    d3 = _orient(cx, cy, dx, dy, ax, ay)
    d4 = _orient(cx, cy, dx, dy, bx, by)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0))


# --------------------------------------------------------------------------
# Aggregate
# --------------------------------------------------------------------------

@dataclass
class Weights:
    """Relative weight of each cost term.

    ``ns`` and ``density`` at 1.0 reproduce Cheng's reported setting
    (lambda_NS = 1, lambda_D = 1, learning rate 1e-3).
    """
    wa: float = 1.0
    ns: float = 1.0
    density: float = 1.0
    overlap: float = 40.0
    outside: float = 80.0
    #: Pull from each aux component to its parent's supply pad.  Set well above
    #: the wirelength weight on purpose: a decoupling capacitor 12 mm from the
    #: pin it serves is useless, and "useless but the total wirelength is 3%
    #: lower" is not a trade the placer should be allowed to make.  Without this
    #: term the association was enforced only during *clustering*, and the
    #: global placer -- which never reads cluster membership -- undid it: median
    #: aux-to-parent distance came out at 11.6 mm with only 14% of pairs inside
    #: 2 mm.
    assoc: float = 6.0
    #: Pull towards each component's own functional block.  See
    #: :func:`cohesion_cost` -- the clustering stage's output was previously
    #: discarded entirely by the placer.
    cohesion: float = 3.0
    #: Equalise separations within each declared matched set. High, because a
    #: matched-pair requirement is a specification and not a preference: a
    #: dual-channel converter whose two paths differ has a gain and phase error
    #: that no amount of shorter total wirelength compensates for.
    matched: float = 12.0
    #: Keep each part inside its functional block's floorplan region. See
    #: :func:`region_cost` and :mod:`bdgen.layout.floorplan`.  Zero cost when no
    #: floorplan is attached, which is every design that declares no blocks.
    #:
    #: 10 rather than something larger, and the reason is the shape of the term
    #: rather than the importance of the requirement.  A region penalty is
    #: one-sided, so once a part is inside its rectangle the term is silent and
    #: costs nothing further -- there is no ongoing pull to out-fight.  What the
    #: weight has to beat is the wirelength gradient of the *few* nets that
    #: would drag a part out of its block, which on this board is one or two
    #: pads' worth; what it must not beat is ``outside`` (80) or the keepout
    #: term that shares it, because a part pushed out of a mounting hole and
    #: into its region is a part in a hole.  10 sits above ``assoc`` (6), since
    #: a decap that has to choose between its owner and its block is choosing
    #: between two statements of the same fact, and well below the mechanical
    #: terms.
    #:
    #: Swept 4 / 10 / 24 on seed 0 of the ALPHA15, full pipeline:
    #:
    #:     region   mean block radius   power   HPWL     decap median   decap
    #:                                                                  errors
    #:     4               17.4 mm      28.4    12123      3.09 mm       101
    #:     10              17.3 mm      27.1    12069      3.30 mm       128
    #:     24              16.8 mm      25.8    11899      3.21 mm       123
    #:
    #: A 0.6 mm spread in block radius across a sixfold change in weight, on
    #: **one seed**, against a seed-to-seed spread of the same quantity that is
    #: larger. So it is not a result -- and the decoupling column, which is not
    #: even monotonic, is what a chaotic downstream stage looks like rather than
    #: a trend to tune on. What the sweep does say is that the term is
    #: insensitive over this range, which is what a one-sided penalty should be:
    #: once a part is inside its rectangle the weight buys nothing more. 10 is
    #: kept as the middle of the swept range. See D-048.
    region: float = 10.0
    #: Pull a part onto the segment joining two others. See
    #: :func:`between_cost` -- two distance bounds cannot express "between".
    #:
    #: 30 rather than 8 on measurement: at 8 the sensor settled 4.83 mm off its
    #: line, at 30 it reaches 0.31 mm, and HPWL is *lower* at 30 (10 648 against
    #: 10 783). A one-sided unit-magnitude pull on a single small component
    #: costs almost nothing to satisfy, so there was no reason to be timid.
    between: float = 30.0


def evaluate(st: PlacementState, board=None, grid: DensityGrid = None,
             weights: Weights = None, c: float = 1.0,
             include_crossings: bool = False) -> dict:
    """Every cost term for one placement, as a plain dict."""
    board = board or st.ctx.board
    grid = grid or DensityGrid.for_board(board)
    w = weights or Weights()
    ov = overlap_area(st)
    out = outside_area(st, board)
    m = {
        "hpwl_mm": hpwl(st),
        "wa_mm": float(wa_wirelength(st, c=c)),
        "density": float(density(st, grid)),
        "net_separation": float(net_separation(st)),
        "overlap_mm2": float(ov),
        "outside_mm2": float(out),
        "outside_incl_locked_mm2": float(
            outside_area(st, board, include_locked=True)),
        "assoc_mm": float(association_cost(st)),
        "weighted_hpwl_mm": float(weighted_hpwl(st)),
        "cohesion_mm": float(cohesion_cost(st)),
        "matched_spread": float(matched_cost(st)),
        "between_mm": float(between_cost(st)),
    }
    if len(getattr(st, "region_i", ())):
        m["region_overhang_mm"] = float(region_cost(st))
        outliers = region_outliers(st, tol=0.05)
        m["region_outliers"] = len(outliers)
        m["region_worst_overhang_mm"] = round(outliers[0][1], 3) \
            if outliers else 0.0
    msets = matched_distances(st)
    if msets:
        m["matched_worst_spread_mm"] = round(
            max(max(g) - min(g) for g in msets if len(g) >= 2), 3)
    dists = association_distances(st)
    if dists:
        ds = sorted(d for _a, _p, d in dists)
        m["assoc_pairs"] = len(ds)
        m["assoc_median_mm"] = ds[len(ds) // 2]
        m["assoc_within_2mm"] = sum(1 for d in ds if d <= 2.0) / len(ds)
        m["assoc_max_mm"] = ds[-1]
    if include_crossings:
        m["net_crossings"] = net_crossings(st)
    m["cost"] = (w.wa * m["wa_mm"] + w.ns * m["net_separation"]
                 + w.density * m["density"] + w.overlap * m["overlap_mm2"]
                 + w.outside * m["outside_mm2"] + w.assoc * m["assoc_mm"]
                 + w.cohesion * m["cohesion_mm"]
                 + w.matched * m["matched_spread"]
                 + w.between * m["between_mm"]
                 + w.region * m.get("region_overhang_mm", 0.0))
    return m
