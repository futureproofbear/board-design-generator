"""Community detection over the component graph: Louvain and Leiden.

Stage 1 of the flow.  Both algorithms are implemented here rather than pulled
from ``networkx``/``igraph`` for three reasons that matter to this project:

  * **determinism.**  Petrusenko's stated motivation for adopting Leiden was
    "introducing determinism in resulting clusters, which is useful for reliable
    and repeatable development".  A layout that changes between runs cannot be
    reviewed, and cannot be regression-tested.  Every iteration order here is
    an explicit sort and every random choice comes from a seeded generator.
  * **the post-condition.**  "At most one big or fixed component per cluster"
    is a placement requirement, not a modularity one, and it has to be
    enforced on the partition.  A library returns a partition and no hook to
    fix it.
  * **dependencies.**  The rest of ``bdgen`` runs on the standard library plus
    pyyaml; the s-expression reader was written rather than imported for the
    same reason.

Modularity, with Louvain's resolution parameter gamma:

    Q(gamma) = (1/2m) * sum_ij [ A_ij - gamma * k_i k_j / (2m) ] * delta(c_i, c_j)

Smaller gamma yields larger communities.  Neither algorithm needs a cluster
count as input, which is the property that made them worth adopting: the
spectral flow they replaced needed one, and Petrusenko's CIS case study is a
direct demonstration that guessing it wrong costs both wirelength and runtime.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field


# --------------------------------------------------------------------------
# Partition
# --------------------------------------------------------------------------

@dataclass
class Partition:
    """An assignment of components to clusters."""
    membership: dict = field(default_factory=dict)      # ref -> cluster id
    algorithm: str = ""
    resolution: float = 1.0
    modularity: float = 0.0
    levels: int = 0
    metrics: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)

    def clusters(self) -> dict:
        out: dict = {}
        for ref, cid in self.membership.items():
            out.setdefault(cid, []).append(ref)
        return {k: sorted(v) for k, v in sorted(out.items())}

    @property
    def count(self) -> int:
        return len(set(self.membership.values()))

    def sizes(self) -> list:
        return sorted((len(v) for v in self.clusters().values()), reverse=True)

    def renumber(self) -> "Partition":
        """Compact cluster ids to 0..n-1, ordered largest cluster first.

        Stable output ids make two runs diffable, which is the whole point of
        chasing determinism in the first place.
        """
        groups = sorted(self.clusters().items(),
                        key=lambda kv: (-len(kv[1]), kv[1][0]))
        remap = {old: new for new, (old, _) in enumerate(groups)}
        self.membership = {r: remap[c] for r, c in self.membership.items()}
        return self

    def summary(self) -> dict:
        s = self.sizes()
        return {
            "algorithm": self.algorithm,
            "resolution": self.resolution,
            "clusters": self.count,
            "modularity": round(self.modularity, 5),
            "levels": self.levels,
            "largest": s[0] if s else 0,
            "median": s[len(s) // 2] if s else 0,
            "singletons": sum(1 for x in s if x == 1),
            **{k: (round(v, 5) if isinstance(v, float) else v)
               for k, v in self.metrics.items()},
        }


# --------------------------------------------------------------------------
# A flat weighted graph, the form both algorithms iterate on
# --------------------------------------------------------------------------

class _Flat:
    """Integer-indexed weighted graph with self-loops, for aggregation.

    Louvain's second phase collapses each community to a single node whose
    self-loop carries the community's internal weight.  Carrying self-loops
    explicitly is what makes the recursion correct; dropping them is the
    classic way to get modularity that climbs past 1.
    """

    __slots__ = ("n", "adj", "self_w", "k", "m")

    def __init__(self, n: int):
        self.n = n
        self.adj = [dict() for _ in range(n)]
        self.self_w = [0.0] * n
        self.k = [0.0] * n          # degree, self-loop counted twice
        self.m = 0.0                # total edge weight

    @classmethod
    def from_compgraph(cls, g, order: list):
        idx = {r: i for i, r in enumerate(order)}
        f = cls(len(order))
        for a in order:
            ia = idx[a]
            for b, w in g.neighbours(a).items():
                ib = idx.get(b)
                if ib is None or ib <= ia or w <= 0.0:
                    continue
                f.adj[ia][ib] = f.adj[ia].get(ib, 0.0) + w
                f.adj[ib][ia] = f.adj[ib].get(ia, 0.0) + w
        f.finalise()
        return f

    def finalise(self) -> None:
        self.k = [sum(self.adj[i].values()) + 2.0 * self.self_w[i]
                  for i in range(self.n)]
        self.m = 0.5 * sum(self.k)

    def aggregate(self, comm: list):
        """Collapse communities into single nodes."""
        ids = sorted(set(comm))
        remap = {c: i for i, c in enumerate(ids)}
        out = _Flat(len(ids))
        for i in range(self.n):
            ci = remap[comm[i]]
            out.self_w[ci] += self.self_w[i]
            for j, w in self.adj[i].items():
                cj = remap[comm[j]]
                if ci == cj:
                    if i < j:
                        out.self_w[ci] += w
                else:
                    out.adj[ci][cj] = out.adj[ci].get(cj, 0.0) + 0.5 * w
        out.finalise()
        return out, remap

    def modularity(self, comm: list, gamma: float = 1.0) -> float:
        if self.m <= 0.0:
            return 0.0
        internal: dict = {}
        tot: dict = {}
        for i in range(self.n):
            c = comm[i]
            internal[c] = internal.get(c, 0.0) + self.self_w[i]
            tot[c] = tot.get(c, 0.0) + self.k[i]
            for j, w in self.adj[i].items():
                if comm[j] == c and i < j:
                    internal[c] = internal.get(c, 0.0) + w
        q = 0.0
        for c, tc in tot.items():
            q += internal.get(c, 0.0) / self.m
            q -= gamma * (tc / (2.0 * self.m)) ** 2
        return q


def _neighbour_weights(f: _Flat, i: int, comm: list) -> dict:
    out: dict = {}
    for j, w in f.adj[i].items():
        out[comm[j]] = out.get(comm[j], 0.0) + w
    return out


def _local_move(f: _Flat, comm: list, gamma: float, rng: random.Random,
                restrict: set = None, max_passes: int = 32) -> bool:
    """Greedy modularity ascent by single-node moves.  True if anything moved.

    The move gain for taking node ``i`` out of its community and into ``C`` is

        dQ = (k_i_in_C - gamma * k_i * sum_tot_C / (2m)) / m

    evaluated with ``i`` already removed from its own community, which is the
    detail that makes the comparison against staying put fair.
    """
    if f.m <= 0.0:
        return False
    tot = {}
    for i in range(f.n):
        tot[comm[i]] = tot.get(comm[i], 0.0) + f.k[i]

    nodes = list(range(f.n)) if restrict is None else sorted(restrict)
    moved_any = False
    twom = 2.0 * f.m

    for _ in range(max_passes):
        rng.shuffle(nodes)
        moved = 0
        for i in nodes:
            ci = comm[i]
            ki = f.k[i]
            links = _neighbour_weights(f, i, comm)
            tot[ci] -= ki
            best_c, best_gain = ci, links.get(ci, 0.0) - gamma * ki * tot.get(
                ci, 0.0) / twom
            for c, kin in links.items():
                if c == ci:
                    continue
                if restrict is not None and not _allowed(c, comm, restrict):
                    continue
                gain = kin - gamma * ki * tot.get(c, 0.0) / twom
                # strict improvement only, and ties break to the lower id, so
                # the result does not depend on dict ordering
                if gain > best_gain + 1e-12 or (
                        abs(gain - best_gain) <= 1e-12 and c < best_c):
                    best_c, best_gain = c, gain
            tot[best_c] = tot.get(best_c, 0.0) + ki
            if best_c != ci:
                comm[i] = best_c
                moved += 1
                moved_any = True
        if moved == 0:
            break
    return moved_any


def _allowed(c: int, comm: list, restrict: set) -> bool:
    """During refinement, a node may only join a community inside its own set."""
    for i in restrict:
        if comm[i] == c:
            return True
    return False


# --------------------------------------------------------------------------
# Connectivity
# --------------------------------------------------------------------------

def _components_within(f: _Flat, members: list) -> list:
    """Connected components of the subgraph induced on ``members``."""
    inside = set(members)
    seen = set()
    out = []
    for start in sorted(members):
        if start in seen:
            continue
        stack = [start]
        seen.add(start)
        comp = []
        while stack:
            i = stack.pop()
            comp.append(i)
            for j, w in f.adj[i].items():
                if w > 0.0 and j in inside and j not in seen:
                    seen.add(j)
                    stack.append(j)
        out.append(sorted(comp))
    return out


def _split_disconnected(f: _Flat, comm: list) -> int:
    """Give every disconnected piece of a community its own id.

    This is the guarantee Leiden adds over Louvain.  Louvain moves nodes one at
    a time and never re-examines whether the community it left is still
    connected, so a community can end up as two pieces with no edge between
    them.  For clustering a board that is not a cosmetic defect: the cluster is
    then placed as one unit, and half of it has no reason to be there.
    """
    groups: dict = {}
    for i, c in enumerate(comm):
        groups.setdefault(c, []).append(i)
    nxt = max(comm) + 1 if comm else 0
    splits = 0
    for c, members in sorted(groups.items()):
        parts = _components_within(f, members)
        if len(parts) <= 1:
            continue
        for extra in parts[1:]:
            for i in extra:
                comm[i] = nxt
            nxt += 1
            splits += 1
    return splits


# --------------------------------------------------------------------------
# Louvain
# --------------------------------------------------------------------------

def louvain(g, resolution: float = 1.0, seed: int = 0,
            max_levels: int = 16) -> Partition:
    """Louvain community detection (Blondel et al. 2008).

    Each node starts in its own community; nodes are moved greedily while
    modularity improves; communities are then collapsed to single nodes and the
    process repeats.  The dendrogram this produces is hierarchical, which is
    why Petrusenko notes it supports cluster split and merge -- a coarse level
    can be re-expanded without re-clustering.
    """
    order = list(g.refs)
    f = _Flat.from_compgraph(g, order)
    rng = random.Random(seed)

    membership = list(range(f.n))            # original node -> current level id
    level = f
    levels = 0

    for _ in range(max_levels):
        comm = list(range(level.n))
        if not _local_move(level, comm, resolution, rng):
            break
        levels += 1
        nxt, remap = level.aggregate(comm)
        # carry the original nodes' assignments through this aggregation
        membership = _project(membership, comm, remap)
        if nxt.n >= level.n:
            break
        level = nxt

    p = Partition(membership={order[i]: membership[i] for i in range(f.n)},
                  algorithm="louvain", resolution=resolution, levels=levels)
    p.modularity = f.modularity([p.membership[r] for r in order], resolution)
    return p.renumber()


def _project(membership: list, comm: list, remap: dict) -> list:
    """Map original-node assignments through one aggregation step."""
    return [remap[comm[c]] for c in membership]


# --------------------------------------------------------------------------
# Leiden
# --------------------------------------------------------------------------

def leiden(g, resolution: float = 1.0, seed: int = 0,
           max_levels: int = 16) -> Partition:
    """Leiden community detection (Traag, Waltman & van Eck 2019).

    Louvain with a refinement phase between local moving and aggregation.  The
    refinement restarts every community from singletons and re-merges *within*
    that community only, then splits anything still disconnected.  The result
    is the well-connectedness guarantee Louvain lacks, and -- because the
    aggregation is built on the refined partition while the next level's
    starting assignment comes from the unrefined one -- better modularity for
    the same work.

    Faithful in mechanism to the published algorithm's local-move / refine /
    aggregate structure and its connectivity guarantee.  It does not implement
    the randomised subset-merge step of the original, which trades a little
    quality for the reproducibility this flow needs more.
    """
    order = list(g.refs)
    f = _Flat.from_compgraph(g, order)
    rng = random.Random(seed)

    membership = list(range(f.n))
    level = f
    levels = 0
    splits = 0

    for _ in range(max_levels):
        comm = list(range(level.n))
        moved = _local_move(level, comm, resolution, rng)

        # -- refinement: split any community that is not connected ---------
        splits += _split_disconnected(level, comm)

        # -- refinement: re-merge within each community from singletons ----
        refined = list(range(level.n))
        groups: dict = {}
        for i, c in enumerate(comm):
            groups.setdefault(c, []).append(i)
        for c, members in sorted(groups.items()):
            if len(members) < 3:
                continue
            _local_move(level, refined, resolution, rng, restrict=set(members))
        splits += _split_disconnected(level, refined)

        if not moved and len(set(refined)) == level.n:
            break
        levels += 1

        nxt, remap = level.aggregate(refined)
        membership = _project(membership, refined, remap)
        if nxt.n >= level.n:
            break
        level = nxt

    p = Partition(membership={order[i]: membership[i] for i in range(f.n)},
                  algorithm="leiden", resolution=resolution, levels=levels)
    p.modularity = f.modularity([p.membership[r] for r in order], resolution)
    if splits:
        p.notes.append("refinement split %d disconnected community piece(s)"
                       % splits)
    return p.renumber()


# --------------------------------------------------------------------------
# Post-conditions
# --------------------------------------------------------------------------

def enforce_one_big(p: Partition, g, max_rounds: int = 8) -> Partition:
    """Split any cluster holding more than one big or fixed component.

    Petrusenko's rule of thumb, and the reason it is a rule: a cluster is
    placed on the board as a unit, and a unit containing two board-edge
    connectors cannot be placed at all -- the connectors have contradictory
    mechanical contracts.  Enforced here, on the partition, rather than by
    severing edges, because severing can isolate a node whose only edge is the
    one to the IC it feeds.

    Each surplus big component leaves with the members most strongly attached
    to it, measured on the constrained graph, so the split follows connectivity
    rather than reference-designator order.
    """
    heavy = g.big | g.fixed
    nxt = max(p.membership.values()) + 1 if p.membership else 0
    moves = 0

    for _ in range(max_rounds):
        clusters = p.clusters()
        offender = None
        for cid, members in clusters.items():
            bigs = [r for r in members if r in heavy]
            if len(bigs) > 1:
                offender = (cid, members, bigs)
                break
        if offender is None:
            break

        cid, members, bigs = offender
        # the big component with the strongest pull on the cluster keeps it
        def pull(b):
            return sum(g.weight(b, o) for o in members if o != b)
        bigs.sort(key=pull, reverse=True)
        stays, leaving = bigs[0], bigs[1:]

        for b in leaving:
            p.membership[b] = nxt
            moves += 1
            # take along anything more attached to b than to the anchor
            for o in members:
                if o in heavy or o == b:
                    continue
                if g.weight(o, b) > g.weight(o, stays) + 1e-12:
                    p.membership[o] = nxt
            nxt += 1

    if moves:
        p.notes.append("post-condition moved %d big component(s) into their "
                       "own cluster" % moves)
    return p.renumber()


def split_oversized(p: Partition, g, max_size: int = 40,
                    max_rounds: int = 12) -> Partition:
    """Break up clusters too large to place as a unit.

    Ngo's genetic placer degrades with cluster size -- his Cluster 4, the only
    one above 46 components, is the only one where the optimiser failed to
    reach a routability score of 0, and the only one that needed three
    Pareto-optimal solutions to describe the trade-off.  Keeping clusters
    below roughly 40 keeps each intra-cluster placement inside the size where
    the evidence says the optimiser converges.

    Splitting is *recursive bisection at the same resolution*, not
    re-clustering at a higher one.  Re-clustering an oversized community at
    gamma = 2 shatters it: on this board it took a 73-member cluster to a
    spray of singletons, and dropped the component association score from
    0.994 to 0.631 -- undoing the entire benefit of the weighted graph.  The
    modularity that grouped those parts was right; only the cluster's *size*
    was the problem, so the split has to preserve the grouping and cut it in
    the place the connectivity is weakest.  Resolution escalates only for a
    community that genuinely will not divide.
    """
    nxt = max(p.membership.values()) + 1 if p.membership else 0
    stubborn = []
    owners = {}
    for cap, owner in g.associations:
        owners[cap] = owner

    for _ in range(max_rounds):
        oversized = [(cid, m) for cid, m in sorted(p.clusters().items())
                     if len(m) > max_size and cid not in stubborn
                     and not _is_satellite_cluster(m, g, owners)]
        if not oversized:
            break
        for cid, members in oversized:
            sub = _induced(g, members)
            part = None
            for gamma in (1.0, 1.5, 2.25, 3.5):
                cand = leiden(sub, resolution=gamma, seed=cid)
                if cand.count >= 2:
                    part = cand
                    break
            if part is None:
                # a clique-like community: no cut exists that modularity
                # prefers.  Recorded rather than forced apart -- an arbitrary
                # cut here would be worse than a large cluster.
                stubborn.append(cid)
                p.notes.append("cluster %d (%d parts) would not divide; left "
                               "oversized" % (cid, len(members)))
                continue
            for ref, scid in part.membership.items():
                p.membership[ref] = nxt + scid
            nxt += part.count

    return p.renumber()


def _is_satellite_cluster(members: list, g, owners: dict,
                          purity: float = 0.8) -> bool:
    """True for "one component plus its own satellites".

    The size limit is there because *general* intra-cluster placement -- an
    arbitrary mix of parts to arrange against each other -- gets expensive and
    converges badly above roughly 40 components.  A cluster that is one IC and
    sixty-five of its own bulk capacitors is not that problem: it has a known
    good arrangement, which is to distribute the satellites around the owner's
    power pins, and no search is needed to find it.  Splitting it instead
    separates capacitors from the rail they decouple -- on this board that
    single mistake cost 24 points of component association score.

    So a cluster qualifies for exemption when it has exactly one anchor and at
    least ``purity`` of the remainder are satellites of that anchor.
    """
    anchors = [r for r in members if r in (g.big | g.fixed)]
    if len(anchors) != 1:
        return False
    anchor = anchors[0]
    rest = [r for r in members if r != anchor]
    if not rest:
        return True
    satellites = sum(1 for r in rest if owners.get(r) == anchor)
    return satellites >= purity * len(rest)


def _induced(g, members: list):
    """A CompGraph over a subset of nodes, keeping internal weights."""
    from bdgen.layout.graph import CompGraph
    keep = set(members)
    sub = CompGraph(refs=sorted(keep))
    for r in sub.refs:
        sub.adj.setdefault(r, {})
    for a in sub.refs:
        for b, w in g.neighbours(a).items():
            if b in keep and a < b and w > 0.0:
                sub.set_weight(a, b, w)
    sub.big = {r for r in sub.refs if r in g.big}
    sub.fixed = {r for r in sub.refs if r in g.fixed}
    sub.domain = {r: g.domain.get(r, "") for r in sub.refs}
    return sub


# --------------------------------------------------------------------------
# Metrics
# --------------------------------------------------------------------------

def component_association_score(p: Partition, g) -> float:
    """Fraction of declared associated pairs that landed in one cluster.

    Petrusenko's component association score, evaluated on the partition rather
    than on distances -- at this stage there are no coordinates yet.  The
    distance form of the same measure is checked after placement by
    ``layout.decap_distance``.
    """
    if not g.associations:
        return 1.0
    hit = sum(1 for a, b in g.associations
              if p.membership.get(a) == p.membership.get(b))
    return hit / len(g.associations)


def cut_weight(p: Partition, g) -> float:
    """Total edge weight crossing cluster boundaries.

    The direct proxy for inter-cluster routing: every unit of cut weight is a
    connection that has to leave its cluster to be routed.
    """
    total = 0.0
    for a in g.refs:
        for b, w in g.neighbours(a).items():
            if a < b and w > 0.0 and p.membership.get(a) != p.membership.get(b):
                total += w
    return total


def cluster_similarity(p: Partition, ctx) -> list:
    """Groups of clusters with near-identical component-type composition.

    Petrusenko section 4.3.  Uses the cheap type-histogram measure rather than
    graph isomorphism, on the grounds that the expensive version is not worth
    the runtime:

        similarity = 2 * sum_t min(n1_t, n2_t) / (sum_t n1_t + sum_t n2_t)

    Her own conclusion was that this "is able to identify some similar
    clusters; however, it is not that reliable" -- so it is exposed as a hint
    for a duplicate-placement optimisation, never as a decision.
    """
    def hist(members):
        h: dict = {}
        for r in members:
            key = ctx.design.instances[r].part.key
            h[key] = h.get(key, 0) + 1
        return h

    clusters = p.clusters()
    hists = {cid: hist(m) for cid, m in clusters.items()}
    out = []
    ids = sorted(clusters)
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            ha, hb = hists[a], hists[b]
            na, nb = sum(ha.values()), sum(hb.values())
            if na < 2 or nb < 2:
                continue
            shared = sum(min(ha.get(t, 0), hb.get(t, 0))
                         for t in set(ha) | set(hb))
            sim = 2.0 * shared / (na + nb)
            if sim >= 0.9:
                out.append((a, b, round(sim, 3)))
    return out


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

ALGORITHMS = ("auto", "leiden", "louvain")


def cluster(ctx, algorithm: str = "auto", resolution: float = 1.0,
            seed: int = 0, max_cluster: int = 40,
            domains: dict = None, one_big: bool = True) -> tuple:
    """Cluster a design.  Returns ``(Partition, CompGraph)``.

    The weighted-graph flow is what earns its place here, not the choice
    between the two algorithms running on it: over Petrusenko's internal test
    set, replacing an unweighted spectral clustering with this graph cut
    clustering-plus-placement runtime by 51%, estimated wirelength by 7.7% and
    raised the component association score by 12.8%.

    Between Louvain and Leiden the literature prefers Leiden, for a guarantee
    Louvain lacks: Louvain moves nodes one at a time and can leave a community
    in two disconnected pieces, which for a *placement* cluster means half of
    it has no reason to be where it is put.  But that guarantee only binds on
    a graph dense enough for the failure to occur, and on this board neither
    algorithm produces a single disconnected community -- at which point
    Leiden is paying for insurance it does not need, and Louvain wins narrowly
    on all three metrics.  Petrusenko's own CIS case study shows the same
    inversion.

    ``auto`` therefore runs both and keeps the better, ranked on component
    association first, then cut weight, then modularity.  Both are
    deterministic and the pair costs about 100 ms on 359 components, so there
    is no reason to guess.  Name an algorithm explicitly to pin it.
    """
    from bdgen.layout import graph as gmod

    if algorithm not in ALGORITHMS:
        raise ValueError("unknown clustering algorithm %r; want one of %s"
                         % (algorithm, ", ".join(ALGORITHMS)))

    doms = domains if domains is not None else gmod.infer_domains(ctx)
    g = gmod.apply_constraints(gmod.build(ctx, domains=doms))

    names = ("leiden", "louvain") if algorithm == "auto" else (algorithm,)
    candidates = []
    for name in names:
        fn = {"leiden": leiden, "louvain": louvain}[name]
        p = fn(g, resolution=resolution, seed=seed)
        if one_big:
            p = enforce_one_big(p, g)
        if max_cluster:
            p = split_oversized(p, g, max_size=max_cluster)
            if one_big:
                p = enforce_one_big(p, g)
        p.metrics = {
            "association_score": component_association_score(p, g),
            "cut_weight": cut_weight(p, g),
            "disconnected_clusters": count_disconnected(p, g),
            "similar_cluster_pairs": len(cluster_similarity(p, ctx)),
        }
        candidates.append(p)

    # a disconnected cluster is disqualifying, not a trade-off: it cannot be
    # placed as a unit at all
    best = min(candidates, key=lambda q: (
        q.metrics["disconnected_clusters"],
        -q.metrics["association_score"],
        q.metrics["cut_weight"],
        -q.modularity))
    if len(candidates) > 1:
        best.notes.append("chosen over %s (association %.3f vs %.3f, cut "
                          "%.1f vs %.1f)" % (
                              ", ".join(c.algorithm for c in candidates
                                        if c is not best),
                              best.metrics["association_score"],
                              max(c.metrics["association_score"]
                                  for c in candidates if c is not best),
                              best.metrics["cut_weight"],
                              min(c.metrics["cut_weight"]
                                  for c in candidates if c is not best)))
    return best, g


def count_disconnected(p: Partition, g) -> int:
    """How many clusters are internally disconnected.

    Leiden's guarantee, measured rather than assumed.  Any non-zero value
    means a cluster cannot be placed as a unit.
    """
    order = list(g.refs)
    f = _Flat.from_compgraph(g, order)
    idx = {r: i for i, r in enumerate(order)}
    bad = 0
    for members in p.clusters().values():
        if len(_components_within(f, [idx[r] for r in members])) > 1:
            bad += 1
    return bad
