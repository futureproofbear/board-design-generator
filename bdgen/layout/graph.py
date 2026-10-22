"""The weighted component graph -- the object clustering and seeding read.

Following Petrusenko (MIT MEng 2025, ch. 4), a netlist becomes a weighted
undirected graph over *components*: every net contributes a clique over the
components it touches.  Two refinements make the difference between a graph
that clusters usefully and one that does not.

**1. Inverse net-size edge weights.**  An unweighted clique model lets GND --
200 nodes on this board -- assert that every part is adjacent to every other
part, which is both meaningless and numerically dominant.  A net over ``n``
components contributes ``2 / (n(n-1))`` to each of its ``n(n-1)/2`` pairs, so
every net contributes total weight exactly 1 regardless of size, and the total
edge weight of the graph equals the net count.  A two-pin net therefore pulls
its endpoints together with weight 1; a 200-node ground net pulls any given
pair with weight 1e-4.  That is the correct relative importance: the two-pin
net is a trace that must be short, the ground net is a plane.

**2. Constraints expressed as edge weights.**  Petrusenko's observation is that
the constraints that actually matter reduce to three graph operations --
partition, repel, attract -- each of which is a weight edit, so the clusterer
needs no constraint machinery of its own:

  * *repel* (weight -> 0) between two big or fixed components, because a
    cluster containing two connectors cannot be placed as a unit;
  * *attract* (weight -> N) between an IC and the decoupling capacitors
    assigned to it, because a decap that lands in another cluster lands far
    from the pin it is supposed to serve;
  * *partition* (weight -> 0 across the cut) for domain separation, which is
    how the MIT 6.155 layout guidance -- analogue away from switching power --
    enters the flow before any coordinate exists.

The decap-to-IC assignment is *derived here and recorded*, not read from the
netlist, because the netlist does not contain it: a rail net carrying 180
capacitors and 20 integrated circuits does not say which cap serves which pin.
That under-determination is precisely why the pairing is a placement objective
(Petrusenko's component association score) rather than a fact, and why it is
written down explicitly instead of being left implicit in a cost function.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from bdgen.rules.decoupling import CAPS_PER_PIN, _role as _supply_role


#: A component this big, or of this class, cannot share a cluster with another
#: like it -- Petrusenko's "at most one big or fixed component per cluster".
BIG_AREA_MM2 = 40.0

#: Weight standing in for "these must end up together".  Large relative to the
#: unit weight a whole net contributes, so modularity strongly prefers to keep
#: the pair inside one community, but finite so it can still lose to a
#: partition constraint.
ATTRACT_WEIGHT = 20.0

#: What a repelled edge is scaled to when it cannot be removed outright.
#: Petrusenko repels two big components by zeroing the edge between them, and
#: notes it "doesn't guarantee that the components will be in separate
#: clusters, but would influence it".  That works on a dense graph.  Here,
#: with rail and plane nets dropped from the clique model, a board-edge
#: connector's *only* edge is the one to the IC it feeds -- an RJ45 to its
#: Ethernet PHY, an SMA to its DAC -- and zeroing it isolates the node
#: entirely, which is a far worse error than the one being prevented.  So a
#: repel that would disconnect either endpoint attenuates instead, and the
#: one-big-part-per-cluster requirement is enforced afterwards on the
#: clustering itself, where it can be satisfied without destroying the graph.
REPEL_ATTENUATION = 0.25


@dataclass
class CompGraph:
    """Weighted undirected graph over component reference designators."""
    refs: list
    adj: dict = field(default_factory=dict)        # ref -> {ref: weight}
    big: set = field(default_factory=set)
    fixed: set = field(default_factory=set)
    domain: dict = field(default_factory=dict)     # ref -> domain name
    associations: list = field(default_factory=list)   # (cap_ref, ic_ref)
    edits: dict = field(default_factory=dict)      # bookkeeping for the report

    # -- basics -----------------------------------------------------------
    def weight(self, a: str, b: str) -> float:
        return self.adj.get(a, {}).get(b, 0.0)

    def set_weight(self, a: str, b: str, w: float) -> None:
        if a == b:
            return
        self.adj.setdefault(a, {})[b] = w
        self.adj.setdefault(b, {})[a] = w

    def add_weight(self, a: str, b: str, w: float) -> None:
        if a == b:
            return
        self.set_weight(a, b, self.weight(a, b) + w)

    def degree(self, ref: str) -> float:
        return sum(self.adj.get(ref, {}).values())

    @property
    def total_weight(self) -> float:
        """``m`` in the modularity formula: sum of edge weights, each once."""
        return 0.5 * sum(self.degree(r) for r in self.refs)

    def neighbours(self, ref: str) -> dict:
        return self.adj.get(ref, {})

    def edge_count(self) -> int:
        return sum(1 for a in self.refs for b in self.adj.get(a, {}) if a < b)

    def summary(self) -> dict:
        return {
            "nodes": len(self.refs),
            "edges": self.edge_count(),
            "total_weight": round(self.total_weight, 4),
            "big_components": len(self.big),
            "fixed_components": len(self.fixed),
            "domains": sorted({d for d in self.domain.values()}),
            "associations": len(self.associations),
            "edits": self.edits,
        }


# --------------------------------------------------------------------------
# Construction
# --------------------------------------------------------------------------

def _is_connector(inst) -> bool:
    return inst.ref[0] == "J" or "onnector" in (inst.part.description or "")


def _is_ic(inst) -> bool:
    return inst.ref.startswith("U") or bool(inst.part.banks) or bool(
        inst.part.rails)


def build(ctx, ignore_power: bool = True,
          domains: dict = None, locked: set = None) -> CompGraph:
    """Build the weighted component graph for a :class:`LayoutContext`.

    ``ignore_power`` drops rail and plane nets from the clique model entirely
    rather than merely down-weighting them.  Both are defensible; dropping is
    the RL_PCB choice and it is the right one here because bdgen already knows
    which nets are rails (``Net.is_power``) and the stackup already commits
    those to planes, so their contribution to a *placement* objective is noise.
    Set it False to fall back on inverse-size weighting alone.
    """
    g = CompGraph(refs=list(ctx.refs))
    for r in g.refs:
        g.adj.setdefault(r, {})

    nets = ctx.signal_nets if ignore_power else ctx.routable_nets

    # -- 1. clique model with inverse net-size weights --------------------
    # Scaled by net importance as well as net size.  Inverse size alone answers
    # "how localising is this net", which is necessary but not sufficient: it
    # still counts a 250 MSPS analogue output and a general-purpose GPIO as
    # equally important, so a part's block membership is decided by how many
    # nets it has rather than which ones matter.
    #
    # On this board that put the AD9747 DAC in the FPGA's cluster -- 32 LVCMOS
    # bus nets at weight 1 against 2 analogue output nets -- and the cohesion
    # term in the placer then faithfully enforced that grouping, holding the DAC
    # 66 mm from the connectors it drives even after its output nets had been
    # weighted for placement. Weighting one stage and not the other just moves
    # where the wrong answer is decided.
    from bdgen.layout.cost import DEFAULT_NET_WEIGHTS, net_weight_for
    table = getattr(ctx, "net_weights", None) or DEFAULT_NET_WEIGHTS
    for name in nets:
        members = sorted({pd.ref for pd in ctx.net_pads[name]})
        n = len(members)
        if n < 2:
            continue
        w = net_weight_for(ctx.design, name, table) * 2.0 / (n * (n - 1))
        for i in range(n):
            for j in range(i + 1, n):
                g.add_weight(members[i], members[j], w)

    # -- 2. classify big / fixed ------------------------------------------
    for ref in g.refs:
        inst = ctx.design.instances[ref]
        area = ctx.keepout[ref].area
        if area >= BIG_AREA_MM2 or _is_connector(inst) or (
                _is_ic(inst) and len(inst.part.pins) >= 16):
            g.big.add(ref)
        if _is_connector(inst):
            g.fixed.add(ref)
    if locked:
        g.fixed |= set(locked)

    # -- 3. domains -------------------------------------------------------
    g.domain = dict(domains or {})
    for ref in g.refs:
        g.domain.setdefault(ref, "")

    # -- 4. decap associations --------------------------------------------
    g.associations = assign_decoupling(ctx)

    g.edits = {"repelled": 0, "repel_deferred": 0, "attracted": 0,
               "partitioned": 0, "partition_deferred": 0}
    return g


def apply_constraints(g: CompGraph, repel_big: bool = True,
                      attract_decaps: bool = True,
                      partition_domains: bool = True) -> CompGraph:
    """Edit edge weights so the clusterer honours the constraints.

    Order matters: partition last, so a domain cut wins over an attraction.
    A decoupling capacitor and its IC are by construction in the same domain,
    so in practice the two never actually conflict -- but if a design ever puts
    them in different domains, the domain is the deliberate statement and the
    association is the derived one, so the domain must win.
    """
    if attract_decaps:
        for cap, ic in g.associations:
            if cap in g.adj and ic in g.adj:
                g.set_weight(cap, ic, max(g.weight(cap, ic), ATTRACT_WEIGHT))
                g.edits["attracted"] += 1

    if repel_big:
        heavy = sorted(g.big | g.fixed)
        for i, a in enumerate(heavy):
            for b in heavy[i + 1:]:
                w = g.weight(a, b)
                if w <= 0.0:
                    continue
                # Removing this edge must not strand either endpoint.  If it
                # would, attenuate and leave the split to the clusterer's
                # post-condition -- a degree-1 node joins its only neighbour's
                # community whatever the weight, so attenuating is honest
                # about having no effect rather than pretending otherwise.
                if g.degree(a) - w > 1e-12 and g.degree(b) - w > 1e-12:
                    g.set_weight(a, b, 0.0)
                    g.edits["repelled"] += 1
                else:
                    g.set_weight(a, b, w * REPEL_ATTENUATION)
                    g.edits["repel_deferred"] += 1

    if partition_domains:
        for a in g.refs:
            da = g.domain.get(a, "")
            if not da:
                continue
            for b in list(g.adj.get(a, {})):
                db = g.domain.get(b, "")
                if not db or db == da:
                    continue
                w = g.weight(a, b)
                if w <= 0.0:
                    continue
                if g.degree(a) - w > 1e-12 and g.degree(b) - w > 1e-12:
                    g.set_weight(a, b, 0.0)
                    g.edits["partitioned"] += 1
                else:
                    g.set_weight(a, b, w * REPEL_ATTENUATION)
                    g.edits["partition_deferred"] += 1

    isolated = [r for r in g.refs if g.degree(r) <= 1e-12]
    g.edits["isolated_after_constraints"] = len(isolated)
    return g


# --------------------------------------------------------------------------
# Decoupling assignment
# --------------------------------------------------------------------------

def _is_two_pin_cap(inst) -> bool:
    return inst.part.key == "C" or (
        inst.ref.startswith("C") and len(inst.part.pins) == 2)


def assign_decoupling(ctx) -> list:
    """Assign each decoupling capacitor to the IC it serves.

    A rail net carrying 180 capacitors and 20 integrated circuits does not say
    which cap belongs to which pin, so the assignment is *constructed*:

      1. For each rail net, find the ICs with power pins on it and the two-pin
         capacitors bridging it to a ground net.
      2. Give each IC a demand, using the same ``CAPS_PER_PIN`` table the
         ``power.decoupling`` rule uses -- so the layout objective and the
         schematic rule cannot disagree about how many caps an IC wants.
      3. Distribute the available caps to ICs largest-demand-first, so the
         parts that need the most local charge get served before the
         stragglers.

    Capacitors left over once every IC's demand is met are not decoupling at
    all -- they are **bulk**, and bulk belongs at the regulator output that
    sources the rail, not at a logic pin.  Those are assigned to
    ``Rail.source_ref``, which the power tree already records, so the owner is
    looked up rather than invented.  This matters more than it sounds: with
    rail and ground nets dropped from the clique model, an association edge is
    the *only* connectivity a two-pin decap has, so a cap left unassigned is an
    isolated node that clustering can only place arbitrarily.

    Deterministic, and reported: ``layout_report`` prints the count, and
    ``layout.decap_distance`` checks each assigned pair against the distance
    that made the assignment worth making.  Returns ``[(cap_ref, owner_ref)]``.
    """
    design = ctx.design

    # capacitors that bridge a non-ground net to a ground net
    cap_rail: dict = {}
    for ref, inst in design.instances.items():
        if not _is_two_pin_cap(inst):
            continue
        nets = [n for n in design.nets_on(ref)]
        if len(nets) != 2:
            continue
        gnds = [n for n in nets if _is_gnd(n)]
        rails = [n for n in nets if not _is_gnd(n)]
        if len(gnds) == 1 and len(rails) == 1:
            cap_rail.setdefault(rails[0], []).append(ref)

    # ICs with power pins, and their demand per rail net
    demand: dict = {}
    for ref, inst in sorted(design.instances.items()):
        if not (inst.part.rails or inst.part.banks) and len(
                inst.part.pins) < 8:
            continue
        per_supply: dict = {}
        for p in inst.part.pins:
            if p.type.value == "power_in" and p.supply and not _is_gnd(
                    p.supply):
                per_supply.setdefault(p.supply, []).append(p)
        for supply, pins in per_supply.items():
            net = design.net_of(ref, pins[0].number)
            if net is None:
                continue
            role = _supply_role(supply)
            want = max(1, int(round(len(pins) * CAPS_PER_PIN.get(role, 0.5))))
            demand.setdefault(net.name, []).append((want, ref))

    out = []
    for net_name, caps in sorted(cap_rail.items()):
        pool = sorted(caps)
        wants = sorted(demand.get(net_name, []), reverse=True)

        # A stated owner beats a reconstructed one.  The builder records who a
        # cap serves at the moment it is created (``owned_by`` / ``owner=``),
        # and that is knowledge the netlist does not contain: when an FPGA and
        # the PMIC that feeds it sit on the same rail, both are plausible
        # owners here and the pairing below would be arbitrary between them.
        # Honouring the statement also spends the demand, so the round-robin
        # only distributes what nobody has claimed.
        remaining_want = {ref: want for want, ref in wants}
        claimed = []
        for cap in list(pool):
            owner = design.instances[cap].attributes.get("decouples")
            if not owner or owner not in design.instances:
                continue
            pool.remove(cap)
            claimed.append((cap, owner))
            if owner in remaining_want:
                remaining_want[owner] -= 1
        out.extend(claimed)
        wants = sorted(((max(0, w), r) for r, w in remaining_want.items()),
                       reverse=True)

        # round-robin by remaining demand, largest first: an IC asking for 8
        # caps gets served before one asking for 1, but neither starves
        remaining = {ref: want for want, ref in wants}
        while pool and any(v > 0 for v in remaining.values()):
            for _want, ref in wants:
                if not pool:
                    break
                if remaining[ref] <= 0:
                    continue
                out.append((pool.pop(0), ref))
                remaining[ref] -= 1

        # whatever is left is bulk capacitance: it belongs at the regulator
        # that sources this rail, which the power tree already names
        if pool:
            owner = _rail_source(design, net_name)
            if owner is None and wants:
                # no declared source -- fall back on the hungriest consumer,
                # which is where the charge is actually going
                owner = wants[0][1]
            if owner is not None:
                out.extend((cap, owner) for cap in pool)
    return out


def _rail_source(design, net_name: str):
    """The instance that generates a rail, from the power tree.

    ``Rail.source_ref`` is populated by the design's own rail declarations, so
    a bulk capacitor's owner is read out of the power tree rather than guessed
    from the netlist.  Returns None for an input rail arriving on a connector,
    which has no on-board source.
    """
    rail = design.rails.get(net_name)
    if rail is None or not rail.source_ref:
        return None
    return rail.source_ref if rail.source_ref in design.instances else None


def _is_gnd(name: str) -> bool:
    n = (name or "").upper()
    return n.startswith("GND") or n in ("VSS", "AGND", "DGND", "PGND",
                                        "EARTH", "VSSA")


# --------------------------------------------------------------------------
# Domain inference
# --------------------------------------------------------------------------

#: Keywords that put a part in a domain.  Deliberately conservative: a wrong
#: domain assignment cuts real edges and produces a worse layout than none, so
#: anything unrecognised stays in the empty domain and is clustered on
#: connectivity alone.
#: Switching supplies only.  "ldo" and the bare word "regulator" used to be in
#: here, and that is what put U30 -- an LT3045, a *linear* regulator whose only
#: load is the precision DAC -- into the `power` domain, 15 mm from the
#: analogue front end by one requirement and 0.2 mm from its own load by
#: another.  Both requirements were right; the classification was wrong.  A
#: linear regulator has no switching return current, which is the entire thing
#: domain separation exists to keep away from analogue.
_DOMAIN_HINTS = (
    ("power", ("buck", "boost", "pmic", "dc-dc", "dcdc", "switching",
               "load switch", "inductor", "power management")),
    ("analog", ("adc", "dac", "amplifier", "op-amp", "opamp", "reference",
                "attenuator", "analog", "converter", "vref")),
    ("clock", ("clock", "pll", "oscillator", "jitter", "vcxo", "tcxo")),
)


def infer_domains(ctx) -> dict:
    """Guess a domain per part from its description and net classes.

    This is the MIT 6.155 zoning rule -- power, digital and analogue in
    separate regions, analogue furthest from the switcher -- expressed as a
    graph partition so it takes effect during clustering rather than being
    checked after placement, when it is too late to act on.
    """
    out = {}
    for ref in ctx.refs:
        inst = ctx.design.instances[ref]
        text = " ".join([inst.part.description or "", inst.part.mpn or "",
                         inst.value or ""]).lower()
        found = ""
        for dom, keys in _DOMAIN_HINTS:
            if any(k in text for k in keys):
                found = dom
                break
        out[ref] = found

    # A linear regulator belongs to whatever it feeds.  That is not a guess
    # from a description string -- `Rail.kind` and `Rail.source_ref` are
    # already in the design, so the answer is looked up.  An ultralow-noise LDO
    # sitting next to the converter it supplies is the whole reason it was
    # specified; holding it at arm's length from the analogue section defeats
    # the part.
    design = ctx.design
    for name, rail in sorted(design.rails.items()):
        src = getattr(rail, "source_ref", "")
        if not src or src not in out:
            continue
        if getattr(rail, "kind", "") not in ("ldo", "linear"):
            continue
        served = {out.get(l.ref, "") for l in getattr(design, "loads", ())
                  if l.rail == name}
        served.discard("")
        served.discard("power")
        if len(served) == 1:
            out[src] = served.pop()

    # a passive inherits the domain of the domain-bearing parts it connects to,
    # but only when they agree; a cap between the analogue and power domains is
    # the boundary and belongs to neither
    for ref in ctx.refs:
        if out[ref]:
            continue
        seen = set()
        for name, pads in ctx.net_pads.items():
            refs = {p.ref for p in pads}
            if ref not in refs or len(refs) > 6:
                continue
            for other in refs:
                if other != ref and out.get(other):
                    seen.add(out[other])
        if len(seen) == 1:
            out[ref] = seen.pop()
    return out
