"""Stage 4: legalisation -- turn a global placement into a manufacturable one.

Global placement deliberately allows overlap, because forbidding it makes the
problem combinatorial.  Legalisation removes the overlap while preserving what
global placement decided, and the distinction matters: a legaliser that is free
to reorder components can undo every gain, which is why NS-Place reports its
legaliser preserves 77% of the net-separation improvement rather than all of it.

Cheng et al. legalise with a mixed-integer linear program over the standard
non-overlap disjunctions:

    x_i + w_i <= x_j + W(p_ij + q_ij)          i left of j
    y_i + h_i <= y_j + H(1 + p_ij - q_ij)      i under j
    ...                                         with p_ij, q_ij binary

and their key move is to *eliminate most of the binaries* using the global
placement: for each pair, whichever of the horizontal or vertical separation is
already larger becomes a fixed relative-position constraint, and that pair's
binaries disappear.

This implements the same idea without a MILP solver, which ``bdgen`` has no
dependency for.  The derived relative positions are treated as hard ordering
constraints and satisfied by constrained iterative separation: each overlapping
pair is pushed apart *along its assigned axis only*, in proportion to the
components' sizes, with locked components immovable.  Because every pair's axis
is fixed in advance, the pushes cannot fight each other into a cycle the way
free-direction separation does, and the ordering global placement chose survives
by construction rather than by luck.

A component that still overlaps after the iteration budget is placed by
nearest-free-space search, and reported.  Silently leaving an overlap would
produce a board that fails DRC with no explanation of which stage gave up.
"""
from __future__ import annotations

import math

import numpy as np

from bdgen.layout import cost as K
from bdgen.layout.model import Layout


#: Placement grid.  KiCad's default fine grid; also keeps emitted coordinates
#: short in the board file, which matters only for diffability but costs
#: nothing.
GRID_MM = 0.05

#: Edge-to-edge clearance enforced between courtyards.  Courtyards already
#: include the assembler's excess, so this is extra insurance for the
#: pick-and-place nozzle, not a substitute for the courtyard.
DEFAULT_CLEARANCE_MM = 0.10


def _overlapping_pairs(st: K.PlacementState, clearance: float) -> list:
    """Every same-side pair whose courtyards overlap, by sweep line."""
    x0, y0, x1, y1 = st.courtyard_boxes()
    order = np.argsort(x0)
    pairs = []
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
            if dx > 0.0 and dy > 0.0:
                pairs.append((j, oi, dx, dy))
        active.append(oi)
    return pairs


def relative_axes(st: K.PlacementState, clearance: float) -> dict:
    """Assign each nearby pair the axis it will be separated along.

    Cheng's relative-position derivation.  For a pair, compare the horizontal
    and vertical *centre* separations normalised by the pair's combined
    half-extents on that axis; the larger normalised separation is the relation
    global placement expressed more clearly, so that is the one to keep.

    Normalising is the part that matters.  Comparing raw gaps biases every
    decision towards the axis the components happen to be smaller on, so a
    23 mm BGA beside an 0402 is always declared "vertically related" whatever
    the placement actually said.
    """
    x0, y0, x1, y1 = st.courtyard_boxes()
    cx = 0.5 * (x0 + x1)
    cy = 0.5 * (y0 + y1)
    hw = 0.5 * (x1 - x0)
    hh = 0.5 * (y1 - y0)

    axes = {}
    for j, i, _dx, _dy in _overlapping_pairs(st, clearance + 2.0):
        sx = abs(cx[i] - cx[j]) / max(hw[i] + hw[j], 1e-9)
        sy = abs(cy[i] - cy[j]) / max(hh[i] + hh[j], 1e-9)
        axes[(min(i, j), max(i, j))] = "x" if sx >= sy else "y"
    return axes


def _resolve(st: K.PlacementState, board, clearance: float,
             rounds: int, axes: dict, damping: float = 0.9,
             weights=None, constraint_every: int = 2,
             constraint_step_mm: float = 0.4,
             constraint_gate: float = 0.05,
             constraint_rounds: int = 40) -> tuple:
    """Push overlapping pairs apart along their assigned axes.

    Interleaved with :func:`_constraint_step` every ``constraint_every``
    rounds, so the layout is steered towards the declared constraints *while*
    it is being made legal rather than afterwards. Set ``weights=None`` to get
    the old separation-only behaviour.
    """
    free = ~st.locked
    constraint_moves = 0
    initial_pairs = None

    for it in range(rounds):
        pairs = _overlapping_pairs(st, clearance)
        if initial_pairs is None:
            initial_pairs = max(len(pairs), 1)
        if not pairs:
            # separation has converged: from here the only thing left to do is
            # follow the constraints, and any move that breaks legality is
            # reverted, so this cannot undo the convergence
            if weights is not None:
                for _ in range(constraint_rounds):
                    n = _constraint_step(st, board, clearance, weights,
                                         constraint_step_mm)
                    constraint_moves += n
                    if n == 0:
                        break
            return it, _overlapping_pairs(st, clearance), constraint_moves

        # Constraint steps are gated on separation being nearly done.
        #
        # Stepping from round zero does not work: the constraint move creates
        # overlap, separation spends the next rounds undoing it, and the two
        # phases trade moves for the whole budget. Measured, that exhausted all
        # 400 rounds and left `between` at 23.65 mm against 12.77 for
        # separation alone -- worse than not trying. Waiting until the
        # remaining overlap is a small fraction of where it started means a
        # constraint move perturbs little and separation can absorb it.
        if (weights is not None and constraint_every
                and it % constraint_every == 0
                and len(pairs) <= constraint_gate * initial_pairs):
            constraint_moves += _constraint_step(
                st, board, clearance, weights, constraint_step_mm)

        x0, y0, x1, y1 = st.courtyard_boxes()
        cx = 0.5 * (x0 + x1)
        cy = 0.5 * (y0 + y1)
        dxs = np.zeros(st.n)
        dys = np.zeros(st.n)
        hits = np.zeros(st.n)

        for j, i, dx, dy in pairs:
            key = (min(i, j), max(i, j))
            axis = axes.get(key)
            if axis is None:
                # a pair that only became adjacent during legalisation: decide
                # now, on the same normalised rule
                axis = "x" if dy >= dx else "y"
                axes[key] = axis

            if axis == "x":
                need = dx
                sign = 1.0 if cx[i] >= cx[j] else -1.0
                # split the correction by inverse area: a 625 mm2 BGA should not
                # be shoved aside by an 0402, it should barely move
                wi, wj = _share(st, i, j)
                dxs[i] += sign * need * wi
                dxs[j] -= sign * need * wj
            else:
                need = dy
                sign = 1.0 if cy[i] >= cy[j] else -1.0
                wi, wj = _share(st, i, j)
                dys[i] += sign * need * wi
                dys[j] -= sign * need * wj
            hits[i] += 1
            hits[j] += 1

        hits = np.where(hits == 0.0, 1.0, hits)
        st.x += np.where(free, damping * dxs / hits, 0.0)
        st.y += np.where(free, damping * dys / hits, 0.0)
        _contain(st, board, free)

    return rounds, _overlapping_pairs(st, clearance), constraint_moves


def _constraint_gradient(st: K.PlacementState, weights):
    """Combined gradient of every declared constraint, per component.

    Sums the terms that express what the *design* asked for -- aux-to-parent,
    "between", matched separations, functional-block cohesion, and the
    functional-block floorplan -- and leaves out wirelength, density and net
    separation. Those are preferences the global placer has already traded off;
    re-litigating them here would just undo its work with a worse view of the
    board.

    The floorplan term belongs in this list and not in the separation loop's
    own objective for the reason the module docstring gives about relative
    position: legalisation is allowed to move a part a few millimetres to make
    room, and a part nudged out of its block's region by an overlap resolution
    is exactly the drift this stage has always produced against every other
    declared constraint -- 2.72 mm of aux-to-parent becoming 10.82 mm.  Steering
    it back *inside* the loop is what the measured comparison in
    :func:`_constraint_step` says to do; a repair pass afterwards recovered 3%.
    """
    gx = np.zeros(st.n)
    gy = np.zeros(st.n)
    for fn, w in ((K.association_cost, weights.assoc),
                  (K.between_cost, weights.between),
                  (K.matched_cost, weights.matched),
                  (K.region_cost, weights.region),
                  (K.cohesion_cost, weights.cohesion)):
        if w == 0.0:
            continue
        _v, ax, ay = fn(st, grad=True)
        gx += w * ax
        gy += w * ay
    return gx, gy


def _constraint_step(st: K.PlacementState, board, clearance: float,
                     weights, step_mm: float) -> int:
    """One constraint-following step, reverting anything that breaks legality.

    Runs *inside* the separation loop, which is the whole point. Legalisation
    used to reach zero overlap first and then have repair passes argue with the
    result; measured, that lost 97% of the placer's `between` satisfaction
    (0.31 mm becoming 12.77 mm) and the repair recovered 3% of it. Stepping
    here means the next separation round starts from the constraint-satisfying
    position and works around it, rather than the reverse.

    Every move is checked and reverted on violation, so this cannot make the
    layout illegal however large ``step_mm`` is -- it can only fail to help.
    """
    gx, gy = _constraint_gradient(st, weights)
    d = np.hypot(gx, gy)
    if not np.any(d > 1e-12):
        return 0

    # scale so the largest constraint-driven move is step_mm; parts with weak
    # gradients move proportionally less
    ref = float(d.max())
    free = ~st.locked
    order = np.argsort(-d)
    moved = 0
    for i in order:
        i = int(i)
        if not free[i] or d[i] <= 1e-12:
            continue
        mag = step_mm * d[i] / ref
        if mag < 1e-4:
            break                      # the rest are smaller still
        ox, oy = st.x[i], st.y[i]
        st.x[i] = ox - mag * gx[i] / d[i]
        st.y[i] = oy - mag * gy[i] / d[i]
        if _overlaps_any(st, i, clearance) or not _inside(st, board, i):
            st.x[i], st.y[i] = ox, oy
        else:
            moved += 1
    return moved


def _share(st, i, j) -> tuple:
    """How much of a pair's correction each component absorbs."""
    ai = max(st.cw[i] * st.ch[i], 1e-6)
    aj = max(st.cw[j] * st.ch[j], 1e-6)
    if st.locked[i]:
        return 0.0, 1.0
    if st.locked[j]:
        return 1.0, 0.0
    # inverse-area split, so the small part yields
    return aj / (ai + aj), ai / (ai + aj)


def _contain(st: K.PlacementState, board, free) -> None:
    # Mechanical keepouts first, the outline second.  Both are "a region a
    # courtyard may not occupy", so they belong in the same step -- but the
    # order matters: pushing a part out of a mounting hole can push it past
    # the board edge, and the outline is the constraint that must win because
    # a part off the board is not a part.  Resolved this way round, a part
    # trapped between a keepout and the edge ends up inside the board and
    # ``layout.keepout`` reports it, instead of silently off the board where
    # only KiCad would find it.
    #
    # Read off the context rather than taken as a parameter so every existing
    # caller is unchanged and a design declaring none pays nothing.
    keepouts = getattr(st.ctx, "keepouts", ())
    if keepouts:
        kx, ky = K.keepout_exit(st, keepouts)
        st.x += np.where(free, kx, 0.0)
        st.y += np.where(free, ky, 0.0)

    x0, y0, x1, y1 = st.courtyard_boxes()
    u = board.usable
    dx = np.zeros(st.n)
    dy = np.zeros(st.n)
    dx = np.where(x0 < u.x0, u.x0 - x0, dx)
    dx = np.where(x1 > u.x1, u.x1 - x1, dx)
    dy = np.where(y0 < u.y0, u.y0 - y0, dy)
    dy = np.where(y1 > u.y1, u.y1 - y1, dy)
    st.x += np.where(free, dx, 0.0)
    st.y += np.where(free, dy, 0.0)


def _move_weight(st: K.PlacementState, j: int) -> float:
    """What it costs to relocate component ``j``, in arbitrary units per mm.

    Courtyard area, floored so that a 0402 is not free.  Area rather than a
    linear dimension because the thing that actually makes a part expensive to
    move is how much it drags with it: a BGA has an escape pattern, a decoupling
    fan-out and a thermal region around it, all of which scale with its
    footprint, while a two-pin passive has a pair of stubs.
    """
    return max(1.0, st.cw[j] * st.ch[j])


def _parent_of(st: K.PlacementState) -> dict:
    """``{aux index: parent index}``, cached on the state."""
    cached = getattr(st, "_parent_index", None)
    if cached is None:
        cached = {int(a): int(p) for a, p in zip(getattr(st, "assoc_aux", ()),
                                                 getattr(st, "assoc_parent", ()))}
        st._parent_index = cached
    return cached


def _free_space_search(st: K.PlacementState, board, i: int, clearance: float,
                       step: float = 1.0, max_radius: float = 60.0,
                       evict: bool = True, _depth: int = 0,
                       origin: tuple = None,
                       region_w: float = 1.0) -> bool:
    """Move component ``i`` to the cheapest position where it fits.

    Spiral outwards from where it is.  Last resort for a component the
    iterative phase could not settle, typically one boxed in by locked parts.

    "Cheapest", not "nearest", because nearest was wrong in a way that showed
    up on the board: U28's decoupling group ended ~90 mm from it, and the cause
    was this search relocating **U28 itself** 73 mm to the first strictly-empty
    gap rather than nudging the handful of 0402s that were in its way. The part
    with the most attached to it was the one that got moved, because it was the
    one being searched for.

    So a candidate position is now scored, not merely accepted: an empty
    position costs ``weight(i) * distance``, and a position blocked only by
    parts cheaper than ``i`` costs that plus what evicting each blocker is
    estimated to cost. The cheapest wins, and evicted blockers are re-searched
    (without further eviction, so this cannot cascade).
    """
    x0, y0, x1, y1 = st.courtyard_boxes()
    others = [j for j in range(st.n)
              if j != i and st.side[j] == st.side[i]]
    ox0, oy0, ox1, oy1 = x0[others], y0[others], x1[others], y1[others]
    w = x1[i] - x0[i]
    h = y1[i] - y0[i]
    u = board.usable
    bx, by = st.x[i], st.y[i]
    # Where the spiral is centred, which is not always where the part is: an
    # evicted aux part searches around the parent it serves, not around the
    # spot it was just pushed out of.  Without this the eviction path is
    # association-blind in exactly the way `_pull_to_parents` exists to undo,
    # and it showed as a worse tail -- p90 aux-to-parent distance rose from
    # 37 mm to 47 mm even as the median and the mean both improved.
    sx, sy = (bx, by) if origin is None else origin
    # A hole in the board is not free space, and a shield-can member's free
    # space is only what is under its can.  Without this the fallback search
    # is the one stage that can undo every keepout the rest of the flow
    # respected: it relocates a stranded part to the nearest gap regardless of
    # what is there, and on this board 219 parts go through it.
    blocked, required = K.keepout_boxes_for(
        st, i, getattr(st.ctx, "keepouts", ()))

    others_arr = np.asarray(others, dtype=np.int64)
    w_i = _move_weight(st, i)
    # A blocker is only worth evicting if it is genuinely cheaper and free to
    # move.  Locked parts are inputs, never victims.
    evictable = np.zeros(st.n, dtype=bool)
    if evict and _depth == 0:
        for j in others:
            evictable[j] = (not st.locked[j]) and _move_weight(st, j) < w_i

    def overlaps(tx, ty):
        """Indices of same-side parts this position would clash with, or None
        if the position is illegal for a reason no eviction can fix."""
        ax0 = x0[i] + (tx - bx)
        ay0 = y0[i] + (ty - by)
        ax1, ay1 = ax0 + w, ay0 + h
        if ax0 < u.x0 or ay0 < u.y0 or ax1 > u.x1 or ay1 > u.y1:
            return None
        for b in blocked:
            if (min(b.x1, ax1) - max(b.x0, ax0) > 0.0
                    and min(b.y1, ay1) - max(b.y0, ay0) > 0.0):
                return None
        for b in required:
            if (ax0 < b.x0 or ay0 < b.y0 or ax1 > b.x1 or ay1 > b.y1):
                return None
        dx = np.minimum(ox1, ax1) - np.maximum(ox0, ax0) + clearance
        dy = np.minimum(oy1, ay1) - np.maximum(oy0, ay0) + clearance
        return others_arr[(dx > 0.0) & (dy > 0.0)]

    def fits(tx, ty):
        hit = overlaps(tx, ty)
        return hit is not None and len(hit) == 0

    if origin is None and fits(bx, by):
        return True

    # An evicted blocker only has to step aside, so its move is estimated at
    # its own courtyard diagonal rather than at the distance `i` would travel.
    def evict_cost(hit):
        total = 0.0
        for j in hit:
            total += _move_weight(st, j) * math.hypot(st.cw[j], st.ch[j])
        return total

    # Leaving the part's functional-block region is charged like distance, so
    # the spiral prefers a slightly further position inside the block over a
    # nearer one outside it.  Without this the fallback search is the one stage
    # that can undo the whole floorplan -- it is the same blindness the keepout
    # boxes above and the parent-origin spiral were both added to fix, and 219
    # parts go through this path on this board.  A multiple of the region weight
    # rather than a new constant: one statement of how much a millimetre outside
    # a region costs, in the two places that spend it.
    region = getattr(st, "region_of", {}).get(i)

    def region_overhang(tx, ty):
        if region is None:
            return 0.0
        ax0 = x0[i] + (tx - bx)
        ay0 = y0[i] + (ty - by)
        return (max(region[0] - ax0, 0.0) + max(ax0 + w - region[2], 0.0)
                + max(region[1] - ay0, 0.0) + max(ay0 + h - region[3], 0.0))

    best = (float("inf"), None, ())
    r = step
    while r <= max_radius:
        n = max(8, int(2 * math.pi * r / step))
        for a in range(n):
            th = 2.0 * math.pi * a / n
            tx = sx + r * math.cos(th)
            ty = sy + r * math.sin(th)
            hit = overlaps(tx, ty)
            if hit is None:
                continue
            if len(hit) and not (evict and _depth == 0
                                 and bool(evictable[hit].all())):
                continue
            cost = (w_i * (r + region_w * region_overhang(tx, ty))
                    + (evict_cost(hit) if len(hit) else 0.0))
            if cost < best[0]:
                best = (cost, (tx, ty), tuple(int(j) for j in hit))
        # Stop as soon as the ring's own floor cost cannot beat what we hold:
        # every position at radius > r costs at least w_i * r to reach.
        # The ring floor is still `w_i * r`: the region term only ever adds,
        # so a position at radius > r cannot cost less than that.
        if best[1] is not None and w_i * (r + step) >= best[0]:
            break
        r += step

    if best[1] is None:
        return False

    tx, ty = best[1]
    st.x[i], st.y[i] = tx, ty
    parents = _parent_of(st)
    for j in best[2]:
        # Depth-limited: a victim may relocate but may not evict in turn, so
        # the worst case is one displacement per blocker, not a chain.
        pj = parents.get(int(j))
        home = None if pj is None else (float(st.x[pj]), float(st.y[pj]))
        if not _free_space_search(st, board, j, clearance, step=step,
                                  max_radius=max_radius, evict=False,
                                  _depth=_depth + 1, origin=home):
            # No spot near the parent: fall back to nearest-free, which is
            # still better than leaving it overlapping.
            _free_space_search(st, board, j, clearance, step=step,
                               max_radius=max_radius, evict=False,
                               _depth=_depth + 1)
    return True


def _pull_to_parents(st: K.PlacementState, board, clearance: float,
                     step: float = 0.4, max_radius: float = None) -> dict:
    """Move each aux component back towards the parent it serves.

    Legalisation, left to itself, is association-blind: it separates whatever
    overlaps along whatever axis, and the fallback free-space search relocates a
    stranded part to the nearest hole in the board regardless of what it is
    connected to.  On this design that undid the entire benefit of the
    aux-to-parent term -- global placement reached a median aux-to-parent pad
    distance of 2.72 mm with 37% of pairs inside 2 mm, and legalisation took it
    to 10.82 mm and 1%.

    So after the layout is legal, each aux component is offered the closest
    position to its parent's nearest supply pad that is still legal.  Smallest
    parts move first, because they are the ones that fit in the gaps left over,
    and each move is accepted only if it is both legal and an improvement --
    so this can only reduce the distance, never break legality.

    ``max_radius`` defaults to the board's own diagonal, not a fixed 25 mm.
    25 mm was fine for the monolithic board's ordinary overlap jitter, but on
    the carrier build the free-space fallback that resolves overlap can evict
    a *parent* -- not its aux -- clear across the board: U28 moved from
    (73.2, 55.7) to (32.8, 6.2) resolving overlap during legalisation, a
    73 mm jump, while its own decoupling group (C50 among them) stayed within
    2 mm of where it started. A 25 mm search radius can never reach a parent
    that moved further than that, and the aux was left stranded 90 mm away --
    worse for both routing and assembly than the tight cluster it fell out of.
    The search still exits at the *current* distance (``r >= cur``), so this
    costs extra search only for the pairs actually this far apart, not for
    the majority that already resolve in a few millimetres.
    """
    if max_radius is None:
        max_radius = math.hypot(board.width_mm, board.height_mm)
    n = len(getattr(st, "assoc_aux", ()))
    if n == 0:
        return {"moved": 0, "improved_mm": 0.0}

    before = {r: d for r, _p, d in K.association_distances(st)}

    # Roots first, then by size.  Size alone was wrong, and wrong in a way the
    # function's own return value had been reporting all along: it came back
    # with ``improved_mm: -854.36`` on the monolithic board -- a *net loss* of
    # 854 mm against a docstring promising it "can only reduce the distance".
    #
    # The cause is that a part can be both an aux and a parent.  U28 is a
    # regulator: aux to the load it feeds, parent to its own output bulk.
    # Ordered by size, its capacitors were pulled to it first and it was pulled
    # away afterwards, orphaning every one of them -- C50 and R6 never moved a
    # micron and still ended up 50 mm from their parent.  The per-move test
    # only ever asked whether the moved part got closer to *its* parent, so
    # nothing in the loop could see the damage.
    #
    # Depth in the association forest fixes the ordering; ``_child_cost`` below
    # fixes the acceptance test, because ordering alone still leaves the case
    # where a parent's best position is worse for its children than for itself.
    parents = _parent_of(st)
    children: dict = {}
    for a, pj in parents.items():
        children.setdefault(pj, []).append(a)

    def depth(i, _seen=None):
        _seen = _seen or set()
        d = 0
        while i in parents and i not in _seen:
            _seen.add(i)
            i = parents[i]
            d += 1
        return d

    order = sorted(range(n),
                   key=lambda k: (depth(int(st.assoc_aux[k])),
                                  st.cw[st.assoc_aux[k]]
                                  * st.ch[st.assoc_aux[k]]))

    def child_cost(i, tx, ty):
        """How much moving ``i`` to (tx, ty) costs the children it carries."""
        kids = children.get(i)
        if not kids:
            return 0.0
        was = sum(math.hypot(st.x[c] - st.x[i], st.y[c] - st.y[i])
                  for c in kids)
        now = sum(math.hypot(st.x[c] - tx, st.y[c] - ty) for c in kids)
        return now - was

    moved = 0

    for k in order:
        i = int(st.assoc_aux[k])
        if st.locked[i]:
            continue
        ca, sa, mirror = st._rot_terms()
        j = int(st.assoc_parent[k])
        pads = st.assoc_parent_pads[k]
        plx = pads[:, 0]
        ply = pads[:, 1] * mirror[j]
        px = st.x[j] + plx * ca[j] - ply * sa[j]
        py = st.y[j] + plx * sa[j] + ply * ca[j]

        # the aux pad's offset from its own footprint origin
        alx = st.assoc_aux_local[k, 0]
        aly = st.assoc_aux_local[k, 1] * mirror[i]
        adx = alx * ca[i] - aly * sa[i]
        ady = alx * sa[i] + aly * ca[i]

        cur = math.hypot(st.x[i] + adx - px[0], st.y[i] + ady - py[0])
        cur = min(math.hypot(st.x[i] + adx - px[t], st.y[i] + ady - py[t])
                  for t in range(len(px)))
        best = None
        x0, y0 = st.x[i], st.y[i]

        for t in range(len(px)):
            r = step
            while r <= max_radius:
                m = max(8, int(2 * math.pi * r / step))
                for a in range(m):
                    th = 2.0 * math.pi * a / m
                    # place the aux *pad* at radius r from the parent pad
                    tx = px[t] + r * math.cos(th) - adx
                    ty = py[t] + r * math.sin(th) - ady
                    if r >= cur:
                        break
                    st.x[i], st.y[i] = tx, ty
                    if not _overlaps_any(st, i, clearance) and \
                            _inside(st, board, i):
                        if best is None or r < best[0]:
                            best = (r, tx, ty)
                        break
                if best is not None or r >= cur:
                    break
                r += step
            st.x[i], st.y[i] = x0, y0
            if best is not None:
                break

        if best is not None:
            gain = cur - best[0]
            gain -= child_cost(i, best[1], best[2])
            if gain > 1e-6:
                st.x[i], st.y[i] = best[1], best[2]
                moved += 1

    after = {r: d for r, _p, d in K.association_distances(st)}
    gained = sum(before[r] - after[r] for r in before if r in after)
    return {"moved": moved, "improved_mm": round(gained, 2)}


def _repair_constraints(st: K.PlacementState, board, clearance: float,
                        step: float = 0.3, max_radius: float = 12.0) -> dict:
    """Nudge parts back onto the declared constraints legalisation broke.

    Legalisation is constraint-blind by construction: it separates whatever
    overlaps and knows nothing about what the design asked for. That shows up
    the same way every time -- the placer satisfies a constraint and
    legalisation undoes it:

      * aux-to-parent distance: 2.72 mm at global placement, 10.82 mm after
        legalisation (addressed by :func:`_pull_to_parents`);
      * "between": 4.83 mm off the line at global placement, 11.07 mm after.

    So this is the general version of the same repair. For every movable part
    named by a ``between`` or ``matched`` constraint, search locally for a
    position that lowers that part's own contribution to those costs while
    keeping the layout legal. Strictly improving and legality-preserving, so it
    cannot make either worse; smallest parts first, because they are the ones
    that fit in whatever gaps are left.

    It does not touch ``_pull_to_parents``: that one works, and rewriting it to
    be general regressed several pairs badly enough to be reverted.
    """
    def cost_for(i):
        """This part's contribution to the constraints that name it."""
        total = 0.0
        for k, ia, ib, bias in getattr(st, "between", ()):
            if i in (k, ia, ib):
                total += _between_one(st, k, ia, ib, bias)
        for entries in getattr(st, "matched_sets", ()):
            if any(i in (e[0], e[1]) for e in entries):
                ds = [K._matched_one(st, e)[0] for e in entries]
                floor = min(ds)
                total += sum((d - floor) ** 2 for d in ds)
        return total

    involved = set()
    for k, ia, ib, _b in getattr(st, "between", ()):
        involved.update((k, ia, ib))
    for entries in getattr(st, "matched_sets", ()):
        for e in entries:
            involved.update((e[0], e[1]))
    movable = sorted((i for i in involved if not st.locked[i]),
                     key=lambda i: st.cw[i] * st.ch[i])
    if not movable:
        return {"moved": 0, "improved": 0.0}

    before = sum(cost_for(i) for i in movable)
    moved = 0
    for i in movable:
        cur = cost_for(i)
        if cur <= 1e-9:
            continue
        x0, y0 = st.x[i], st.y[i]
        best = None
        r = step
        while r <= max_radius:
            n = max(8, int(2 * math.pi * r / step))
            for a in range(n):
                th = 2.0 * math.pi * a / n
                st.x[i] = x0 + r * math.cos(th)
                st.y[i] = y0 + r * math.sin(th)
                if _overlaps_any(st, i, clearance) or not _inside(
                        st, board, i):
                    continue
                v = cost_for(i)
                if v < cur - 1e-9 and (best is None or v < best[0]):
                    best = (v, st.x[i], st.y[i])
            st.x[i], st.y[i] = x0, y0
            if best is not None:
                break
            r += step
        if best is not None:
            st.x[i], st.y[i] = best[1], best[2]
            moved += 1

    after = sum(cost_for(i) for i in movable)
    return {"moved": moved, "improved": round(before - after, 3)}


def _between_one(st, k, ia, ib, bias) -> float:
    """Distance from part ``k`` to the segment joining ``ia`` and ``ib``."""
    x0, y0, x1, y1 = st.courtyard_boxes()
    cx = 0.5 * (x0 + x1)
    cy = 0.5 * (y0 + y1)
    ax, ay, bx, by = cx[ia], cy[ia], cx[ib], cy[ib]
    vx, vy = bx - ax, by - ay
    L2 = vx * vx + vy * vy
    t = 0.0 if L2 < 1e-12 else (((cx[k] - ax) * vx + (cy[k] - ay) * vy) / L2)
    lo, hi = min(bias, 0.5), max(bias, 0.5)
    t = min(max(t, lo), hi) if hi > lo else bias
    return math.hypot(ax + t * vx - cx[k], ay + t * vy - cy[k])


def _inside(st: K.PlacementState, board, i: int) -> bool:
    """Is component ``i`` in a position the board and its keepouts allow?

    Keepouts are checked here as well as the outline because the two callers
    -- the aux-to-parent pull and the relocation loop -- both offer a
    component a *new* position, and both would otherwise happily park it on a
    mounting hole while satisfying everything they do check.
    """
    x0, y0, x1, y1 = st.courtyard_boxes()
    u = board.usable
    if not (x0[i] >= u.x0 - 1e-9 and y0[i] >= u.y0 - 1e-9
            and x1[i] <= u.x1 + 1e-9 and y1[i] <= u.y1 + 1e-9):
        return False
    blocked, required = K.keepout_boxes_for(
        st, i, getattr(st.ctx, "keepouts", ()))
    for b in blocked:
        if (min(b.x1, x1[i]) - max(b.x0, x0[i]) > 0.0
                and min(b.y1, y1[i]) - max(b.y0, y0[i]) > 0.0):
            return False
    for b in required:
        if (x0[i] < b.x0 - 1e-9 or y0[i] < b.y0 - 1e-9
                or x1[i] > b.x1 + 1e-9 or y1[i] > b.y1 + 1e-9):
            return False
    return True


def legalize(ctx, layout: Layout, clearance: float = DEFAULT_CLEARANCE_MM,
             rounds: int = 400, grid: float = GRID_MM,
             weights: K.Weights = None, pull_to_parents: bool = True) -> Layout:
    """Legalise a placement in place.  Returns the same ``layout``.

    Reports, in ``layout.provenance["legalize"]``:
    ``rounds`` used, how many components needed the fallback search, and any
    that remain overlapping -- which is a failure to state, not to hide.
    """
    board = ctx.board
    st = K.PlacementState(ctx, layout)
    before = K.evaluate(st, board, weights=weights)

    axes = relative_axes(st, clearance)
    used, leftover, constraint_moves = _resolve(
        st, board, clearance, rounds, axes,
        weights=weights or K.Weights())

    rescued = []
    failed = []
    if leftover:
        # deal with the worst offenders first: a component overlapping many
        # others is usually the one in the wrong place
        counts: dict = {}
        for j, i, _dx, _dy in leftover:
            counts[i] = counts.get(i, 0) + 1
            counts[j] = counts.get(j, 0) + 1
        for i in sorted(counts, key=lambda k: -counts[k]):
            if st.locked[i]:
                continue
            if _overlaps_any(st, i, clearance):
                if _free_space_search(st, board, i, clearance):
                    rescued.append(st.refs[i])
                else:
                    failed.append(st.refs[i])

    grid_reverts = []
    pull = {"moved": 0, "improved_mm": 0.0}
    if pull_to_parents:
        pull = _pull_to_parents(st, board, clearance)
    repair = _repair_constraints(st, board, clearance)

    if grid:
        # Locked placements are inputs, not outputs.  Snapping them too moved a
        # board-edge connector by up to half a grid step, which was enough to
        # push its courtyard outside the outline it had been anchored flush
        # against -- 1.19 mm2 of "outside board" area appearing in a run where
        # nothing had actually been placed badly.
        free = ~st.locked
        before_x, before_y = st.x.copy(), st.y.copy()
        st.x = np.where(free, np.round(st.x / grid) * grid, st.x)
        st.y = np.where(free, np.round(st.y / grid) * grid, st.y)
        _contain(st, board, free)

        # Snapping happens after the clearance loop, so it can push a pair back
        # inside the clearance band it had just cleared -- half a grid step per
        # part, which at 0.05 mm is enough to matter against a 0.1 mm band. The
        # refinement stage found 0.248 mm2 of clearance-band overlap across 29
        # components arriving from here. Any part whose snap costs clearance
        # keeps its unsnapped position: an off-grid coordinate is a cosmetic
        # blemish, a clearance violation is a fabrication problem.
        reverted = []
        for i in np.nonzero(free)[0]:
            i = int(i)
            if _overlaps_any(st, i, clearance):
                st.x[i], st.y[i] = before_x[i], before_y[i]
                reverted.append(st.refs[i])
        if reverted:
            grid_reverts.extend(reverted)

    st.store(layout)
    layout.stage = "legal"
    after = K.evaluate(st, board, weights=weights)
    layout.metrics = after
    layout.provenance["legalize"] = {
        "rounds_used": used,
        "constraint_moves": constraint_moves,
        "pulled_to_parents": pull,
        "constraint_repair": repair,
        "grid_snap_reverted": sorted(set(grid_reverts)),
        "clearance_mm": clearance,
        "grid_mm": grid,
        "rescued": rescued,
        "still_overlapping": sorted(set(failed)),
        "overlap_before_mm2": round(before["overlap_mm2"], 3),
        "overlap_after_mm2": round(after["overlap_mm2"], 3),
        # Mechanical keepouts, when the context declares any. Locked parts
        # included: this is the number that has to reach zero before the board
        # is emitted, and a locked connector on a mounting hole counts.
        "keepout_mm2": round(K.keepout_area(
            st, getattr(ctx, "keepouts", ()), include_locked=True), 3),
        "hpwl_before_mm": round(before["hpwl_mm"], 2),
        "hpwl_after_mm": round(after["hpwl_mm"], 2),
        "hpwl_growth_pct": round(
            100.0 * (after["hpwl_mm"] / max(before["hpwl_mm"], 1e-9) - 1.0), 2),
        "net_separation_before": round(before["net_separation"], 3),
        "net_separation_after": round(after["net_separation"], 3),
    }
    return layout


def _overlaps_any(st: K.PlacementState, i: int, clearance: float) -> bool:
    x0, y0, x1, y1 = st.courtyard_boxes()
    same = (st.side == st.side[i])
    same[i] = False
    dx = np.minimum(x1, x1[i]) - np.maximum(x0, x0[i]) + clearance
    dy = np.minimum(y1, y1[i]) - np.maximum(y0, y0[i]) + clearance
    return bool(np.any(same & (dx > 0.0) & (dy > 0.0)))
