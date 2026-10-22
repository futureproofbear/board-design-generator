"""Negotiated-congestion routing (PathFinder) over :mod:`bdgen.layout.route`.

Why this exists, and why the router's own header argued against it
------------------------------------------------------------------

:mod:`bdgen.layout.route` chose Lee/A* with local rip-up and said why:

    "A negotiated-congestion router (PathFinder; McMurchie & Ebeling, FPGA'95)
    is the better algorithm for a congested board, but it needs many global
    iterations over all nets to converge and its intermediate states are
    illegal, so a run that is stopped early reports nothing usable.  Lee's
    scheme degrades gracefully instead: whatever it has routed at any moment
    is legal."

Every word of that is true and it was the right call *then*: the alternative
to a partial legal answer was no answer.  It is the wrong call now, because
the greedy router has converged on 59% and the alternative to a partial legal
answer is a better legal answer.  This module keeps the graceful-degradation
property anyway -- see "Nothing here can make the board worse" below.

What the gap actually is
------------------------

Measured, before writing any of this.  Take the 145 nets a full greedy run
fails and route each one **alone** on a grid carrying no other net's copper:

    routes alone : 124  (85.5%)   -> lost a race for shared territory
    fails alone  :  21  (14.5%)   -> no path exists on this grid at all

So six sevenths of the gap is contention, not geometry.  That matters because
the router's header attributes the gap primarily to the grid being unable to
represent the 0.08 mm band between two BGA escape vias, and names that "the
single biggest reason nets fail here".  It is a real limit -- the 21 are
concentrated exactly where it predicts, 11 on the DDR4 FBGA-96 and the rest on
U15, the RJ45 and two 0.5 mm-pitch parts -- but it caps out at about six
points of completion.

**This module does not work on this board, and the reason is that the sentence
above is not enough.**  The measurement is sound; the inference from it was
not.  "Contention" was read as contention for *trace cells*, which is what
PathFinder negotiates, and the contended resource here is the **via site**:

    via keepouts, 1364 through vias, overlaps counted once   206 312 cells
      as a share of the whole four-layer grid                     20.0%
    every component courtyard, all 436 parts                   17 769 cells
      as a share of one layer                                       6.9%

Every via here is a *through* via, so one layer change blocks a 7x7 square on
every signal layer -- and the isolation experiment above cannot see that,
because a net routed alone may put its vias anywhere.  Measured, with keepouts
correctly modelled: over-used cells oscillate between 19 000 and 25 000 across
30 iterations and 48 minutes with no downward trend, against 7504 -> 8 in ten
iterations when they were ignored.  Ignoring them is also what produced a
59.38% -> 76.19% "result" on a board carrying 201 shorting items.

So this stays, off, as a correct implementation of the wrong negotiation.
Reviving it means negotiating via *sites* rather than cells, or making the
vias blind/buried so a layer change stops costing all four layers.  What did
work, from the same measurement, was simply giving the board a fifth signal
layer: 59.38% -> 63.59% (D-050).

How PathFinder resolves what rip-up cannot
------------------------------------------

Greedy rip-up asks "who is in my way, and are they less important than me?"
It cannot resolve a mutual deadlock between two nets of equal rank, because
whichever is ripped simply displaces the other on the retry.

PathFinder asks a different question.  It lets nets *share* cells, then makes
sharing progressively expensive until they stop wanting to:

* ``present`` cost rises with how many nets are on a cell **right now**.  It
  makes a net prefer an empty detour over a crowded straight line within the
  current iteration.
* ``history`` cost accumulates over iterations for cells that have *ever* been
  over-used.  This is the part that breaks deadlocks: a cell two nets keep
  fighting over gets permanently expensive, so eventually one of them stops
  bidding and finds the detour it would never have looked for.

History is what makes the difference, and it is why the outer loop cannot be
replaced by "run the greedy router a few more times" -- D-030 measured exactly
that and completion went 61.1% -> 58.0%.  Repetition without memory just
re-runs the same fight.

Nothing here can make the board worse
-------------------------------------

:func:`route_negotiated` runs the ordinary greedy router first and keeps its
result.  The negotiation then runs, and its output is accepted **only** if it
is both legal (no cell used by two nets) and better.  A negotiation that fails
to converge, times out, or converges to something worse returns the greedy
board unchanged, and says so in the notes.  A failed experiment costs runtime
and nothing else.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np

from bdgen.layout import route as R


#: How much a cell's history cost grows each iteration it is over-used.
#:
#: McMurchie & Ebeling increment history by a constant per over-used node per
#: iteration.  The constant matters less than the fact that it accumulates:
#: what breaks a deadlock is that the contested cell keeps getting worse while
#: uncontested alternatives do not.
HISTORY_STEP = 0.6

#: Present-cost multiplier: ``PRESENT_BASE * PRESENT_GROWTH ** iteration``.
#: Starts low so the first iterations explore freely and only later insist on
#: legality -- the standard schedule.  Too aggressive too early and the router
#: commits to bad detours before the history term has learned anything.
#:
#: Computed rather than tabulated, and the first version was a fixed tuple of
#: eight values.  Measured: over-used cells fell 7504 -> 1883 -> 1255 -> 518 ->
#: 233 -> 73 -> 25 -> 13 across those eight and the run then stopped, holding
#: 298 of 357 nets against the greedy router's 212.  It had done 99.8% of the
#: convergence and was discarded for want of a ninth entry in a tuple.
PRESENT_BASE = 0.5
PRESENT_GROWTH = 2.0
#: Past this the present cost stops growing: it is already far above any
#: detour the A* would refuse, and letting it run to 2**30 only risks the
#: float swamping the distance term that decides *which* detour.
PRESENT_MAX = 512.0

#: Cost of entering a cell one other net already occupies, before scaling.
#: In units of a straight grid step, so 1.0 means "sharing costs as much as an
#: extra millimetre-ish of detour" at the start and far more later.
SHARE_BASE = 1.0

#: Stop after this many iterations whose over-used count spans no more than
#: ``STALL_TOLERANCE``.  See the stall check in :func:`route_negotiated`.
STALL_ITERS = 4
STALL_TOLERANCE = 1


@dataclass
class NegotiationResult:
    """What the negotiation managed, and whether it is usable."""
    accepted: bool = False
    legal: bool = False
    iterations: int = 0
    completion: float = 0.0
    baseline_completion: float = 0.0
    overused_cells: int = 0
    notes: list = field(default_factory=list)
    per_iteration: list = field(default_factory=list)


def _cells_index(nr, nl: int, ny: int, nx: int, via_margin: int):
    """Every cell a net's route makes unavailable to other nets.

    Its trace cells, **and the via keepout around each of its vias on every
    layer**.  The second half is not an optimisation, it is the difference
    between negotiating the real board and an imaginary one.

    ``RouteGrid.viak`` is only written by :meth:`RouteGrid.commit`, which the
    negotiation never calls, so a negotiated via left no keepout and other nets
    routed straight through where it would sit.  The negotiation reported 298
    of 357 nets placed; when the paths were verified against the real grid,
    essentially all of them conflicted, because a through via blocks a 7x7 cell
    square on all four layers and 1400 of them had gone unmodelled.
    """
    ls = np.fromiter((c[0] for c in nr.cells), np.intp, len(nr.cells))
    ys = np.fromiter((c[1] for c in nr.cells), np.intp, len(nr.cells))
    xs = np.fromiter((c[2] for c in nr.cells), np.intp, len(nr.cells))
    if not nr.vias:
        return ls, ys, xs

    # Vectorised because the loop version was not merely slow, it was
    # unusable: a 7x7 square on 4 layers is 196 cells per via, and a Python
    # triple loop over them across every net of every iteration did not finish
    # a single board in ten minutes.
    m = via_margin
    vy = np.fromiter((v[0] for v in nr.vias), np.intp, len(nr.vias))
    vx = np.fromiter((v[1] for v in nr.vias), np.intp, len(nr.vias))
    off = np.arange(-m, m + 1, dtype=np.intp)
    dy, dx = np.meshgrid(off, off, indexing="ij")
    yy = (vy[:, None, None] + dy[None, :, :]).ravel()
    xx = (vx[:, None, None] + dx[None, :, :]).ravel()
    keep = (yy >= 0) & (yy < ny) & (xx >= 0) & (xx < nx)
    yy, xx = yy[keep], xx[keep]
    lv = np.repeat(np.arange(nl, dtype=np.intp), yy.size)
    yv = np.tile(yy, nl)
    xv = np.tile(xx, nl)
    return (np.concatenate((ls, lv)), np.concatenate((ys, yv)),
            np.concatenate((xs, xv)))


def route_negotiated(ctx, layout, stack, *, stackup_kw: dict = None,
                     iterations: int = 30, verbose: bool = False,
                     time_budget_s: float = None, **route_kw):
    """Greedy route, then try to beat it by negotiation.  Never regresses.

    Returns ``(RouteResult, NegotiationResult)``.  The ``RouteResult`` is the
    greedy one unless the negotiation produced something both legal and
    better, so a caller that ignores the second value still gets a board at
    least as good as today's.
    """
    t0 = time.time()
    notes = []

    base = R.route(ctx, layout, stack, **route_kw)
    neg = NegotiationResult(baseline_completion=base.completion)
    notes.append("greedy baseline %.2f%% (%d/%d nets)"
                 % (100 * base.completion, len(base.routed_nets),
                    len(base.routed_nets) + len(base.failed_nets)))
    if verbose:
        print(notes[-1], flush=True)

    # A grid carrying obstacles and fanout but no routed copper: the
    # negotiation manages its own occupancy and must not inherit the greedy
    # run's committed traces, or it starts inside the answer it is trying to
    # beat.
    grid = R.RouteGrid(ctx, layout, stack, **(stackup_kw or {}))

    # The fanout has to be planned onto this grid too, and for the same reason
    # `route` plans it before the first search: it reserves escape sites on the
    # BGA lattice, and a via site the negotiation has already given to a trace
    # is a site the escape cannot have.  Without this the negotiation would be
    # solving a different, easier-looking problem than the baseline it is
    # compared against, and every BGA net would negotiate an escape the real
    # board does not offer.
    rank0 = R._rank_map(ctx)
    fanout = route_kw.get("fanout")
    if fanout is not None and fanout is not False:
        from bdgen.layout import fanout as fanout_mod
        opts = (fanout_mod.FanoutOptions() if fanout is True else fanout)
        fanout_mod.plan(grid, ctx, layout, opts, rank=rank0)

    cost = route_kw.get("cost")
    window_mm = route_kw.get("window_mm", 10.0)
    window_scale = route_kw.get("window_scale", (1.0, 4.0))
    max_exp = route_kw.get("max_expansions", 250000)

    rank = rank0
    order = R._order_nets(ctx, grid, rank)
    shape = grid.occ.shape

    # Three arrays over the grid, maintained incrementally.
    #
    # The first version rebuilt the congestion array from dictionaries once per
    # net.  At 4 x 578 x 605 float64 that is 11 MB allocated and filled 357
    # times per iteration, which dominated everything else the router does.
    # Occupancy changes by one path at a time, so it is updated by one path at
    # a time: O(path) per net instead of O(grid).
    nl, ny, nx = shape
    via_margin = grid.via_margin
    hist = np.zeros(shape, dtype=np.float64)      # accumulates across iterations
    count = np.zeros(shape, dtype=np.int32)       # nets on each cell right now
    cong = np.zeros(shape, dtype=np.float64)      # what the A* is handed

    routes: dict = {name: None for name in order}
    idx: dict = {}                                # name -> its cell indices
    best = None

    def _add(name, nr, unit):
        ls, ys, xs = _cells_index(nr, nl, ny, nx, via_margin)
        idx[name] = (ls, ys, xs)
        np.add.at(count, (ls, ys, xs), 1)
        np.add.at(cong, (ls, ys, xs), unit)

    def _remove(name, unit):
        got = idx.pop(name, None)
        if got is None:
            return
        ls, ys, xs = got
        np.add.at(count, (ls, ys, xs), -1)
        np.add.at(cong, (ls, ys, xs), -unit)

    for it in range(iterations):
        present = min(PRESENT_BASE * PRESENT_GROWTH ** it, PRESENT_MAX)
        unit = SHARE_BASE * present
        # `present` changed, so the whole array is rebuilt exactly once here.
        cong = hist + unit * count

        over = count > 1
        n_over = int(over.sum())
        if it == 0:
            todo = list(order)
        else:
            # Only re-route what is in trouble.  After the first pass most nets
            # sit on cells nobody else wants, and re-routing them costs a full
            # A* to arrive at the same path.  This is the standard PathFinder
            # optimisation and it is the difference between minutes and hours.
            dirty = set()
            for name, (ls, ys, xs) in idx.items():
                if over[ls, ys, xs].any():
                    dirty.add(name)
            todo = [n for n in order if n in dirty or routes.get(n) is None]

        for name in todo:
            pads = ctx.net_pads.get(name)
            if not pads:
                continue
            if routes.get(name) is not None:
                _remove(name, unit)
                routes[name] = None
            nr, _why = R.route_net(grid, name, pads, cost=cost,
                                   window_mm=window_mm,
                                   window_scale=window_scale,
                                   max_expansions=max_exp, cong=cong)
            routes[name] = nr
            if nr is not None:
                _add(name, nr, unit)

        n_over = int((count > 1).sum())
        done = sum(1 for v in routes.values() if v is not None)
        comp = done / max(len(order), 1)
        row = {"iteration": it, "present": present, "routed": done,
               "completion": round(comp, 4), "overused": n_over,
               "rerouted": len(todo), "secs": round(time.time() - t0)}
        neg.per_iteration.append(row)
        if verbose:
            print("  iter %d present %4.1f  rerouted %3d  routed %3d  "
                  "overused %5d  (%ds)"
                  % (it, present, len(todo), done, n_over, row["secs"]),
                  flush=True)

        if n_over == 0:
            neg.legal = True
            best = dict(routes)
            notes.append("converged legal at iteration %d, %.2f%% placed"
                         % (it, 100 * comp))
            break

        hist[count > 1] += HISTORY_STEP

        # Stop when it has stopped learning.  Measured on this board: over-used
        # cells fall 7504 -> 8 in ten iterations and then sit at 7-8 for twenty
        # more, re-routing the same 63 nets round the same contested cells.
        # Those twenty iterations cost 170 s and changed one cell.
        recent = [r["overused"] for r in neg.per_iteration[-STALL_ITERS:]]
        if (len(recent) == STALL_ITERS
                and max(recent) - min(recent) <= STALL_TOLERANCE):
            notes.append("stalled at %d over-used cell(s) after %d iterations"
                         % (n_over, it + 1))
            break

        if time_budget_s and time.time() - t0 > time_budget_s:
            notes.append("time budget %.0fs exhausted at iteration %d"
                         % (time_budget_s, it))
            break

    # Legalise by abandonment.
    #
    # The first version accepted the negotiation only if it converged to zero
    # over-used cells, and on this board it converges to seven -- so a solution
    # holding 298 of 357 nets against the greedy router's 212 was discarded
    # whole because seven cells out of 1.4 million had two nets on them.
    #
    # PathFinder's own answer is that a net which cannot be legalised is
    # unroutable, not that the solution is void.  Dropping the least critical
    # net on each contested cell converts an illegal 298 into a legal
    # slightly-fewer, and a legal slightly-fewer is a board.
    if best is None:
        dropped = []
        guard = 0
        while True:
            over = np.argwhere(count > 1)
            if not len(over) or guard > 500:
                break
            guard += 1
            L, y, x = (int(v) for v in over[0])
            here = [n for n, (ls, ys, xs) in idx.items()
                    if ((ls == L) & (ys == y) & (xs == x)).any()]
            if not here:
                count[L, y, x] = 0          # nothing claims it; cannot happen
                continue
            # least critical first, and among equals the longest path, because
            # a long path is the one blocking the most other cells.
            victim = max(here, key=lambda n: (rank.get(n, 0),
                                              len(idx[n][0])))
            _remove(victim, unit)
            routes[victim] = None
            dropped.append(victim)
        if dropped:
            neg.legal = int((count > 1).sum()) == 0
            best = dict(routes)
            placed_now = sum(1 for v in best.values() if v is not None)
            notes.append(
                "legalised by dropping %d net(s) from contested cells: "
                "%d placed, %d over-used cell(s) left"
                % (len(dropped), placed_now, int((count > 1).sum())))
            if not neg.legal:
                notes.append("still illegal after abandonment; discarding")
                best = None

    neg.iterations = len(neg.per_iteration)
    neg.overused_cells = 0 if best else int((count > 1).sum())

    if best is None:
        notes.append("no legal iteration; keeping the greedy result")
        neg.notes = notes
        return base, neg

    placed = sum(1 for v in best.values() if v is not None)
    notes.append("negotiation placed %d/%d nets legally" % (placed, len(order)))

    # Re-run the ordinary router with the negotiated paths handed to it, so
    # every piece of emission -- geometry, stitch vias, via-in-pad accounting,
    # the fanout merge -- goes through the code that emits every other board
    # here.  It also gets to route greedily, rip-up included, whatever the
    # negotiation could not place, which is why the hybrid can beat both.
    final = R.route(ctx, layout, stack, preroute=best, **route_kw)
    notes.append("hybrid: negotiated %d net(s), greedy filled the rest -> "
                 "%.2f%% (greedy alone %.2f%%)"
                 % (sum(1 for v in best.values() if v is not None),
                    100 * final.completion, 100 * base.completion))

    if final.completion <= base.completion:
        notes.append("not better after emission; keeping greedy")
        neg.notes = notes
        return base, neg

    neg.accepted = True
    neg.completion = final.completion
    neg.notes = notes
    final.notes.extend(notes)
    return final, neg
