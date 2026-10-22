"""Fitted constants, and the conditions that made them true.

`spread0 = 0.0005` is the one number in the global placer chosen by fitting
rather than derivation. Its justification sits in a docstring in `analytic.py`:
a six-row sweep, ending with the row for 0.0005 marked as the winner on
legalised HPWL.

That sweep no longer reproduces. At today's part count and net weights,
`spread0 = 0.08` gives *lower* HPWL and *higher* net separation than 0.0005 --
better on both axes, where the recorded table says it should be worse on one.
Nothing was wrong with the original measurement. What was missing is that a
fitted constant is only valid under the conditions it was fitted under, those
conditions changed, and no part of the system noticed or could have.

This module fixes the class of problem rather than the constant:

1. **Prefer derivation.** A constant that can be computed from the design does
   not go stale. :func:`derive_spread` is the attempt for this one.
2. **Where a fit is unavoidable, record it as data** -- value, date, and a
   fingerprint of the conditions -- not as prose. :class:`Calibration`.
3. **Compare the current conditions against the recorded ones**, and say so when
   they have drifted. ``layout.calibration_stale``.

That is the same discipline this framework already applies to parts. Every part
carries ``pin_source`` and ``provisional_pins``; a part whose pins were guessed
says so, and a rule can find it. A tuned constant carried nothing, so a constant
fitted to a different board looked exactly like one fitted to this one.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field


@dataclass
class Calibration:
    """A constant that was fitted, with the conditions it was fitted under."""
    name: str
    value: float
    fitted_on: str
    conditions: dict = field(default_factory=dict)
    sweep: list = field(default_factory=list)
    scored_on: str = ""
    note: str = ""

    def as_dict(self) -> dict:
        return {"name": self.name, "value": self.value,
                "fitted_on": self.fitted_on, "conditions": self.conditions,
                "sweep": self.sweep, "scored_on": self.scored_on,
                "note": self.note}


def weight_fingerprint() -> str:
    """A short hash over every net-weight decision the placer makes.

    Covers the default table *and* the derived-weight constants, because adding
    ``port_nets`` at weight 25 changes what the placer optimises just as surely
    as editing the table does -- and that is exactly what invalidated the
    ``spread0`` fit.
    """
    from bdgen.layout import cost as K
    payload = {
        "table": sorted(K.DEFAULT_NET_WEIGHTS.items()),
        "frequency_source": getattr(K, "FREQUENCY_SOURCE_WEIGHT", None),
        "port": getattr(K, "PORT_NET_WEIGHT", None),
        "port_max_nodes": getattr(K, "PORT_NET_MAX_NODES", None),
        "supply": getattr(K, "SUPPLY_NET_WEIGHT", None),
        "supply_applied": False,   # withdrawn; see pipeline
    }
    blob = json.dumps(payload, sort_keys=True, default=str).encode()
    return hashlib.sha1(blob).hexdigest()[:12]


def conditions_now(design, board) -> dict:
    """The conditions a fit would be valid under, as comparable data."""
    return {
        "parts": len(design.instances),
        "nets": len(design.nets),
        "board_mm2": round(board.width_mm * board.height_mm, 1),
        "weights": weight_fingerprint(),
    }


def drift(recorded: dict, current: dict, part_tolerance: float = 0.15,
          area_tolerance: float = 0.10) -> list:
    """What has changed since a fit, in words. Empty means the fit still holds.

    Parts and area get tolerances because a fit does not become worthless when
    one capacitor is added. The weight fingerprint gets none: a change there
    means the placer is optimising a different function, and a constant fitted
    to the old one is not approximately right, it is answering a different
    question.
    """
    out = []
    r_parts = recorded.get("parts")
    if r_parts:
        rel = abs(current.get("parts", 0) - r_parts) / float(r_parts)
        if rel > part_tolerance:
            out.append("part count %d -> %d, %.0f%% change"
                       % (r_parts, current.get("parts", 0), 100 * rel))
    r_area = recorded.get("board_mm2")
    if r_area:
        rel = abs(current.get("board_mm2", 0) - r_area) / float(r_area)
        if rel > area_tolerance:
            out.append("board area %.0f -> %.0f mm2, %.0f%% change"
                       % (r_area, current.get("board_mm2", 0), 100 * rel))
    if recorded.get("weights") and recorded["weights"] != current.get("weights"):
        out.append("net-weight model changed (%s -> %s), so the placer is "
                   "optimising a different function than the one this was "
                   "fitted against"
                   % (recorded["weights"], current.get("weights")))
    return out


def derive_spread(ctx) -> float:
    """A spread term computed from the board rather than fitted to it.

    The reasoning: the spread term exists to stop the analytic placer collapsing
    everything into a heap that legalisation then has to unpick. How much it is
    needed depends on how much room there is -- a board at 90% courtyard
    utilisation has nowhere to spread into and the term is wasted effort, while
    one at 30% collapses into a corner without it.

    So scale it by the room available. At this board's 53.6% utilisation this
    gives roughly 0.02, an order of magnitude above the fitted 0.0005 and in the
    region the current sweep prefers.

    **This is a hypothesis, not a result.** It is not wired into the Schedule,
    because replacing a measured constant with an unmeasured formula would be
    the same mistake in the other direction. Sweep it against the derivation
    before trusting either.
    """
    try:
        u = float(ctx.utilisation())
    except Exception:
        return 0.0005
    u = min(max(u, 0.05), 0.95)
    return round(0.05 * (1.0 - u) ** 2, 6)


#: The record for the one fitted constant in the placer.
#:
#: Re-swept 2026-08-30 at 431 parts / 374 nets on the 102x99 mm board, three
#: seeds per value, after `port_nets` and `frequency_source_nets` joined the
#: weight table (fingerprint baaf6692031e). Values are per-seed means:
#:
#:   spread0   hpwl   overlap  netsep  auxmed  errs  kinds
#:   0.0005   15462   0.0000   178.1    5.81   0.7   between:2
#:   0.008    15357   0.0000   147.1    5.84   1.3   proximity:4
#:   0.04     15850   0.0000   213.4    7.12   0.7   proximity:2
#:   0.08     15169   0.0000   199.5    6.07   1.3   between:1, proximity:3
#:   0.2      14625   0.0000   230.2    6.01   3.0   proximity:6, matched_distance:3
#:
#: This supersedes an earlier single-seed reading of this same question, which
#: reported "0.08 beats 0.0005 on both HPWL and net separation" and stopped
#: there. That comparison is still true -- but only of two of five columns.
#: The per-seed mean rule-violation count nearly doubles over the same step
#: (0.7 -> 1.3), and by 0.2 a `matched_distance` failure appears that neither
#: smaller value produces at all. The single-seed reading is exactly the
#: mistake this file exists to stop: a fit is only as good as what it was
#: scored on, and "scored on HPWL" hid the same trade the original sweep hid.
#:
#: No value here dominates on every column. 0.0005 and 0.04 tie for fewest
#: mean errors; 0.04 wins net separation by 20% and costs 2.5% on HPWL and
#: 23% on aux-to-parent distance (the decoupling-proximity term). That is a
#: real trade between routability and decoupling, not a bug, and it is left
#: to a person rather than resolved by picking whichever column sounds more
#: important this week. The value below is unchanged pending that call.
SPREAD0 = Calibration(
    name="spread0",
    value=0.0005,
    fitted_on="2026-08-30, 3-seed sweep",
    scored_on="hpwl_mm, overlap_mm2, net_separation, aux_median_mm, "
              "mean rule-violation count and kind, each a mean over 3 seeds",
    conditions={"parts": 431, "nets": 374, "board_mm2": 10098.0,
                "weights": "baaf6692031e"},
    sweep=[
        {"spread0": 0.0005, "hpwl": 15462, "overlap": 0.0, "netsep": 178.1,
         "auxmed": 5.81, "errs": 0.7, "kinds": {"between": 2}},
        {"spread0": 0.008, "hpwl": 15357, "overlap": 0.0, "netsep": 147.1,
         "auxmed": 5.84, "errs": 1.3, "kinds": {"proximity": 4}},
        {"spread0": 0.04, "hpwl": 15850, "overlap": 0.0, "netsep": 213.4,
         "auxmed": 7.12, "errs": 0.7, "kinds": {"proximity": 2}},
        {"spread0": 0.08, "hpwl": 15169, "overlap": 0.0, "netsep": 199.5,
         "auxmed": 6.07, "errs": 1.3, "kinds": {"between": 1, "proximity": 3}},
        {"spread0": 0.2, "hpwl": 14625, "overlap": 0.0, "netsep": 230.2,
         "auxmed": 6.01, "errs": 3.0,
         "kinds": {"proximity": 6, "matched_distance": 3}},
    ],
    note="No candidate dominates all five columns, so the default is left "
         "unchanged rather than picked by weighting the columns myself. "
         "0.0005 and 0.04 tie for fewest mean rule violations (0.7); 0.04 "
         "trades 2.5% worse HPWL and 23% worse aux-to-parent distance for "
         "20% better net separation. 0.08 and above cost errors faster than "
         "they buy wirelength: mean violations roughly double by 0.08 and "
         "triple by 0.2, where a `matched_distance` failure appears that is "
         "absent below it. If routability is the priority, 0.04 is the "
         "candidate; if decoupling proximity is, stay at 0.0005; either is a "
         "one-line change here once someone decides.")
