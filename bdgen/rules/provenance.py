"""Artefact provenance rules -- checks that read the emitted board file.

Every other rule in the engine checks a *design*.  These check an *artefact*:
the ``.kicad_pcb`` on disk, against the design that is supposed to have
produced it.  They exist because of DECISIONS D-035 finding 1, where a 1.6 MB
board file reporting **0 DRC violations** turned out to contain no copper at
all -- no segments, no vias, 499 unconnected pins -- and had been quietly
believed for days, because an unrouted board passes DRC trivially and its
report looked like the best result on the project.

Four questions had no answer, and each is a rule here:

* *Does the artefact say anything about itself at all?*  ``board_stamped``.
* *Was it routed, or is it footprints on an outline?*  ``board_copper``.
* *Is the copper the stackup promised actually there?*  ``board_planes``.
* *Was it built from this design, or from an older one?*  ``board_stale``.

The failure being defended against is silence, not unroutedness.  An unrouted
board is a legitimate intermediate -- ``build_pcb`` has never routed anything
by itself, and says so in its own docstring -- so ``board_copper`` reports it
as a warning carrying the numbers, not as an error.  What is an error is an
artefact that claims to be a design it is not: that one cannot be a matter of
judgement, because acting on it means fabricating the wrong board.

Drive them by naming the board file, or several, in the rule context::

    report = standard_ruleset().run(design, {"pcb": "out/foo/foo.kicad_pcb"})

With no ``pcb`` in the context they do nothing, the same way the layout rules
skip a design with no layout: a design without an emitted board is not a design
with a bad one.
"""
from __future__ import annotations

import os

from bdgen.model import Severity, design_fingerprint
from bdgen.rules import Rule


def _boards(ctx) -> list:
    """``[(path, inspection)]`` for every board file named in the context.

    Accepts one path or an iterable of them, because a partitioned design emits
    a carrier and a mezzanine and both need checking.  A path that does not
    exist yields ``(path, None)`` rather than being dropped: a caller that
    named a board file and got no finding at all would read that as a pass,
    which is the exact failure mode these rules exist to close.
    """
    named = ctx.get("pcb") or ()
    if isinstance(named, (str, os.PathLike)):
        named = [named]
    from bdgen.backends import kicad_pcb

    # All three rules ask the same question of the same file, and the file is
    # 1.6 MB.  Memoised on the context, which `RuleSet.run` builds fresh per
    # run, so a re-run after a re-emit still reads the new board -- the same
    # reason `_load_footprint` caches per parse and not per process.
    cache = ctx.setdefault("_pcb_inspected", {})
    out = []
    for path in named:
        path = str(path)
        if path not in cache:
            try:
                cache[path] = kicad_pcb.inspect_pcb(path)
            except (OSError, ValueError):
                # A board file that is missing, or will not parse, is a
                # finding rather than a crash -- `RuleSet.run` would otherwise
                # turn it into a generic "rule raised" warning that does not
                # say which file or why.
                cache[path] = None
        out.append((path, cache[path]))
    return out


class BoardStamped(Rule):
    """The emitted board must carry a bdgen provenance stamp.

    An unstamped board is not necessarily wrong; it is *unanswerable*, which is
    worse, because nothing distinguishes it from a stamped one at a glance.  It
    was written either by a bdgen older than the stamp, or by pcbnew, or by
    hand -- and which of those it was is exactly what cannot be recovered
    afterwards.
    """
    id = "prov.board_stamped"
    description = "An emitted board records what produced it"
    severity = Severity.WARNING

    def check(self, design, ctx):
        for path, info in _boards(ctx):
            name = os.path.basename(path)
            if info is None:
                yield self.err("%s is named as this design's board but does "
                               "not exist or will not parse" % name,
                               data={"path": path})
                continue
            stamp = info["stamp"]
            if not stamp:
                yield self.warn(
                    "%s carries no bdgen provenance stamp, so nothing can be "
                    "said about which design or which pipeline stage produced "
                    "it -- re-emit it with bdgen.backends.kicad_pcb.write_pcb"
                    % name,
                    fix={"action": "reemit_board", "path": path},
                    data={"path": path})
                continue
            yield self.info(
                "%s: %s, %s, emitted %s from design %s"
                % (name, stamp.get("stage", "?"), stamp.get("copper", "?"),
                   stamp.get("emitted", "?"), stamp.get("fingerprint", "?")),
                data=dict(stamp, path=path))


class BoardCopper(Rule):
    """Tell "routed" from "footprints only" by counting copper in the file.

    The count comes from the *file*, not from the stamp.  The stamp is a claim
    made at emit time and the nodes are the evidence, and they come apart
    honestly: a human who routes twenty nets in pcbnew leaves a board whose
    stamp still says ``segments=0``.  Trusting the claim and never looking at
    the nodes would be the same error as trusting a DRC count without asking
    what it checked -- which is how D-035 happened.  Where the two disagree,
    both numbers are reported and neither is silently preferred.
    """
    id = "prov.board_copper"
    description = "An emitted board's routing state must be stated, not assumed"
    severity = Severity.WARNING

    def check(self, design, ctx):
        for path, info in _boards(ctx):
            if info is None:
                continue                     # already reported by board_stamped
            name = os.path.basename(path)
            segments, vias = info["segments"], info["vias"]
            stamp = info["stamp"]

            if segments or vias:
                yield self.info(
                    "%s carries copper: %d segment(s), %d via(s)%s"
                    % (name, segments, vias,
                       (", stamped %s" % stamp["routing"])
                       if stamp.get("routing") else ""),
                    data={"path": path, "segments": segments, "vias": vias})
            else:
                yield self.warn(
                    "%s contains no copper at all -- %d footprint(s) on an "
                    "outline, nothing routed. Any DRC result from it is a "
                    "statement about placement only (see DECISIONS D-035)"
                    % (name, info["footprints"]),
                    fix={"action": "route_board", "path": path},
                    data={"path": path, "segments": 0, "vias": 0,
                          "footprints": info["footprints"]})

            # Copper the stamp does not account for means the file has been
            # edited since bdgen wrote it. Worth saying out loud: it means the
            # board is no longer reproducible by re-running the pipeline.
            if not stamp:
                continue
            claimed = stamp.get("copper", "")
            actual = "segments=%d vias=%d" % (segments, vias)
            if claimed and claimed != actual:
                yield self.warn(
                    "%s has been changed since bdgen wrote it: the stamp says "
                    "%r, the file contains %r -- re-running the pipeline will "
                    "not reproduce this board" % (name, claimed, actual),
                    data={"path": path, "stamped": claimed, "actual": actual})


class BoardPlanes(Rule):
    """A layer the board calls a plane must actually carry poured copper.

    The fourth question D-035's shape kept producing, and the one that went
    unanswered longest: *is the copper the stackup promised actually there?*
    The ALPHA15 declared six plane layers, emitted all six bare, and shipped a
    manufacturing package whose six plane Gerbers held zero region fills --
    while `route.py`, `library.board_features` and the stackup's own design
    rationale were all written as though the planes existed.  Nothing compared
    "the layer table says plane" against "something poured it", so nothing
    reported it (DECISIONS D-045).

    Two findings, and the split matters.  A plane with no zone at all is a
    **warning**: like an unrouted board it is a legitimate intermediate, and
    the numbers are what the caller needs.  A zone that exists and holds no
    fill is an **error**: it is unambiguously broken, because it reads as a
    plane everywhere a human looks and plots nothing at all.

    A third, and it is the same shape one layer down.  Closing D-045 left a
    board whose six planes were poured, filled and plotted, and whose pours
    were electrically joined to **21 pads out of 966** -- because a pour on an
    inner layer reaches an SMD pad only through a via, and no stage placed
    one.  A plane net is excluded from the router's completion figure by
    design, so the one metric that might have shown it could not, and the
    board looked finished.  So this also compares "a zone was poured for this
    net" against "something was drilled into it": a poured net carrying no via
    of its own net is copper connected to nothing.  A **warning**, like a bare
    plane, because an unrouted board is allowed to be in that state -- and
    like the bare-plane finding it fires on the artefact that shipped.  See
    DECISIONS D-046 and :mod:`bdgen.layout.planevia`.
    """
    id = "prov.board_planes"
    description = "A declared plane layer must carry poured copper"
    severity = Severity.WARNING

    def check(self, design, ctx):
        for path, info in _boards(ctx):
            if info is None:
                continue                 # already reported by board_stamped
            name = os.path.basename(path)
            planes = info.get("plane_layers") or []
            if not planes:
                continue
            bare = info.get("bare_planes") or []
            unfilled = info.get("unfilled_zone_layers") or []
            if unfilled:
                yield self.err(
                    "%s declares %d copper zone(s) on %s with no fill "
                    "geometry -- an unfilled zone plots nothing at all "
                    "(see DECISIONS D-045); fill it with "
                    "bdgen.backends.kicad_pcb.fill_zones"
                    % (name, len(unfilled), ", ".join(unfilled)),
                    fix={"action": "fill_zones", "path": path},
                    data={"path": path, "unfilled_layers": unfilled})
            no_via = info.get("poured_nets_without_via") or []
            if no_via:
                yield self.warn(
                    "%s: %d of %d poured net(s) carry no via of their own "
                    "net (%s). An inner-layer pour reaches an SMD pad only "
                    "through a via, so this copper is joined to nothing "
                    "(see DECISIONS D-046); place them with "
                    "bdgen.layout.planevia"
                    % (name, len(no_via), len(info.get("poured_nets") or []),
                       ", ".join(no_via)),
                    fix={"action": "plane_vias", "path": path},
                    data={"path": path, "without_via": no_via,
                          "poured_nets": info.get("poured_nets") or []})
            if bare:
                yield self.warn(
                    "%s: %d of %d plane layer(s) carry no poured copper (%s). "
                    "Every signal layer's return path and every impedance "
                    "target references a plane that is not there"
                    % (name, len(bare), len(planes), ", ".join(bare)),
                    fix={"action": "pour_planes", "path": path},
                    data={"path": path, "planes": planes, "bare": bare})
            else:
                yield self.info(
                    "%s: all %d plane layer(s) poured and filled (%s)"
                    % (name, len(planes), ", ".join(info["poured_layers"])),
                    data={"path": path, "planes": planes,
                          "poured": info["poured_layers"],
                          "zones": info["zones"]})


class BoardStale(Rule):
    """The board must have been emitted from *this* design.

    Compared by content fingerprint rather than by file modification time.
    D-035's board was days old, but "the design module is newer than the board
    file" is not the same statement: an unrelated edit bumps the mtime without
    changing the netlist, a file copied between machines loses its mtime, and a
    design assembled from several modules has no single source file to compare
    against.  :func:`bdgen.model.design_fingerprint` hashes what the emitter
    actually reads, so a mismatch means the board really was built from
    something else.
    """
    id = "prov.board_stale"
    description = "An emitted board must match the design it claims to be"
    severity = Severity.ERROR

    def check(self, design, ctx):
        current = design_fingerprint(design)
        for path, info in _boards(ctx):
            if info is None:
                continue                     # already reported by board_stamped
            stamp = info["stamp"]
            recorded = stamp.get("fingerprint")
            if not recorded:
                continue                     # unstamped: board_stamped's job
            name = os.path.basename(path)
            stamped_design = stamp.get("design", "")
            if recorded == current:
                yield self.info("%s matches the current design (%s)"
                                % (name, current),
                                data={"path": path, "fingerprint": current})
            elif stamped_design and stamped_design != design.name:
                yield self.err(
                    "%s was emitted from design %r, not %r -- it is somebody "
                    "else's board" % (name, stamped_design, design.name),
                    fix={"action": "reemit_board", "path": path},
                    data={"path": path, "board_design": stamped_design,
                          "design": design.name})
            else:
                yield self.err(
                    "%s is stale: it was emitted from design fingerprint %s "
                    "and the design now fingerprints %s, so the netlist, the "
                    "parts or the footprints have changed since. Emitted %s"
                    % (name, recorded, current, stamp.get("emitted", "?")),
                    fix={"action": "reemit_board", "path": path},
                    data={"path": path, "board_fingerprint": recorded,
                          "design_fingerprint": current,
                          "emitted": stamp.get("emitted", "")})


def rules():
    return [BoardStamped(), BoardCopper(), BoardPlanes(), BoardStale()]
