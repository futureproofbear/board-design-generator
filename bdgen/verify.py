"""Board acceptance: is this .kicad_pcb actually a board, or does it just say so?

Why this exists
---------------

Every false result this project has produced came through the same hole, and
it is a *tooling* hole rather than a reasoning one: a number was cheap to get
and did not mean what it said.

* ``RouteResult.completion`` counts nets the router **committed**, not nets it
  committed **legally**.  A run that committed 272 conflicting paths reported
  76.19% while the board carried 201 shorting items and 501 clearance
  violations.  Nothing in the flow disagreed with it.
* A DRC count is meaningless without knowing which violations are *expected*.
  This board has 71, and all 71 are three documented waivers from D-035 -- the
  end-launch SMA pads that must overhang the edge, and two through-hole
  footprint classes finer than the fabricator's stated minimum.  "71" and "71"
  look identical whether they are those waivers or seventy-one new shorts, and
  during development they were misread as new defects twice and as harmless
  once.
* ``kicad_pcb.drc`` defaults to ``--severity-error``, which silently hid 964
  warnings including 186 ``hole_to_hole`` and 10 co-located drills.

So this module answers one question -- *would a fabricator accept this, and is
it electrically complete* -- and answers it from the **board file**, never from
what produced the board file.

The three rules it enforces
---------------------------

1. **Completion is measured, not reported.**  Net connectivity comes from
   KiCad's own unconnected-item count on the emitted board.
2. **A waiver is a declaration, not a shrug.**  Each one names a type, a bound,
   and a reason.  Exceeding the bound is a failure; so is a violation of a type
   nobody declared.  Waivers shrink silently and grow loudly.
3. **Some classes are never waivable.**  A short is a short.  No declaration
   makes ``shorting_items`` acceptable, and attempting to waive one is itself
   reported.
"""
from __future__ import annotations

import collections
import json
import os
import re
from dataclasses import dataclass, field

#: Violation types that no waiver may cover, whatever the reason given.
#:
#: These are the classes that mean "this board is electrically wrong" rather
#: than "this board is at the edge of a process capability".  A fabricator can
#: agree to drill a 0.2 mm hole they would rather not; nobody can agree to two
#: nets touching.
NEVER_WAIVABLE = frozenset({
    "shorting_items", "clearance", "tracks_crossing", "via_dangling",
    "track_dangling", "zones_intersect", "footprint_symbol_mismatch",
    "duplicate_footprints", "missing_footprint", "extra_footprint",
    "net_conflict", "unresolved_variable",
})

#: Warning-severity types that still stop a board being built.
#:
#: ``kicad_pcb.drc`` defaults to ``--severity-error`` and every DRC number this
#: project quoted for a day came from that view.  It hides these, and they are
#: not cosmetic: ``hole_to_hole`` and ``holes_co_located`` are drills the
#: fabricator cannot make, and a dangling via or track is copper connected at
#: one end.  Judged separately from errors because they are not waived by
#: D-035 and were never counted, not because they matter less.
FAB_BLOCKING_WARNINGS = frozenset({
    "hole_to_hole", "holes_co_located", "via_dangling", "track_dangling",
    "isolated_copper", "starved_thermal", "copper_sliver",
})

#: Purely visual, and recorded so "not blocking" is a decision rather than an
#: omission.  Silk over copper is fixed in the fab's own DFM step.
COSMETIC_WARNINGS = frozenset({
    "silk_overlap", "silk_over_copper", "silk_edge_clearance",
    "text_height", "text_thickness",
})

#: KiCad stops listing a violation type after this many instances.  A count at
#: the cap is a lower bound, and reading one as a total is how "about 400 silk
#: overlaps" became a number this project repeated.
REPORT_CAP = 199

_REF = re.compile(r"\bof ([A-Z]+[0-9]+)\b")
#: KiCad writes a pad as ``Pad 4 [ANALOG_PG] of U27 on L1_TOP``, so the net
#: name is the bracketed field.
_NET = re.compile(r"\[([^\]]+)\]")


@dataclass
class Waiver:
    """One declared, bounded, justified deviation."""
    type: str
    max_count: int
    reason: str
    #: If given, every violation counted against this waiver must involve at
    #: least one of these references.  A waiver for "the SMA pads overhang the
    #: edge" must not silently absorb an edge violation somewhere else.
    refs: tuple = ()

    def matches(self, v: dict) -> bool:
        if v.get("type") != self.type:
            return False
        if not self.refs:
            return True
        seen = set()
        for item in v.get("items", ()):
            seen.update(_REF.findall(item.get("description", "")))
        return bool(seen & set(self.refs))


@dataclass
class Verdict:
    """What the board is, independent of what made it."""
    pcb: str = ""
    acceptable: bool = False
    unconnected: int = 0
    violations_error: int = 0
    violations_all: int = 0
    waived: dict = field(default_factory=dict)
    unwaived: dict = field(default_factory=dict)
    over_budget: dict = field(default_factory=dict)
    illegal_waivers: list = field(default_factory=list)
    fab_blocking: dict = field(default_factory=dict)
    cosmetic: dict = field(default_factory=dict)
    unclassified_warnings: dict = field(default_factory=dict)
    capped_types: list = field(default_factory=list)
    unconnected_by_net: dict = field(default_factory=dict)
    unconnected_at_cap: bool = False
    nets_without_copper: dict = field(default_factory=dict)
    #: outline / footprints / copper bounding boxes -- see :func:`frames`
    frames: dict = field(default_factory=dict)
    fab_blocking_by_net: dict = field(default_factory=dict)
    copper: dict = field(default_factory=dict)
    failures: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    def report(self) -> str:
        out = ["board: %s" % self.pcb,
               "  copper: %s" % (self.copper or "{}"),
               "  unconnected items: %d%s"
               % (self.unconnected,
                  "  [AT KiCad's CAP -- this is a lower bound, not a count]"
                  if self.unconnected_at_cap else ""),]
        if self.nets_without_copper:
            out.append("  nets with 2+ pads and NO copper (uncapped, from the "
                       "file): %d" % len(self.nets_without_copper))
            worst = sorted(self.nets_without_copper.items(),
                           key=lambda kv: -kv[1])[:6]
            out.append("      worst: " + ", ".join("%s (%d pads)" % kv
                                                   for kv in worst))
        if self.unconnected_by_net:
            top = sorted(self.unconnected_by_net.items(),
                         key=lambda kv: -kv[1])[:8]
            out.append("      by net: " + ", ".join("%s %d" % kv
                                                    for kv in top))
        out += [
               "  DRC errors: %d   all severities: %d"
               % (self.violations_error, self.violations_all)]
        if self.waived:
            out.append("  waived (within declared bounds):")
            for k, n in sorted(self.waived.items()):
                out.append("      %-26s %d" % (k, n))
        if self.over_budget:
            out.append("  OVER DECLARED BOUND:")
            for k, (n, lim) in sorted(self.over_budget.items()):
                out.append("      %-26s %d, declared max %d" % (k, n, lim))
        if self.unwaived:
            out.append("  UNWAIVED:")
            for k, n in sorted(self.unwaived.items()):
                out.append("      %-26s %d" % (k, n))
        if self.fab_blocking:
            out.append("  FAB-BLOCKING (warning severity, unwaived):")
            for k, n in sorted(self.fab_blocking.items()):
                out.append("      %-26s %d%s"
                           % (k, n, "  [AT REPORT CAP -- true count higher]"
                              if k in self.capped_types else ""))
                # Per net, because the total does not say what is wrong. A
                # split supply rail cut into fragments reports as
                # `isolated_copper`, and "isolated_copper 55" does not convey
                # "the expansion rail's plane is in 15 disconnected pieces,
                # each a separate node with the regulator feeding one".
                byn = self.fab_blocking_by_net.get(k) or {}
                if byn:
                    top = sorted(byn.items(), key=lambda kv: -kv[1])[:5]
                    out.append("          " + ", ".join("%s %d" % kv
                                                        for kv in top))
        if self.unclassified_warnings:
            out.append("  warnings this tool does not classify:")
            for k, n in sorted(self.unclassified_warnings.items()):
                out.append("      %-26s %d%s"
                           % (k, n, "  [AT REPORT CAP]"
                              if k in self.capped_types else ""))
        if self.cosmetic:
            out.append("  cosmetic: %s"
                       % ", ".join("%s %d%s" % (k, n, "+" if k in
                                                self.capped_types else "")
                                   for k, n in sorted(self.cosmetic.items())))
        for f in self.failures:
            out.append("  FAIL: %s" % f)
        out.append("  VERDICT: %s" % ("acceptable" if self.acceptable
                                      else "NOT acceptable"))
        return "\n".join(out)


def copper_census(pcb_path: str) -> dict:
    """Segments, vias, zones and filled polygons actually in the file.

    A board that reports a routing percentage and contains no segments is the
    failure D-035 found; counting the file is how that stops being possible.
    """
    from bdgen import sexpr
    node = sexpr.parse_one(open(pcb_path, encoding="utf-8").read())
    c = collections.Counter()
    for x in sexpr.walk(node):
        h = sexpr.head(x)
        if h in ("segment", "via", "zone", "filled_polygon", "footprint",
                 "arc"):
            c[h] += 1
    return dict(c)


def frames(pcb_path: str) -> dict:
    """Bounding boxes of the outline, the footprints and the copper.

    All three are written by the same emitter and must share one coordinate
    frame, so this is a cheap invariant with no false positives -- and it is
    the invariant that failed silently for the life of the project.
    ``agent.export`` built its placement dict straight from
    ``layout.placements`` instead of through ``pipeline.to_placement``, so it
    skipped the board-relative to page conversion: every placed footprint
    landed 25 mm off its own board (pads at 1.4..98.5 mm inside an Edge.Cuts
    of 25..127 mm) while the outline, the tracks and the pours all carried
    ``BOARD_ORIGIN_MM``.

    Nothing caught it, because each artefact was self-consistent.  The router
    was correct in its own frame; DRC was correct about the file it was given.
    The error lived only in the *relationship* between two of them, which is
    exactly what no single-artefact check can see -- so it surfaced as 199
    ``shorting_items`` and 313 ``clearance`` violations that read like router
    bugs and were chased as router bugs.  Fixing the frame took the same
    placement and the same copper from 981 DRC errors to 18.
    """
    from bdgen import sexpr
    node = sexpr.parse_one(open(pcb_path, encoding="utf-8").read())
    box = {"outline": [], "footprints": [], "copper": []}

    def add(key, x, y):
        box[key].append((float(x), float(y)))

    for x in sexpr.walk(node):
        h = sexpr.head(x)
        if h in ("gr_line", "gr_arc", "gr_rect"):
            lay = sexpr.child(x, "layer")
            if lay and str(lay[1]) == "Edge.Cuts":
                for tag in ("start", "end", "mid"):
                    c = sexpr.child(x, tag)
                    if c:
                        add("outline", c[1], c[2])
        elif h == "footprint":
            c = sexpr.child(x, "at")
            if c:
                add("footprints", c[1], c[2])
        elif h == "segment":
            for tag in ("start", "end"):
                c = sexpr.child(x, tag)
                if c:
                    add("copper", c[1], c[2])
        elif h == "via":
            c = sexpr.child(x, "at")
            if c:
                add("copper", c[1], c[2])

    out = {}
    for k, pts in box.items():
        if pts:
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            out[k] = (min(xs), max(xs), min(ys), max(ys))
    return out


def frame_failures(fr: dict, slack_mm: float = 2.0) -> list:
    """Frames that do not sit inside the outline, as human-readable failures.

    ``slack_mm`` allows the ordinary overhang of an edge-launch connector and
    a courtyard that touches the rim.  A frame error is 25 mm, so the margin
    between "tolerated" and "detected" is more than an order of magnitude --
    this is not a threshold that needs tuning.
    """
    out = []
    ol = fr.get("outline")
    if not ol:
        return ["board has no Edge.Cuts outline, so no frame can be checked"]
    ox0, ox1, oy0, oy1 = ol
    for key in ("footprints", "copper"):
        b = fr.get(key)
        if not b:
            continue
        x0, x1, y0, y1 = b
        if (x0 < ox0 - slack_mm or x1 > ox1 + slack_mm
                or y0 < oy0 - slack_mm or y1 > oy1 + slack_mm):
            out.append(
                "%s sit outside the board outline -- %s x %.1f..%.1f "
                "y %.1f..%.1f against Edge.Cuts x %.1f..%.1f y %.1f..%.1f. "
                "The emitter writes outline, footprints and copper in one "
                "frame, so a gap this size is a missing coordinate "
                "conversion, not a layout choice."
                % (key, key, x0, x1, y0, y1, ox0, ox1, oy0, oy1))
    return out


#: KiCad's cap on the ``unconnected_items`` section.
#:
#: Measured, and it took six boards to see: a 59.4% routed board, a 63.6% one,
#: a plane-vias-first one, and a board with **zero copper at all** every report
#: exactly 499, at both severities.  D-035 recorded 499 on the empty board too
#: and it was read as a count.  An unrouted board's true ratsnest is thousands.
#:
#: So the number is a *sample*, and the by-net breakdown taken from it is a
#: sample as well -- GND read 240, 48 and 284 across three boards whose totals
#: were all 499, which is the contents changing inside a fixed-size window.
UNCONNECTED_CAP = 499


def unrouted_nets(pcb_path: str) -> dict:
    """``{net: pad count}`` for nets with two or more pads and no copper.

    An independent, **uncapped** completeness measure, computed from the board
    file with no help from whatever produced it.  It is deliberately a lower
    bound on what is wrong rather than an estimate of it: a net with copper may
    still be incompletely connected, and this will not say so.  What it will
    never do is saturate.
    """
    from bdgen import sexpr
    node = sexpr.parse_one(open(pcb_path, encoding="utf-8").read())

    pads = collections.Counter()
    copper = collections.Counter()
    for x in sexpr.walk(node):
        h = sexpr.head(x)
        if h == "pad":
            n = sexpr.child(x, "net")
            if n is not None and len(n) > 2:
                pads[str(n[2]).strip('"')] += 1
        elif h in ("segment", "via", "arc"):
            n = sexpr.child(x, "net")
            if n is not None and len(n) > 1:
                copper[str(n[1])] += 1
    # segments carry the net *number*; pads carry number and name.  Map one to
    # the other through the board's own (net N "name") declarations.
    num_name = {}
    for x in sexpr.walk(node):
        if sexpr.head(x) == "net" and len(x) > 2 and not isinstance(x[1], list):
            num_name[str(x[1])] = str(x[2]).strip('"')
    with_copper = {num_name.get(k, k) for k in copper}
    return {net: n for net, n in sorted(pads.items())
            if n >= 2 and net and net not in with_copper}


def verify_board(pcb_path: str, waivers=(), *, schematic: str = "",
                 report_dir: str = "") -> Verdict:
    """Run DRC at both severities and judge the board against the waivers."""
    from bdgen.backends import kicad_pcb

    v = Verdict(pcb=pcb_path)
    if not os.path.exists(pcb_path):
        v.failures.append("no such board file")
        return v
    v.copper = copper_census(pcb_path)

    # Before DRC, because a frame error makes every DRC number meaningless:
    # correct copper measured against parts that are not underneath it.
    v.frames = frames(pcb_path)
    frame_bad = frame_failures(v.frames)
    if frame_bad:
        v.failures.extend(frame_bad)
        v.notes.append("DRC not run: the board's own frames disagree")
        return v

    # A board with no sibling .kicad_pro is checked against KiCad's *built-in*
    # defaults, not this design's rules -- and KiCad says nothing about the
    # substitution.  For the ALPHA15 that swaps a 0.09 mm clearance for
    # 0.20 mm, a 0.09 mm minimum track for 0.20 mm and a 0.42 mm minimum via
    # for 0.50 mm, so a correctly routed board reports hundreds of
    # `track_width`, `via_diameter` and `clearance` violations that are not
    # violations of anything the fabricator was asked to build.  Measured: the
    # same board read 1602 errors without the project file and 71 with it.
    # This is not a warning appended to a verdict that still says NOT
    # acceptable for the wrong reasons -- the run is refused, because a
    # verdict against unknown rules is worse than no verdict.
    pro = os.path.splitext(pcb_path)[0] + ".kicad_pro"
    if not os.path.exists(pro):
        v.failures.append(
            "no project file at %s -- KiCad would silently substitute its own "
            "default design rules (0.20 mm clearance, 0.20 mm track, 0.50 mm "
            "via) for this design's, so any verdict here would be measured "
            "against rules nobody chose. Export the .kicad_pro alongside the "
            "board and re-run." % os.path.basename(pro))
        v.notes.append("DRC not run: missing project file")
        return v

    base = report_dir or os.path.dirname(pcb_path) or "."
    err_path = os.path.join(base, "_verify_error.json")
    all_path = os.path.join(base, "_verify_all.json")
    res_e = kicad_pcb.drc(pcb_path, schematic=schematic,
                          report_path=err_path, severity="error")
    res_a = kicad_pcb.drc(pcb_path, schematic=schematic,
                          report_path=all_path, severity="all")
    v.notes.append("drc error rc=%s, all rc=%s"
                   % (res_e.get("returncode"), res_a.get("returncode")))

    rep_e = json.load(open(err_path, encoding="utf-8"))
    rep_a = json.load(open(all_path, encoding="utf-8"))
    ve = rep_e.get("violations") or []
    va = rep_a.get("violations") or []
    v.violations_error = len(ve)
    v.violations_all = len(va)
    unc = rep_e.get("unconnected_items") or []
    v.unconnected = len(unc)
    # Broken out by net, because the total on its own is actively misleading.
    # This board reports 499 on the routed board, on the five-signal-layer
    # board, and on the empty board of D-035 -- the same number every time,
    # because it is dominated by *plane* nets (GND 284, VDD_1V2_DDR 112) whose
    # pads have no via down to their pour, not by unrouted signals.  Reading it
    # as "the nets the router missed" hid a power-distribution defect for the
    # life of the project.
    byn = collections.Counter()
    for item in unc:
        for sub in item.get("items", ()):
            m = _NET.search(sub.get("description", ""))
            if m:
                byn[m.group(1)] += 1
    v.unconnected_by_net = dict(byn)
    v.unconnected_at_cap = v.unconnected >= UNCONNECTED_CAP
    if v.unconnected_at_cap:
        v.notes.append(
            "unconnected_items is at KiCad's cap of %d: the total is a lower "
            "bound and the by-net breakdown is a sample of the true set, not "
            "a census" % UNCONNECTED_CAP)
    # The uncapped cross-check.  Without it the capped number is the only
    # completeness figure available, and it reads 499 on a fully unrouted board
    # and 499 on a 63%-routed one.
    v.nets_without_copper = unrouted_nets(pcb_path)

    for w in waivers:
        if w.type in NEVER_WAIVABLE:
            v.illegal_waivers.append(w.type)
            v.failures.append(
                "waiver declared for %r, which is never waivable: %s"
                % (w.type, w.reason))

    counted = collections.Counter()
    unwaived = collections.Counter()
    for viol in ve:
        hit = None
        for w in waivers:
            if w.type in NEVER_WAIVABLE:
                continue
            if w.matches(viol):
                hit = w
                break
        if hit is None:
            unwaived[viol.get("type", "?")] += 1
        else:
            counted[hit.type] += 1

    v.waived = dict(counted)
    v.unwaived = dict(unwaived)
    by_type = {w.type: w for w in waivers if w.type not in NEVER_WAIVABLE}
    for t, n in counted.items():
        lim = by_type[t].max_count
        if n > lim:
            v.over_budget[t] = (n, lim)
            v.failures.append(
                "%s: %d violations against a declared maximum of %d (%s)"
                % (t, n, lim, by_type[t].reason))

    # Warning severity, judged separately.  `va` is every severity, so the
    # warning-only set is what `all` has that `error` does not.
    ca = collections.Counter(x.get("type", "?") for x in va)
    ce = collections.Counter(x.get("type", "?") for x in ve)
    v.capped_types = sorted(t for t, n in ca.items() if n >= REPORT_CAP)
    for t, n in ca.items():
        warn_n = n - ce.get(t, 0)
        if warn_n <= 0:
            continue
        if t in FAB_BLOCKING_WARNINGS:
            v.fab_blocking[t] = warn_n
        elif t in COSMETIC_WARNINGS:
            v.cosmetic[t] = warn_n
        else:
            v.unclassified_warnings[t] = warn_n
    # Which nets, per fab-blocking class.
    for t in v.fab_blocking:
        byn = collections.Counter()
        for viol in va:
            if viol.get("type") != t:
                continue
            for sub in viol.get("items", ()):
                m = _NET.search(sub.get("description", ""))
                if m:
                    byn[m.group(1)] += 1
        if byn:
            v.fab_blocking_by_net[t] = dict(byn)

    for t, n in sorted(v.fab_blocking.items()):
        v.failures.append(
            "%s: %d at warning severity and undeclared -- a fabricator "
            "cannot build this%s"
            % (t, n, "; the count is at KiCad's report cap so the true "
               "figure is higher" if t in v.capped_types else ""))
    if v.capped_types:
        v.notes.append("at KiCad's per-type report cap (counts are lower "
                       "bounds): " + ", ".join(v.capped_types))

    if unwaived:
        for t, n in sorted(unwaived.items()):
            v.failures.append(
                "%s: %d violation(s) nobody declared%s"
                % (t, n, " -- THIS IS A SHORT" if t in NEVER_WAIVABLE else ""))
    if v.unconnected:
        worst = sorted(v.unconnected_by_net.items(),
                       key=lambda kv: -kv[1])[:3]
        v.failures.append(
            "%d unconnected item(s)%s: the board is not electrically "
            "complete%s"
            % (v.unconnected,
               " (AT CAP -- true figure higher)" if v.unconnected_at_cap
               else "",
               " -- worst in the reported sample: "
               + ", ".join("%s %d" % kv for kv in worst) if worst else ""))
    if v.nets_without_copper:
        v.failures.append(
            "%d net(s) have two or more pads and no copper at all"
            % len(v.nets_without_copper))
    if not v.copper.get("segment"):
        v.failures.append("no track segments in the file at all")

    v.acceptable = not v.failures
    return v


#: The ALPHA15's three deviations, from D-035, with their measured bounds.
#:
#: Bounds are the counts observed on a board that was inspected and understood,
#: not round numbers.  A waiver whose count *falls* is fine and says so; one
#: that *rises* means something new is hiding behind a familiar total, which is
#: exactly what happened when a negotiated-routing experiment turned 71 into
#: 1179 and three of the original classes still read 36 / 18 / 17.
ALPHA15_WAIVERS = (
    Waiver("annular_width", 36,
           "through-hole pads of stock footprints (J11 JTAG header, U35 and "
           "others) have 0.15 mm annular ring against PCBWay's 0.25 mm 'Pad "
           "Size' rule -- a footprint-vs-capability mismatch, not router "
           "copper"),
    Waiver("drill_out_of_range", 17,
           "the same footprints drill 0.2 mm where the same rule asks 0.5 mm"),
    Waiver("copper_edge_clearance", 18,
           "the six end-launch SMA connectors J2-J7 have pads that overhang "
           "the board edge, which is what an end-launch SMA is",
           refs=("J2", "J3", "J4", "J5", "J6", "J7")),
)
