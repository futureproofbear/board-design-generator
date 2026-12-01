"""Block-first placement: the framework's default placement flow (FRAMEWORK.md).

A person or an agent declares the floorplan -- one rectangle per functional block, on a side of the board,
with its main part and where in the block that part sits -- and reviews it as a picture.  This module then
places every part deterministically:

1. **Membership.**  Declared refs first; then every support part follows the part it serves (the
   ``decouples`` owner, from the capture or :func:`bdgen.builder.resolve_ownership`); a capacitor on a
   rail shared by several parts is given to one of them in proportion to its supply pins.  A block may
   send its small support parts to a *support block* (decoupling on the bottom, under a BGA).
2. **Order inside a block.**  The main part at its anchor, the block's other active parts, then the
   support parts by priority: power-stage inductors and capacitors, ESD, other capacitors smallest
   first, small-signal parts, pull-ups and terminations, test points.
3. **Position.**  Each part goes to the free position nearest its *target*: the pin of its owner on a
   net they share (ground left out; among several such pins the least used), else the owner's centre,
   else the block anchor.  A 0.05 mm occupancy grid per side, courtyard clearance, rotation 0 or 90.
4. **Retries.**  A block that does not take all its parts is placed again with other strategies (main
   part in a corner, largest parts first, corner fill); the attempt that leaves the least out wins.
5. **Overflow.**  What still does not fit goes to the nearest free area outside every block, then to
   the other side if the part is low enough, and the block is reported as too small.  An overflowing
   block is a floorplan finding: move or resize the block and run again (it takes seconds).

Why block-first and not the optimiser: see RETROSPECTIVE.md and knowledge/placement.md.  The optimiser
in this package stays available for refining inside blocks.

The result is an ordinary :class:`Layout` plus a :class:`BlockReport`: per block its area, fill,
parts inside and overflow, and per support part the distance from its pad to the pin it serves -- an
electrical acceptance measure, printed every run, because the area metrics cannot see a capacitor that
is in its block but 15 mm from its pin.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np

from bdgen.builder import SUPPORT_PREFIXES, _is_connector_ref, _prefix, resolve_ownership
from bdgen.layout import geometry as geo
from bdgen.layout.geometry import Box
from bdgen.layout.model import BOTTOM, TOP, Board, Layout, LayoutContext, Placement

ANCHORS = ("c", "n", "s", "e", "w", "nw", "ne", "sw", "se")

#: (anchor of the main part, order of the support parts, target, rotations tried first)
#: "own" = the block's declared anchor; "prio" = by priority; "big" = largest first;
#: "pin" = next to the pin served; "fill" = into the anchor corner, rows of equal parts
STRATEGIES = (("own", "prio", "pin", (0, 90)), ("own", "big", "pin", (0, 90)),
              ("nw", "big", "pin", (0, 90)), ("nw", "big", "pin", (90, 0)),
              ("se", "big", "pin", (0, 90)), ("se", "big", "pin", (90, 0)),
              ("ne", "big", "pin", (0, 90)), ("sw", "big", "pin", (90, 0)),
              ("nw", "big", "fill", (0, 90)), ("nw", "big", "fill", (90, 0)),
              ("se", "big", "fill", (0, 90)), ("se", "big", "fill", (90, 0)),
              ("ne", "big", "fill", (90, 0)), ("sw", "big", "fill", (90, 0)))


@dataclass
class Block:
    name: str
    box: Box                          # board millimetres, y down
    side: str = TOP
    main: str = ""                    # the block's main part, placed first at the anchor
    anchor: str = "c"                 # c n s e w nw ne sw se: where in the block the main part sits; or an
                                      # (x, y) point, kept by every retry strategy (a floorplan decision, e.g.
                                      # a gap between the parts on the other side)
    refs: tuple = ()                  # further declared members
    rotation: float = None            # the main part's rotation; None tries 0 and 90
    support_block: str = ""           # where this block's small support parts go (a block on the other side)
    max_height_mm: float = None       # a low-profile block (under a card, a shield)
    under_bga: tuple = ()             # BGAs on the other side whose fan-out via sites this block keeps free
    escape_ring_mm: float = None      # this block's escape band around its fine-pitch ICs (None: the plan's)
    copy_of: str = ""                 # a block of the same circuit (a repeated channel) whose placement this one
                                      # copies, part for part, at the same position relative to its own box
                                      # (same side, same box size); see match_copy
    note: str = ""


@dataclass
class Keepout:
    box: Box
    side: str = "both"                # top | bottom | both
    max_height_mm: float = 0.0        # parts up to this height may enter; 0 = nothing
    note: str = ""


@dataclass
class BlockPlan:
    blocks: dict                      # name -> Block
    keepouts: list = field(default_factory=list)
    fixed: dict = field(default_factory=dict)    # ref -> Placement: mechanical parts, placed as given
    holes: list = field(default_factory=list)    # (x, y, radius) mounting holes, both sides
    clearance_mm: float = 0.25        # courtyard to courtyard
    ic_clearance_mm: float = 1.0      # ring kept free around an active part when placing the next one
    escape_ring_mm: float = 0.0       # band around a fine-pitch IC's courtyard kept free of every other part on
                                      # its side, for its pins' escape vias (0: off)
    edge_margin_mm: float = 0.5       # courtyard to board edge (fixed parts excepted)
    grid_mm: float = 0.05
    support_max_area_mm2: float = 2.5  # support parts this small may go to a support block (0402, 0603)
    support_swaps: bool = False        # opt-in: swap_supports after placement (same block, side, footprint and
                                      # height only); up to SUPPORT_SWAP_S of run time
    support_max_height_mm: float = 1.2
    other_side_max_height_mm: float = 2.0  # overflow onto the other side only up to this height
    # BGA fan-out: a dog-bone via half a pitch diagonally outward of each ball (away from the BGA's centre)
    bga_via_radius_mm: float = 0.225
    bga_via_clearance_mm: float = 0.10     # via copper to another net's copper
    bga_via_drill_mm: float = 0.20
    bga_hole_clearance_mm: float = 0.25    # via hole to another net's copper (often the larger limit)

    @property
    def bga_keep_mm(self) -> float:
        """How close another net's pad may come to a fan-out via site: the larger of the copper and the
        hole limit, plus a hair so a pad exactly at the limit is not taken as clear."""
        return max(self.bga_via_radius_mm + self.bga_via_clearance_mm,
                   self.bga_via_drill_mm / 2 + self.bga_hole_clearance_mm) + 0.01
    bga_field_step_mm: float = 0.2     # search step for parts placed in a ball field off the via grid
    bga_via_in_pad: tuple = ()         # BGAs whose vias sit in the ball pads (filled and capped), not on dog-bones

    def validate(self, design) -> list:
        """Problems with the plan itself, as messages (empty when it is usable)."""
        out = []
        for b in self.blocks.values():
            if b.side not in (TOP, BOTTOM):
                out.append("block %s: side %r (top or bottom)" % (b.name, b.side))
            if isinstance(b.anchor, (tuple, list)):
                if len(b.anchor) != 2 or not b.box.contains(Box(b.anchor[0], b.anchor[1], b.anchor[0], b.anchor[1])):
                    out.append("block %s: anchor point %r is not inside the block" % (b.name, tuple(b.anchor)))
            elif b.anchor not in ANCHORS:
                out.append("block %s: anchor %r (one of %s, or an (x, y) point)" % (b.name, b.anchor, " ".join(ANCHORS)))
            if b.box.w <= 0 or b.box.h <= 0:
                out.append("block %s: empty box" % b.name)
            for r in ((b.main,) if b.main else ()) + tuple(b.refs):
                if r not in design.instances:
                    out.append("block %s: %s is not in the design" % (b.name, r))
            if b.support_block and b.support_block not in self.blocks:
                out.append("block %s: support block %s is not declared" % (b.name, b.support_block))
            for r in b.under_bga:
                if r not in design.instances:
                    out.append("block %s: BGA %s is not in the design" % (b.name, r))
            if b.copy_of:
                t = self.blocks.get(b.copy_of)
                if t is None:
                    out.append("block %s: copy of %s, which is not declared" % (b.name, b.copy_of))
                elif t.copy_of:
                    out.append("block %s: copy of %s, itself a copy (copy the template)" % (b.name, b.copy_of))
                elif t.side != b.side:
                    out.append("block %s: copy of %s on the other side" % (b.name, b.copy_of))
                elif abs(t.box.w - b.box.w) > 0.1 or abs(t.box.h - b.box.h) > 0.1:
                    out.append("block %s: copy of %s, but its box is %.2f x %.2f mm against %.2f x %.2f mm"
                               % (b.name, b.copy_of, b.box.w, b.box.h, t.box.w, t.box.h))
        seen = {}
        for b in self.blocks.values():
            for r in ((b.main,) if b.main else ()) + tuple(b.refs):
                if r in seen and seen[r] != b.name:
                    out.append("%s is declared in blocks %s and %s" % (r, seen[r], b.name))
                seen[r] = b.name
        return out


@dataclass
class BlockReport:
    blocks: dict = field(default_factory=dict)        # name -> dict of figures
    overflow: list = field(default_factory=list)      # refs placed outside their block
    unplaced: list = field(default_factory=list)      # refs with no room anywhere
    unassigned: list = field(default_factory=list)    # refs that belong to no block
    pin_distance: dict = field(default_factory=dict)  # support ref -> (owner, pin, mm pad to pin)
    owners_balanced: dict = field(default_factory=dict)  # ref -> owner given here (shared-rail parts)
    twin_swaps: int = 0                                # identical parts exchanged afterwards (swap_twins)
    support_swaps: dict = field(default_factory=dict)  # passives moved towards their pins (swap_supports)
    copies: dict = field(default_factory=dict)         # copy block -> {"copied": n, "placed_own": [refs]}

    def summary(self) -> dict:
        d = sorted(v[2] for v in self.pin_distance.values())
        return {"blocks": len(self.blocks), "overflow": len(self.overflow), "unplaced": len(self.unplaced),
                "unassigned": len(self.unassigned),
                "support_pin_mm_median": round(d[len(d) // 2], 2) if d else None,
                "support_pin_mm_p90": round(d[int(len(d) * 0.9)], 2) if d else None,
                "support_over_5mm": sum(1 for x in d if x > 5.0)}


# ---------------------------------------------------------------------------- membership

def _active(ref: str) -> bool:
    return _prefix(ref) not in SUPPORT_PREFIXES


def _ground(name: str) -> bool:
    n = name.upper()
    return n.startswith(("GND", "AGND", "DGND", "PGND", "VSS")) or n in ("EARTH",)


def assign_owners(design, declared: dict = None) -> dict:
    """Owner of every support part: recorded, inferred from local nets (resolve_ownership), or -- for
    parts on shared rails only -- the active part on that rail with the fewest parts per supply pin so
    far.  With ``declared`` ({ref: set of block names}), a support part declared in a block takes its owner among the
    active parts of that block when any of them is on its nets: a rail capacitor the floorplan puts in
    the regulator block serves the regulator, not a load across the board.  Returns {ref: owner} for the
    choices made here (also written to the design as ``decouples``, ``owner_source = "balanced"``)."""
    declared = declared or {}
    resolve_ownership(design)
    load, given = {}, {}
    for inst in design.instances.values():
        o = inst.attributes.get("decouples")
        if o:
            load[o] = load.get(o, 0) + 1
    for ref in sorted(design.instances, key=lambda r: (_prefix(r), len(r), r)):
        inst = design.instances[ref]
        if _active(ref) or inst.attributes.get("decouples"):
            continue
        cands = {}
        for net in design.nets_on(ref).values():
            if _ground(net.name):
                continue
            for c in net.connections:
                if c.ref != ref and _active(c.ref):
                    cands[c.ref] = cands.get(c.ref, 0) + 1
        if not cands:
            continue
        mine = declared.get(ref) or set()
        local = {r: n for r, n in cands.items() if mine & declared.get(r, set())}
        cands = local or cands
        owner = min(sorted(cands), key=lambda r: (load.get(r, 0) / cands[r], r))
        inst.attributes["decouples"] = owner
        inst.attributes["owner_source"] = "balanced"
        load[owner] = load.get(owner, 0) + 1
        given[ref] = owner
    return given


def _owner(design, ref: str, depth: int = 4) -> str:
    """The active part a support part serves, following support-of-support chains."""
    seen = set()
    while ref and not _active(ref) and depth > 0 and ref not in seen:
        seen.add(ref)
        ref = design.instances[ref].attributes.get("decouples", "") if ref in design.instances else ""
        depth -= 1
    return ref if ref and _active(ref) else ""


def membership(design, ctx, plan: BlockPlan) -> tuple:
    """({ref: block name}, [unassigned refs])"""
    member = {}
    for b in plan.blocks.values():
        for r in ((b.main,) if b.main else ()) + tuple(b.refs):
            member[r] = b.name
    unassigned = []
    for ref in sorted(design.instances):
        if ref in member or ref in plan.fixed:
            continue
        own = _owner(design, ref)
        blk = member.get(own)
        if blk is None:
            unassigned.append(ref)
            continue
        sb = plan.blocks[blk].support_block
        if (sb and not _active(ref) and _prefix(ref) in ("C", "R", "FB")
                and ctx.keepout[ref].area <= plan.support_max_area_mm2
                and ctx.height[ref][0] <= plan.support_max_height_mm):
            blk = sb
        member[ref] = blk
    return member, unassigned


# ---------------------------------------------------------------------------- priorities

_OHMS = re.compile(r"\s*([0-9.]+)\s*(m|k|M)?\s*(Ω|R|ohm)")
_POWER_PIN = re.compile(r"^(P?VIN\d?|IN\d?|V?OUT\d?|SW\d?|LX\d?|PVDD|SVIN|VLDOIN|VO|BST|BOOT)$", re.I)


def _ohms(value: str):
    m = _OHMS.match(value or "")
    return float(m.group(1)) * {"m": 1e-3, "k": 1e3, "M": 1e6, None: 1.0}[m.group(2)] if m else None


def fill_order(design, keepout: dict, refs: list) -> list:
    """Order in which a block's non-main parts are placed (since 2026-11-30): the parts that must sit at their pin
    (priority 1: series parts in a signal path, inductors, ESD) first, then power-stage parts and capacitors
    (priority 2, 3), so decoupling takes the spots at the pins before dividers and pull-ups do; within each group
    the largest first. Before, the order was by size only: a 1,000-part board's median passive ended 10 mm from the
    pin it serves, and a link's AC capacitors came 156th in their block."""
    return sorted(refs, key=lambda r: (priority(design, r) > 1, priority(design, r) > 3, -keepout[r].area, r))


def priority(design, ref: str) -> int:
    """0 active, 1 inductors, ESD and series parts in a signal path, 2 power-stage parts, 3 capacitors,
    4 other, 5 pull-ups and terminations, 6 test points."""
    p = _prefix(ref)
    inst = design.instances[ref]
    if _active(ref):
        return 0
    nets = design.nets_on(ref)
    if p == "L":
        return 1
    if p == "D":
        if any(_is_connector_ref(design, c.ref) for n in nets.values() for c in n.connections):
            return 1
        return 2
    if p == "FB":
        return 2
    owner = _owner(design, ref)
    if p in ("C", "R") and owner:
        oi = design.instances[owner]
        for n in nets.values():
            for c in n.connections:
                if c.ref == owner and oi.part.has_pin(c.pin) and _POWER_PIN.match(oi.part.pin(c.pin).name):
                    return 2
    if p == "R" and (_ohms(inst.value) or 1e9) <= 1.0:
        return 2                                  # current-sense shunt
    if p in ("C", "R") and len(nets) == 2 and all(not n.is_power and not _ground(n.name) for n in nets.values()):
        # in series in a signal path (AC coupling, series termination): placed right after the IC, before the
        # decoupling fills the pins' surroundings (AC caps of a SerDes link ended at the far end of their block)
        return 1
    if p == "C":
        return 3
    if p == "TP":
        return 6
    if p == "R" and any(n.is_power for n in nets.values()):
        return 5                                  # pull-up / pull-down / termination
    return 4


# ---------------------------------------------------------------------------- the grid

class _Grid:
    def __init__(self, board: Board, plan: BlockPlan):
        self.g = plan.grid_mm
        self.nx = int(math.floor(board.width_mm / self.g + 1e-9))
        self.ny = int(math.floor(board.height_mm / self.g + 1e-9))
        self.occ = {s: np.zeros((self.ny, self.nx), dtype=np.uint8) for s in (TOP, BOTTOM)}
        self.inblock = {s: np.zeros((self.ny, self.nx), dtype=np.uint8) for s in (TOP, BOTTOM)}
        self.blocks = plan.blocks
        self.keepouts = plan.keepouts
        self._masks = {}
        for b in plan.blocks.values():
            i0, j0, i1, j1 = self.cells(b.box)
            self.inblock[b.side][j0:j1, i0:i1] = 1
        yy, xx = np.mgrid[0:self.ny, 0:self.nx]
        for hx, hy, r in plan.holes:
            m = ((xx + 0.5) * self.g - hx) ** 2 + ((yy + 0.5) * self.g - hy) ** 2 <= r ** 2
            for s in (TOP, BOTTOM):
                self.occ[s][m] = 1

    def cells(self, b: Box) -> tuple:
        g = self.g
        return (max(int(math.floor(b.x0 / g + 1e-9)), 0), max(int(math.floor(b.y0 / g + 1e-9)), 0),
                min(int(math.ceil(b.x1 / g - 1e-9)), self.nx), min(int(math.ceil(b.y1 / g - 1e-9)), self.ny))

    def mark(self, side: str, b: Box) -> None:
        i0, j0, i1, j1 = self.cells(b)
        self.occ[side][j0:j1, i0:i1] = 1

    def box_free(self, side: str, b: Box) -> bool:
        i0, j0, i1, j1 = self.cells(b)
        if i0 >= i1 or j0 >= j1 or b.x0 < 0 or b.y0 < 0 or i1 >= self.nx or j1 >= self.ny:
            return False
        return not self.occ[side][j0:j1, i0:i1].any()

    def keepout_mask(self, side: str, height: float, outside_blocks_except: str = None):
        """Cells closed to a part of this height: keep-outs it is too tall for, low-profile blocks it is
        too tall for, and (outside_blocks_except) every block but one."""
        key = (side, round(height, 3), outside_blocks_except)
        if key not in self._masks:
            m = np.zeros((self.ny, self.nx), dtype=np.uint8)
            for k in self.keepouts:
                # max_height 0 closes the area to every part, also one whose height is unknown (read as 0.0)
                if k.side in (side, "both") and (k.max_height_mm <= 0 or height > k.max_height_mm):
                    i0, j0, i1, j1 = self.cells(k.box)
                    m[j0:j1, i0:i1] = 1
            for b in self.blocks.values():
                if b.side == side and b.max_height_mm is not None and height > b.max_height_mm:
                    i0, j0, i1, j1 = self.cells(b.box)
                    m[j0:j1, i0:i1] = 1
            if outside_blocks_except is not None:
                # every other block closed; the own block's box opened in that layer only, so the keep-outs and
                # height limits inside it stay closed (zeroing m itself erased them: parts were placed in keep-outs)
                others = self.inblock[side].copy()
                own = self.blocks.get(outside_blocks_except)
                if own is not None and own.side == side:
                    i0, j0, i1, j1 = self.cells(own.box)
                    others[j0:j1, i0:i1] = 0
                m |= others
            self._masks[key] = m
        return self._masks[key]

    def find(self, side, cw, ch, area: Box, target, clr, mask):
        """Lower-left cell of the free cw x ch window nearest target inside area, or None."""
        g = self.g
        i0, j0 = int(math.floor(area.x0 / g + 1e-9)), int(math.floor(area.y0 / g + 1e-9))
        i1, j1 = int(math.ceil(area.x1 / g - 1e-9)) - cw, int(math.ceil(area.y1 / g - 1e-9)) - ch
        i0, j0, i1, j1 = max(i0, 0), max(j0, 0), min(i1, self.nx - cw), min(j1, self.ny - ch)
        if i1 < i0 or j1 < j0:
            return None
        ok = _window_free(self.occ[side], i0, i1, j0, j1, cw, ch, int(math.ceil(clr / g - 1e-9)))
        if mask is not None:
            ok &= _window_free(mask, i0, i1, j0, j1, cw, ch, 0)
        if not ok.any():
            return None
        jj, ii = np.nonzero(ok)
        cx, cy = (i0 + ii + cw / 2) * g, (j0 + jj + ch / 2) * g
        d2 = (cx - target[0]) ** 2 + (cy - target[1]) ** 2
        k = int(np.argmin(d2))
        return i0 + int(ii[k]), j0 + int(jj[k]), float(d2[k])


def _window_free(arr, i0, i1, j0, j1, w, h, inf):
    """bool[j, i] over lower-left cells i0..i1, j0..j1: arr is zero over the w x h window grown by inf."""
    y0, y1, x0, x1 = j0 - inf, j1 + h + inf, i0 - inf, i1 + w + inf
    s = np.zeros((y1 - y0, x1 - x0), dtype=np.int32)
    ya, yb, xa, xb = max(y0, 0), min(y1, arr.shape[0]), max(x0, 0), min(x1, arr.shape[1])
    if ya < yb and xa < xb:
        s[ya - y0:yb - y0, xa - x0:xb - x0] = arr[ya:yb, xa:xb]
    S = np.zeros((s.shape[0] + 1, s.shape[1] + 1), dtype=np.int64)
    S[1:, 1:] = s.cumsum(0).cumsum(1)
    ww, hh, ni, nj = w + 2 * inf, h + 2 * inf, i1 - i0 + 1, j1 - j0 + 1
    tot = S[hh:hh + nj, ww:ww + ni] - S[0:nj, ww:ww + ni] - S[hh:hh + nj, 0:ni] + S[0:nj, 0:ni]
    return tot == 0


def _mates_together(refs, mate) -> list:
    """refs in their order, each pair mate moved to right after the first of the two"""
    out, seen = [], set()
    for r in refs:
        if r in seen:
            continue
        out.append(r)
        seen.add(r)
        m = mate.get(r)
        if m in refs and m not in seen:
            out.append(m)
            seen.add(m)
    return out


def match_copy(design, template: list, copy: list, rounds: int = 6) -> dict:
    """``{copy ref: template ref}`` for two blocks of the same circuit (repeated channels), from connectivity
    alone, so nothing depends on how the parts or nets are named.

    Each part starts labelled by value and footprint; each net by its name when both blocks use it (a rail,
    ground, a bus shared by the channels) and otherwise anonymously, by how many pins of the block it joins and
    whether it leaves the block. The labels are refined a few rounds (each part from its pins' nets, each net
    from its parts and pins), so two parts end with the same label when they play the same role in their
    channel. Parts with equal labels are paired in reference order, which is a stable choice between parts that
    are interchangeable (parallel capacitors). Parts with no partner are left out: the caller places them as
    usual. Labels are compared within one process only."""
    from bdgen.model import natural_key

    def pins_of(refs):
        out = {}
        for r in refs:
            for n in design.nets_on(r).values():
                for c in n.connections:
                    if c.ref == r:
                        out.setdefault(r, []).append((c.pin, n.name))
        return out
    tp, cp = pins_of(template), pins_of(copy)
    shared = {n for v in tp.values() for _, n in v} & {n for v in cp.values() for _, n in v}

    def labels(refs, pins):
        inst = design.instances
        pc = {r: hash(("part", inst[r].value, inst[r].footprint or "")) for r in refs}
        members = {}
        for r, ps in pins.items():
            for pin, n in ps:
                members.setdefault(n, []).append((r, pin))
        nc = {n: hash(("shared", n) if n in shared else
                      ("local", len(m), len(design.nets[n].connections) > len(m))) for n, m in members.items()}
        for _ in range(rounds):
            pc = {r: hash((pc[r], tuple(sorted((pin, nc[n]) for pin, n in pins.get(r, ()))))) for r in refs}
            # a net both blocks use keeps its name as its label: which of its parts fall in each block can differ
            # (shared pull-ups placed with one channel) and must not make the channels look different
            nc = {n: nc[n] if n in shared else hash((nc[n], tuple(sorted((pc[r], pin) for r, pin in m))))
                  for n, m in members.items()}
        return pc
    tl, cl = labels(template, tp), labels(copy, cp)
    by_t, by_c = {}, {}
    for r, lab in tl.items():
        by_t.setdefault(lab, []).append(r)
    for r, lab in cl.items():
        by_c.setdefault(lab, []).append(r)
    out = {}
    for lab, cs in by_c.items():
        ts = sorted(by_t.get(lab, ()), key=natural_key)
        for c, t in zip(sorted(cs, key=natural_key), ts):
            out[c] = t
    return out


def _anchor_point(box: Box, a) -> tuple:
    if isinstance(a, (tuple, list)):
        return float(a[0]), float(a[1])
    cx, cy = (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2
    return {"c": (cx, cy), "n": (cx, box.y0), "s": (cx, box.y1), "e": (box.x1, cy), "w": (box.x0, cy),
            "nw": (box.x0, box.y0), "ne": (box.x1, box.y0), "sw": (box.x0, box.y1),
            "se": (box.x1, box.y1)}[a]


# ---------------------------------------------------------------------------- the placer

class _Placer:
    def __init__(self, design, ctx: LayoutContext, plan: BlockPlan, board: Board):
        self.d, self.ctx, self.plan, self.board = design, ctx, plan, board
        self.grid = _Grid(board, plan)
        self.placed = {}                  # ref -> Placement
        self.crt = {}                     # ref -> courtyard Box on the board
        self.pin_use = {}

    # geometry of a ref at a side and rotation, relative to its origin
    def local(self, ref, side, rot) -> Box:
        return geo.rotated_box(self.ctx.keepout[ref], 0.0, 0.0, rot, side == BOTTOM)

    def commit(self, ref, side, rot, ox, oy, locked=False, note="") -> None:
        b = self.local(ref, side, rot)
        crt = Box(ox + b.x0, oy + b.y0, ox + b.x1, oy + b.y1)
        self.grid.mark(side, crt)
        ring = getattr(self, "ring", self.plan.escape_ring_mm)
        if ring and ring > 0 and _active(ref) and self.fine_pitch(ref):
            # the band where its pins' escape vias go: nothing else on this side, its own decoupling included (placed
            # at the pins, the caps took every via site beside the pad row and a QFN's pairs could not leave it)
            self.grid.mark(side, crt.grow(ring))
        other = BOTTOM if side == TOP else TOP
        # every hole goes through the board and closes the other side around it: the pins of a through-hole
        # part, the plastic pegs of a surface-mount connector, the hole of a standoff. Only the holes: the body
        # is on this side, and the other side under it is free (the line ESD of a connector goes there; marking
        # the whole courtyard of a through-hole connector left no room for it)
        for pd in self.ctx.geom[ref].pads:
            if pd.through:
                cx, cy = geo.transform(pd.x, pd.y, ox, oy, rot, side == BOTTOM)
                r = max(pd.drill, max(pd.w, pd.h)) / 2 + self.plan.clearance_mm
                self.grid.mark(other, Box(cx - r, cy - r, cx + r, cy + r))
        self.placed[ref] = Placement(ref, ox, oy, float(rot), side, locked=locked, note=note)
        self.crt[ref] = crt

    def fine_pitch(self, ref) -> bool:
        """an SMD package with 8 pads or more at 0.65 mm pitch or less (QFN, SON, TSSOP; not a BGA, whose
        fan-out is handled under it)"""
        pads = [pd for pd in self.ctx.geom[ref].pads if not pd.through]
        if len(pads) < 8 or len(pads) > 200:
            return False
        steps = []
        for axis in (0, 1):
            vals = sorted({round(pd.x if axis == 0 else pd.y, 3) for pd in pads})
            steps += [b - a for a, b in zip(vals, vals[1:]) if b - a > 0.05]
        return bool(steps) and min(steps) <= 0.65 + 1e-6

    def unplace(self, refs) -> None:
        for r in refs:
            self.placed.pop(r, None)
            self.crt.pop(r, None)

    def try_place(self, ref, side, area: Box, target, clr=None, outside_except=None, rots=(0, 90)) -> bool:
        clr = self.plan.clearance_mm if clr is None else clr
        h = self.ctx.height[ref][0]
        mask = self.grid.keepout_mask(side, h, outside_except)
        big = area.w * area.h >= 2500
        radii = (8, 20, 45, None) if big else (None,)
        best = None
        for rad in radii:
            box = area if rad is None else Box(max(area.x0, target[0] - rad), max(area.y0, target[1] - rad),
                                               min(area.x1, target[0] + rad), min(area.y1, target[1] + rad))
            best = None
            for rot in rots:
                b = self.local(ref, side, rot)
                g = self.grid.g
                cw, ch = int(math.ceil(b.w / g - 1e-6)), max(int(math.ceil(b.h / g - 1e-6)), 1)
                cw = max(cw, 1)
                r = self.grid.find(side, cw, ch, box, target, clr, mask)
                if r is not None and (best is None or r[2] < best[0] - 1e-9):
                    best = (r[2], rot, r[0], r[1], b)
            if best is not None and (rad is None or math.sqrt(best[0]) <= rad - 3):
                break
        if best is None:
            return False
        _, rot, i, j, b = best
        self.commit(ref, side, rot, i * self.grid.g - b.x0, j * self.grid.g - b.y0)
        return True

    def centre(self, ref) -> tuple:
        c = self.crt[ref]
        return (c.cx, c.cy)

    def pin_target(self, ref, owner):
        """Board position of the owner's pin on a net shared with ref (ground left out), the least used
        one; None if there is none."""
        if owner not in self.placed:
            return None
        mine = {n for n in self.d.nets_on(ref) if not _ground(n)}
        p = self.placed[owner]
        pins = []
        for n in sorted(mine):
            for c in self.d.nets[n].connections:
                pad = self.ctx.pads[owner].get(c.pin) if c.ref == owner else None
                if pad is not None:
                    pins.append((c.pin, geo.transform(pad.x, pad.y, p.x, p.y, p.rotation, p.flipped)))
        if not pins:
            return None
        num, xy = min(pins, key=lambda q: (self.pin_use.get((owner, q[0]), 0), q[0]))
        self.pin_use[(owner, num)] = self.pin_use.get((owner, num), 0) + 1
        return xy

    # ------------------------------------------------------------------ decoupling on a BGA's via grid
    def pair_mates(self, refs) -> dict:
        """{ref: mate} for the series parts of a differential pair among refs (two-terminal C or R in a signal
        path, priority 1): the part on the P net and the part on its N net."""
        if not hasattr(self, "_pairs"):
            from bdgen.layout.critical import pairs
            self._pairs = pairs(list(self.d.nets))
        series = [r for r in refs if _prefix(r) in ("C", "R") and priority(self.d, r) == 1]
        by_net = {}
        for r in series:
            for n in self.d.nets_on(r).values():
                by_net.setdefault(n.name, []).append(r)
        out = {}
        for r in series:
            for n in self.d.nets_on(r).values():
                for s in by_net.get(self._pairs.get(n.name), ()):
                    if s != r and _prefix(s) == _prefix(r):
                        out.setdefault(r, s)
        return {r: s for r, s in out.items() if out.get(s) == r}

    def pin_nets(self, ref) -> dict:
        return {c.pin: n.name for n in self.d.nets_on(ref).values() for c in n.connections if c.ref == ref}

    def pad_boxes(self, ref, side, rot, ox, oy) -> dict:
        """pad number -> (centre x, centre y, Box) on the board for a placement at (ox, oy)"""
        out = {}
        for num, pd in self.ctx.pads[ref].items():
            cx, cy = geo.transform(pd.x, pd.y, ox, oy, rot, side == BOTTOM)
            w, h = pd.w, pd.h
            if round(((rot + (pd.rotation or 0.0)) % 180.0) / 90.0) % 2:
                w, h = h, w
            out[num] = (cx, cy, Box(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2))
        return out

    def bga_sites(self, bga) -> tuple:
        """({(x, y): net} fan-out via sites of a placed BGA, its ball field Box, its pitch): one site half a
        pitch diagonally outward of each ball on a net (away from the footprint origin, the BGA's centre), or the
        ball itself for a BGA in plan.bga_via_in_pad."""
        p = self.placed[bga]
        nets = self.pin_nets(bga)
        pts = {num: geo.transform(pd.x, pd.y, p.x, p.y, p.rotation, p.flipped)
               for num, pd in self.ctx.pads[bga].items()}
        xs = sorted({round(x, 3) for x, _ in pts.values()})
        steps = [b - a for a, b in zip(xs, xs[1:]) if b - a > 0.05]
        pitch = min(steps) if steps else 0.8
        sites = {}
        for num, (x, y) in pts.items():
            n = nets.get(num)
            if not n:
                continue
            if bga in self.plan.bga_via_in_pad:          # via in the ball pad
                sites[(round(x, 3), round(y, 3))] = n
                continue
            sx, sy = (1 if x >= p.x else -1), (1 if y >= p.y else -1)
            sites[(round(x + sx * pitch / 2, 3), round(y + sy * pitch / 2, 3))] = n
        ys = [y for _, y in pts.values()]
        field = Box(min(xs) - pitch, min(ys) - pitch, max(xs) + pitch, max(ys) + pitch)
        return sites, field, pitch

    def via_grid(self, blk: Block, rest: list, targets: dict) -> list:
        """Places the parts of a block under BGAs so they leave every fan-out via site of another net free:
        two-pad parts on the via grid first (one pad on a site of its net, the other over the neighbouring
        site of its other net), then any part anywhere in a ball field clear of other nets' sites. Marks
        the ball fields as taken for the rest. Returns the parts left for normal packing."""
        bgas = [r for r in blk.under_bga if r in self.placed]
        if not bgas:
            return rest
        side, plan = blk.side, self.plan
        sites, fields, pitch = {}, [], 0.8
        for g in bgas:
            s, f, pitch = self.bga_sites(g)
            sites.update(s)
            fields.append(f)
        cells = {}
        for (x, y), n in sites.items():
            cells.setdefault((math.floor(x), math.floor(y)), []).append((x, y, n))
        keep = plan.bga_keep_mm

        def pads_clear(pads, nets):
            for num, (_cx, _cy, b) in pads.items():
                for i in range(math.floor(b.x0) - 1, math.floor(b.x1) + 2):
                    for j in range(math.floor(b.y0) - 1, math.floor(b.y1) + 2):
                        for x, y, n in cells.get((i, j), ()):
                            if n == nets.get(num):
                                continue
                            dx, dy = max(b.x0 - x, 0.0, x - b.x1), max(b.y0 - y, 0.0, y - b.y1)
                            if math.hypot(dx, dy) < keep:
                                return False
            return True

        inside = blk.box.grow(plan.grid_mm + 1e-6)     # the block outline is the person's intent

        def fits(r, rot, ox, oy):
            lb = self.local(r, side, rot)
            crt = Box(ox + lb.x0, oy + lb.y0, ox + lb.x1, oy + lb.y1)
            return inside.contains(crt) and self.grid.box_free(side, crt)

        left = []
        for r in rest:                                  # pass 1: two-pad parts on the via grid
            nets = self.pin_nets(r)
            pads0 = self.ctx.pads[r]
            if len(pads0) != 2 or len(nets) != 2 or not any(fields_box.contains(Box(*targets[r], *targets[r]))
                                                           for fields_box in fields):
                left.append(r)
                continue
            pa, pb = sorted(pads0)
            tx, ty = targets[r]
            cands = []
            for (sx, sy), sn in sites.items():
                for a, b in ((pa, pb), (pb, pa)):
                    if nets.get(a) != sn:
                        continue
                    for ux, uy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        if sites.get((round(sx + ux * pitch, 3), round(sy + uy * pitch, 3))) == nets.get(b):
                            cands.append((math.hypot(sx - tx, sy - ty), sx, sy, a, b, ux, uy))
            cands.sort()
            done = False
            for _d, sx, sy, a, b, ux, uy in cands[:200]:
                for rot in (0.0, 90.0, 180.0, 270.0):
                    pd = self.pad_boxes(r, side, rot, 0.0, 0.0)
                    (ax, ay, _), (bx, by, _) = pd[a], pd[b]
                    vx, vy = bx - ax, by - ay
                    if abs(vx * uy - vy * ux) > 1e-6 or vx * ux + vy * uy <= 0:
                        continue
                    ox, oy = sx - ax, sy - ay
                    if fits(r, rot, ox, oy) and pads_clear(self.pad_boxes(r, side, rot, ox, oy), nets):
                        self.commit(r, side, rot, ox, oy, note="via grid")
                        done = True
                        break
                if done:
                    break
            if not done:
                left.append(r)
        rest2 = []
        step = plan.bga_field_step_mm
        for r in sorted(left, key=lambda r: -self.ctx.keepout[r].area):   # pass 2: anywhere in a field
            nets = self.pin_nets(r)
            tx, ty = targets[r]
            if not any(f.grow(2.0).contains(Box(tx, ty, tx, ty)) for f in fields):
                rest2.append(r)
                continue
            cands = []
            for f in fields:
                nx, ny = int(f.w / step) + 1, int(f.h / step) + 1
                for i in range(nx):
                    for j in range(ny):
                        x, y = f.x0 + step * i, f.y0 + step * j
                        cands.append((math.hypot(x - tx, y - ty), x, y))
            cands.sort()
            done = False
            for _d, x, y in cands:
                for rot in (0.0, 90.0):
                    if fits(r, rot, x, y) and pads_clear(self.pad_boxes(r, side, rot, x, y), nets):
                        self.commit(r, side, rot, x, y, note="in ball field")
                        done = True
                        break
                if done:
                    break
            if not done:
                rest2.append(r)
        for f in fields:                                # the rest stays out of the ball fields
            self.grid.mark(side, f)
        return rest2

    # one block, one strategy
    def place_block(self, blk: Block, todo, strat) -> tuple:
        anchor, order, tmode, rots = strat
        point = isinstance(blk.anchor, (tuple, list))     # a declared point holds in every strategy
        base = _anchor_point(blk.box, blk.anchor if anchor == "own" or point else anchor)
        fails, main_failed = [], False
        self.ring = self.plan.escape_ring_mm if blk.escape_ring_mm is None else blk.escape_ring_mm
        actives = [r for r in todo if _active(r)]
        actives.sort(key=lambda r: (r != blk.main, -self.ctx.keepout[r].area if order == "big" else 0, r))
        for r in actives:
            if r == blk.main:
                mr = (blk.rotation,) if blk.rotation is not None else rots
                if not (self.try_place(r, blk.side, blk.box, base, rots=mr)
                        or self.try_place(r, blk.side, blk.box, base, 0.0, rots=mr)):
                    fails.append(r)
                    main_failed = True
            elif order == "prio":
                if not (self.try_place(r, blk.side, blk.box, base, self.plan.ic_clearance_mm)
                        or self.try_place(r, blk.side, blk.box, base)):
                    fails.append(r)
            elif not (self.try_place(r, blk.side, blk.box, base, rots=rots[:1])
                      or self.try_place(r, blk.side, blk.box, base, rots=rots[1:])):
                fails.append(r)
        rest = [r for r in todo if not _active(r)]
        if order == "prio":
            rest.sort(key=lambda r: (priority(self.d, r), self.ctx.keepout[r].area, r))
        else:
            # largest first, but the parts that must sit at their pin (series parts in a signal path, inductors,
            # ESD: priority 1) before all others in every order (placed by size, a SerDes link's AC caps came
            # 156th in their block, with the room at the PHY's pins long taken)
            # then power-stage parts and capacitors (2, 3) before the rest, so decoupling takes the spots at the pins
            # before dividers and pull-ups do (largest first had a 1,000-part board's median passive 10 mm away)
            rest[:] = fill_order(self.d, self.ctx.keepout, rest)
        main_xy = self.centre(blk.main) if blk.main in self.placed else None
        targets = {}
        for r in rest:
            if tmode == "fill" and not blk.under_bga:
                targets[r] = base
            else:
                # no owner (a part between two ICs, an AC coupling capacitor): the block's main part's pin on a
                # net they share, not the main part's centre (SerDes AC caps ended at the far end of their block)
                own = _owner(self.d, r) or blk.main
                targets[r] = self.pin_target(r, own) or (self.centre(own) if own in self.placed else None) \
                    or main_xy or base
        if blk.under_bga:
            rest = self.via_grid(blk, rest, targets)
        mate = self.pair_mates(rest)
        rest = _mates_together(rest, mate)
        for r in rest:
            tgt = targets[r]
            if r in mate and mate[r] in self.placed:
                # the other half of a differential pair's series parts goes beside its mate, not at its own pin:
                # aimed at their own pins, a SerDes link's two AC caps ended 11 mm apart once the IC's surroundings
                # filled up, and the pair cannot leave them together
                tgt = self.centre(mate[r])
            ok = (self.try_place(r, blk.side, blk.box, tgt, rots=rots[:1])
                  or self.try_place(r, blk.side, blk.box, tgt, rots=rots[1:])) if tmode == "fill" \
                else self.try_place(r, blk.side, blk.box, tgt)
            if not ok:
                fails.append(r)
        return fails, main_failed

    def place_copy(self, blk: Block, todo: list, template: Block, mapping: dict) -> list:
        """Put each part of a copy block where its template partner sits, shifted by the offset between the two
        boxes, same rotation and side, when that spot is inside the block and free (other parts, keep-outs,
        holes, and the other side under any through-hole pin). Returns the parts not placed that way."""
        dx, dy = blk.box.x0 - template.box.x0, blk.box.y0 - template.box.y0
        inside = blk.box.grow(self.plan.grid_mm + 1e-6)
        tin = template.box.grow(self.plan.grid_mm + 1e-6)
        left = []
        for r in sorted(todo, key=lambda q: (not _active(q), q)):
            t = mapping.get(r)
            p = self.placed.get(t) if t else None
            if p is None or p.side != blk.side or not tin.contains(self.crt[t]):
                left.append(r)
                continue
            x, y = p.x + dx, p.y + dy
            b = self.local(r, p.side, p.rotation)
            crt = Box(x + b.x0, y + b.y0, x + b.x1, y + b.y1)
            ok = inside.contains(crt) and self.grid.box_free(p.side, crt)
            if ok:
                i0, j0, i1, j1 = self.grid.cells(crt)
                ok = not self.grid.keepout_mask(p.side, self.ctx.height[r][0])[j0:j1, i0:i1].any()
            if ok:
                other = BOTTOM if p.side == TOP else TOP
                for pd in self.ctx.geom[r].pads:
                    if pd.through:
                        cx, cy = geo.transform(pd.x, pd.y, x, y, p.rotation, p.side == BOTTOM)
                        q = max(pd.drill, max(pd.w, pd.h)) / 2
                        if not self.grid.box_free(other, Box(cx - q, cy - q, cx + q, cy + q)):
                            ok = False
                            break
            if ok:
                self.commit(r, p.side, p.rotation, x, y, note="copy of %s" % t)
            else:
                left.append(r)
        return left

    def run(self, member: dict) -> tuple:
        plan = self.plan
        for ref, p in plan.fixed.items():
            self.commit(ref, p.side, p.rotation, p.x, p.y, locked=True, note="fixed")
        by_block = {}
        for r, b in member.items():
            if r not in plan.fixed:
                by_block.setdefault(b, []).append(r)
        overflow, too_small = [], []
        self.copies = {}
        # top blocks first, so the parts under a block find their owners already placed; a copy after its template
        order = sorted(by_block, key=lambda b: (plan.blocks[b].side == BOTTOM, bool(plan.blocks[b].copy_of), b))
        for name in order:
            blk = plan.blocks[name]
            todo = sorted(r for r in by_block[name] if r not in self.placed)
            if not todo:
                continue
            if blk.copy_of:
                tmpl = plan.blocks[blk.copy_of]
                mapping = match_copy(self.d, by_block.get(blk.copy_of, []), todo)
                left = self.place_copy(blk, todo, tmpl, mapping)
                self.copies[name] = {"copied": len(todo) - len(left), "placed_own": sorted(left)}
                todo = left               # the rest are placed as usual, round the copied parts
            if not todo:
                continue
            best = None
            for strat in STRATEGIES:
                snap = {s: self.grid.occ[s].copy() for s in (TOP, BOTTOM)}
                use = dict(self.pin_use)
                fails, main_failed = self.place_block(blk, todo, strat)
                score = (main_failed, round(sum(self.ctx.keepout[r].area for r in fails), 3), len(fails))
                state = {r: (self.placed.get(r), self.crt.get(r)) for r in todo}
                if best is None or score < best[0]:
                    best = (score, strat, {s: self.grid.occ[s].copy() for s in (TOP, BOTTOM)}, state,
                            fails, main_failed, dict(self.pin_use))
                if not fails:
                    break
                for s in (TOP, BOTTOM):
                    self.grid.occ[s][:] = snap[s]
                self.unplace(todo)
                self.pin_use = use
            score, strat, occ, state, fails, main_failed, use = best
            for s in (TOP, BOTTOM):
                self.grid.occ[s][:] = occ[s]
            self.unplace(todo)
            for r, (pl, crt) in state.items():
                if pl is not None:
                    self.placed[r], self.crt[r] = pl, crt
            self.pin_use = use
            blk.note = blk.note or ""
            self._strategy = getattr(self, "_strategy", {})
            self._strategy[name] = strat
            if main_failed:
                too_small.append(name)
            overflow += fails
        # overflow: outside every block, same side, then the other side, then inside other blocks
        m = plan.edge_margin_mm
        whole = Box(m, m, self.board.width_mm - m, self.board.height_mm - m)
        unplaced = []
        for r in overflow:
            if r in self.placed:
                continue
            blk = plan.blocks[member[r]]
            own = _owner(self.d, r)
            tgt = (self.pin_target(r, own) if own else None) or _anchor_point(blk.box, "c")
            side, other = blk.side, (BOTTOM if blk.side == TOP else TOP)
            ok = self.try_place(r, side, whole, tgt, outside_except=blk.name)
            if not ok and self.ctx.height[r][0] <= plan.other_side_max_height_mm:
                ok = self.try_place(r, other, whole, tgt, outside_except="")
            if not ok:
                ok = self.try_place(r, side, whole, tgt)
            if not ok:
                unplaced.append(r)
        return [r for r in overflow if r not in unplaced], unplaced, too_small


SWAP_ROUNDS = 8


def swap_twins(design, ctx: LayoutContext, placed: dict, member: dict, crt: dict = None, skip_blocks=()) -> int:
    """Exchange the places of identical parts on lines to a connector (same footprint, same block, same side)
    wherever that shortens the way from each to its connector pins.  Parts are placed one by one, each at the
    free spot nearest its target, so a part placed early can take the spot another one needed (ten identical ESD parts along a
    connector, each ending up under someone else's pins); identical parts swap without changing what is
    occupied.  Cost of a part at a place: per signal net (ground and rails left out), the distance from its pad
    on that net to the nearest pad of the net on a connector, or on any other part where no connector is on it.  Returns the number of swaps."""
    def pad_xy(ref, pl, pin):
        pad = ctx.pads[ref].get(pin)
        return geo.transform(pad.x, pad.y, pl.x, pl.y, pl.rotation, pl.flipped) if pad is not None else None

    nets = {}
    for ref in placed:
        # signal nets only: on a rail with dozens of pads the nearest one says nothing about where a part belongs
        nets[ref] = [(c.pin, n.name) for n in design.nets_on(ref).values()
                     if not _ground(n.name) and len(n.connections) <= 12 for c in n.connections if c.ref == ref]

    def cost(ref, pl):
        total = 0.0
        for pin, net in nets[ref]:
            me = pad_xy(ref, pl, pin)
            if me is None:
                continue
            conns = [c for c in design.nets[net].connections if c.ref != ref and c.ref in placed]
            # a net that reaches a connector: the connector's pin (where a line's ESD, filter or termination
            # belongs), not a pin further in
            conn = [c for c in conns if _is_connector_ref(design, c.ref)]
            others = [pad_xy(c.ref, placed[c.ref], c.pin) for c in (conn or conns)]
            others = [q for q in others if q is not None]
            if others:
                total += min(math.hypot(q[0] - me[0], q[1] - me[1]) for q in others)
        return total

    groups = {}
    for ref, pl in placed.items():
        if pl.locked or ref not in member or member[ref] in skip_blocks or pl.note == "via grid" or not nets[ref]:
            continue
        # only parts on a line to a connector (ESD, filters, terminations): elsewhere the placer's own target, the
        # pin the part serves, is the better measure and a swap would trade it away
        if not any(_is_connector_ref(design, c.ref) for _, n in nets[ref] for c in design.nets[n].connections
                   if c.ref != ref):
            continue
        inst = design.instances[ref]
        key = (member[ref], pl.side, inst.footprint or inst.part.footprint)
        groups.setdefault(key, []).append(ref)
    swaps = 0
    for refs in groups.values():
        if len(refs) < 2:
            continue
        # bounded: a pair's cost depends on where the other members are (a net without a connector measures to
        # its other parts), so the sum is not monotone and an unbounded loop cycled for good (7 h, 2026-11)
        improved, rounds = True, 0
        while improved and rounds < SWAP_ROUNDS:
            improved, rounds = False, rounds + 1
            for i in range(len(refs)):
                for j in range(i + 1, len(refs)):
                    a, b = refs[i], refs[j]
                    pa, pb = placed[a], placed[b]
                    now = cost(a, pa) + cost(b, pb)
                    na = Placement(a, pb.x, pb.y, pb.rotation, pb.side, note=pb.note)
                    nb = Placement(b, pa.x, pa.y, pa.rotation, pa.side, note=pa.note)
                    placed[a], placed[b] = na, nb
                    if cost(a, na) + cost(b, nb) < now - 0.05:
                        swaps += 1
                        improved = True
                        if crt is not None and a in crt and b in crt:
                            crt[a], crt[b] = crt[b], crt[a]
                    else:
                        placed[a], placed[b] = pa, pb
    return swaps


SUPPORT_SWAP_MM = 30.0      # farthest apart two parts may be to exchange places
SUPPORT_SWAP_S = 120.0      # time budget for the whole pass


def swap_supports(design, ctx: LayoutContext, placed: dict, crt: dict = None, skip_refs=(), max_mm=SUPPORT_SWAP_MM,
                  budget_s=SUPPORT_SWAP_S, member: dict = None) -> dict:
    """Exchange the places of passive parts with the same footprint on the same side wherever that brings them
    closer to the pins they connect to. Parts are placed largest first, each at the free spot nearest its target, so
    the small parts take whatever is left: on a 1,000-part board the median resistor or capacitor ended 9-10 mm from
    the pin it serves, though most sat in the right block. Swapping identical footprints changes nothing that is
    occupied, so no legality is at stake, provided the two parts also share their block (``member``: a part never
    leaves its block's box) and their height (a taller part never lands in a height-limited keep-out).

    Cost of a part: per net (ground left out), the distance from its pad to the nearest other pad on the net; on a
    net of more than 12 pads (a rail), to its owner's pad on that net only (decoupling at the pin it serves), or
    nothing if the owner has none. A swap is kept only if the summed cost of the two parts and of every part whose
    cost they change (the other parts on their small nets) falls: the sum then falls with every swap, so the pass
    ends (pairwise costs alone cycled for 7 hours in swap_twins, 2026-11). Returns {"swaps", "rounds", "before",
    "after", "timed_out"} (costs in mm)."""
    import time
    t0 = time.time()

    def pad_xy(ref, pl, pin):
        pad = ctx.pads[ref].get(pin)
        return geo.transform(pad.x, pad.y, pl.x, pl.y, pl.rotation, pl.flipped) if pad is not None else None

    owner = {}
    terms = {}          # ref -> [(my pin, net, others: [(ref, pin)])]
    for ref in placed:
        if _active(ref):
            continue
        own = _owner(design, ref)
        owner[ref] = own
        t = []
        for n in design.nets_on(ref).values():
            if _ground(n.name):
                continue
            mine = [c.pin for c in n.connections if c.ref == ref]
            if len(n.connections) <= 12:
                others = [(c.ref, c.pin) for c in n.connections if c.ref != ref and c.ref in placed]
            else:
                others = [(c.ref, c.pin) for c in n.connections if c.ref == own and own in placed]
            if others:
                t += [(p, n.name, others) for p in mine]
        terms[ref] = t
    # who depends on whom: a part's cost changes when a part on one of its small nets moves
    deps = {}
    for ref, t in terms.items():
        for _p, _n, others in t:
            for o, _ in others:
                deps.setdefault(o, set()).add(ref)

    def cost(ref):
        total = 0.0
        pl = placed[ref]
        for pin, _n, others in terms.get(ref, ()):
            me = pad_xy(ref, pl, pin)
            if me is None:
                continue
            best = None
            for o, op in others:
                q = pad_xy(o, placed[o], op)
                if q is not None:
                    dd = math.hypot(q[0] - me[0], q[1] - me[1])
                    best = dd if best is None or dd < best else best
            total += best or 0.0
        return total

    groups = {}
    for ref, pl in placed.items():
        if ref in skip_refs or pl.locked or pl.note == "via grid" or not terms.get(ref):
            continue
        inst = design.instances[ref]
        h = round(float((getattr(ctx, "height", {}).get(ref) or (0.0,))[0]), 2)
        groups.setdefault(((member or {}).get(ref), pl.side, inst.footprint or inst.part.footprint, h), []).append(ref)
    before = sum(cost(r) for g in groups.values() for r in g)
    swaps = rounds = 0
    timed_out = False
    improved = True
    while improved and not timed_out:
        improved, rounds = False, rounds + 1
        for refs in groups.values():
            for i in range(len(refs)):
                if time.time() - t0 > budget_s:
                    timed_out = True
                    break
                a = refs[i]
                for j in range(i + 1, len(refs)):
                    b = refs[j]
                    pa, pb = placed[a], placed[b]
                    if abs(pa.x - pb.x) > max_mm or abs(pa.y - pb.y) > max_mm:
                        continue
                    affected = {a, b} | deps.get(a, set()) | deps.get(b, set())
                    now = sum(cost(r) for r in affected)
                    placed[a] = Placement(a, pb.x, pb.y, pb.rotation, pb.side, note=pb.note)
                    placed[b] = Placement(b, pa.x, pa.y, pa.rotation, pa.side, note=pa.note)
                    if sum(cost(r) for r in affected) < now - 0.05:
                        swaps += 1
                        improved = True
                        if crt is not None and a in crt and b in crt:
                            crt[a], crt[b] = crt[b], crt[a]
                    else:
                        placed[a], placed[b] = pa, pb
            if timed_out:
                break
    after = sum(cost(r) for g in groups.values() for r in g)
    return {"swaps": swaps, "rounds": rounds, "before": round(before, 1), "after": round(after, 1),
            "timed_out": timed_out}


def place_blocks(design, plan: BlockPlan, board: Board, ctx: LayoutContext = None) -> tuple:
    """Place a design into a declared floorplan.  Returns (Layout, BlockReport).

    Raises ValueError when the plan itself is wrong (unknown refs, a part in two blocks, a bad side or
    anchor): a plan that silently does something else is worse than none.
    """
    problems = plan.validate(design)
    if problems:
        raise ValueError("block plan: " + "; ".join(problems))
    rep = BlockReport()
    # declared blocks per part, a support block counting as part of the blocks it serves
    parents = {}
    for blk in plan.blocks.values():
        if blk.support_block and blk.support_block != blk.name:
            parents.setdefault(blk.support_block, set()).add(blk.name)
    decl = {}
    for blk in plan.blocks.values():
        for r in ((blk.main,) if blk.main else ()) + tuple(blk.refs):
            decl[r] = {blk.name} | parents.get(blk.name, set())
    rep.owners_balanced = assign_owners(design, decl)
    ctx = ctx or LayoutContext(design, board)
    member, unassigned = membership(design, ctx, plan)
    rep.unassigned = unassigned
    pl = _Placer(design, ctx, plan, board)
    overflow, unplaced, too_small = pl.run(member)
    rep.overflow, rep.unplaced = overflow, unplaced

    # unassigned parts: next to the parts they connect to, outside the blocks
    m = plan.edge_margin_mm
    whole = Box(m, m, board.width_mm - m, board.height_mm - m)
    for r in unassigned:
        pts = [pl.centre(c.ref) for n in design.nets_on(r).values() if not _ground(n.name)
               for c in n.connections if c.ref in pl.crt]
        tgt = (sum(x for x, _ in pts) / len(pts), sum(y for _, y in pts) / len(pts)) if pts \
            else (board.width_mm / 2, board.height_mm / 2)
        if not (pl.try_place(r, TOP, whole, tgt, outside_except="") or pl.try_place(r, TOP, whole, tgt)
                or pl.try_place(r, BOTTOM, whole, tgt)):
            rep.unplaced.append(r)

    # not under the BGAs: there a pad may sit on a fan-out via site of its own net, which its twin's net is not;
    # not in repeated channels either, which must stay identical to each other
    rep.copies = getattr(pl, "copies", {})
    repeated = {n for n, b in plan.blocks.items() if b.copy_of} | {b.copy_of for b in plan.blocks.values() if b.copy_of}
    rep.twin_swaps = swap_twins(design, ctx, pl.placed, member, pl.crt,
                                skip_blocks={n for n, b in plan.blocks.items() if b.under_bga} | repeated)
    # every passive towards the pins it serves; not under BGAs (via grid) nor in repeated channels (kept identical)
    keep = {n for n, b in plan.blocks.items() if b.under_bga} | repeated
    rep.support_swaps = (swap_supports(design, ctx, pl.placed, pl.crt, member=member,
                                       skip_refs={r for r, b in member.items() if b in keep})
                         if plan.support_swaps else {"swaps": 0, "skipped": "support_swaps off (opt-in)"})

    for name, blk in plan.blocks.items():
        refs = [r for r, b in member.items() if b == name]
        inside = [r for r in refs if r in pl.crt and blk.box.grow(plan.grid_mm + 1e-6).contains(pl.crt[r])]
        area = sum(ctx.keepout[r].area for r in refs)
        rep.blocks[name] = {
            "side": blk.side, "area_mm2": round(blk.box.area, 1), "parts": len(refs), "inside": len(inside),
            "fill": round(area / blk.box.area, 3) if blk.box.area else None,
            "main_did_not_fit": name in too_small,
            "strategy": "/".join(str(x) for x in getattr(pl, "_strategy", {}).get(name, ()))}

    rep.pin_distance = pin_distances(design, ctx, pl.placed)
    layout = Layout(design_name=design.name, board=board, placements=dict(pl.placed), stage="blocks")
    layout.metrics["blocks"] = rep.summary()
    layout.provenance["placement"] = "bdgen.layout.blocks: declared floorplan, block-first"
    return layout, rep


def pin_distances(design, ctx: LayoutContext, placements: dict) -> dict:
    """The acceptance measure, for any layout: {support ref: (owner, owner pin, mm)} -- the shortest
    straight distance from one of the support part's pads to its owner's pad on the same net (ground
    left out).  Owners must be resolved (``decouples``) beforehand, e.g. by :func:`assign_owners`."""
    out = {}
    for r in design.instances:
        if _active(r) or r not in placements:
            continue
        own = _owner(design, r)
        if not own or own not in placements:
            continue
        best = None
        p, q = placements[r], placements[own]
        for n in design.nets_on(r).values():
            if _ground(n.name):
                continue
            theirs = [c for c in n.connections if c.ref == own]
            for a in (c for c in n.connections if c.ref == r):
                pa = ctx.pads[r].get(a.pin)
                if pa is None:
                    continue
                ax, ay = geo.transform(pa.x, pa.y, p.x, p.y, p.rotation, p.flipped)
                for b in theirs:
                    pb = ctx.pads[own].get(b.pin)
                    if pb is None:
                        continue
                    bx, by = geo.transform(pb.x, pb.y, q.x, q.y, q.rotation, q.flipped)
                    dd = math.hypot(ax - bx, ay - by)
                    if best is None or dd < best[2]:
                        best = (own, b.pin, round(dd, 2))
        if best:
            out[r] = best
    return out


_PALETTE = ("#4e79a7", "#f28e2b", "#59a14f", "#e15759", "#76b7b2", "#edc948", "#b07aa1", "#ff9da7",
            "#9c755f", "#bab0ac")


def render_svg(layout: Layout, ctx: LayoutContext, plan: BlockPlan, side: str, member: dict = None,
               scale: float = 8.0) -> str:
    """One side of a block placement as SVG, for review by eye: the board outline, keep-outs (hatched),
    blocks (outlined, named), parts (courtyards filled in their block's colour, overflowing parts red,
    references on the larger ones).  The bottom side is drawn as seen from the top."""
    W, H = layout.board.width_mm, layout.board.height_mm
    s = scale
    colour = {n: _PALETTE[i % len(_PALETTE)] for i, n in enumerate(sorted(plan.blocks))}
    out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="-8 -8 %.1f %.1f" font-family="sans-serif">'
           % (W * s + 16, H * s + 16),
           '<defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" '
           'patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="6" stroke="#999" stroke-width="1.5"/>'
           '</pattern></defs>',
           '<rect x="0" y="0" width="%.1f" height="%.1f" fill="#fbfbf8" stroke="#333" stroke-width="2"/>'
           % (W * s, H * s)]

    def rect(b, **kw):
        attrs = " ".join('%s="%s"' % (k.replace("_", "-"), v) for k, v in kw.items())
        return '<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" %s/>' % (b.x0 * s, b.y0 * s, b.w * s, b.h * s,
                                                                             attrs)
    for x, y, r in plan.holes:
        out.append('<circle cx="%.1f" cy="%.1f" r="%.1f" fill="none" stroke="#333"/>' % (x * s, y * s, r * s))
    for k in plan.keepouts:
        if k.side in (side, "both"):
            out.append(rect(k.box, fill="url(#hatch)", fill_opacity="0.6" if k.max_height_mm else "1",
                            stroke="#999"))
    for n, b in sorted(plan.blocks.items()):
        if b.side == side:
            out.append(rect(b.box, fill=colour[n], fill_opacity="0.08", stroke=colour[n], stroke_width="1.5",
                            stroke_dasharray="4 2" if b.max_height_mm is not None else "none"))
            out.append('<text x="%.1f" y="%.1f" font-size="11" fill="%s">%s</text>'
                       % (b.box.x0 * s + 2, b.box.y0 * s + 11, colour[n], n))
    for ref, p in sorted(layout.placements.items()):
        if p.side != side:
            continue
        box = ctx.keepout_box(p)
        blk = (member or {}).get(ref)
        inside = blk in plan.blocks and plan.blocks[blk].box.grow(plan.grid_mm + 1e-6).contains(box)
        fill = colour.get(blk, "#888") if (inside or blk is None or p.locked) else "#d62728"
        out.append(rect(box, fill=fill, fill_opacity="0.55", stroke="#222", stroke_width="0.4"))
        if box.w * box.h >= 6.0:
            fs = max(min(box.w, box.h) * s * 0.35, 5)
            out.append('<text x="%.1f" y="%.1f" font-size="%.1f" text-anchor="middle" fill="#111">%s</text>'
                       % (box.cx * s, box.cy * s + fs / 3, fs, ref))
    out.append('<text x="0" y="%.1f" font-size="12" fill="#333">%s side%s</text>'
               % (H * s + 6, side, " (seen from the top)" if side == BOTTOM else ""))
    out.append("</svg>")
    return "\n".join(out)


def bga_site_conflicts(design, ctx: LayoutContext, plan: BlockPlan, placements: dict) -> dict:
    """{BGA ref: [parts on the other side whose pads come closer than via radius + clearance to a fan-out
    via site of another net]} for every BGA named in a block's ``under_bga``: the parts that would stop a
    ball from escaping. A measure for any layout."""
    pl = _Placer(design, ctx, plan, Board(1.0, 1.0))
    pl.placed = dict(placements)
    keep = plan.bga_keep_mm
    out = {}
    bgas = {g for b in plan.blocks.values() for g in b.under_bga if g in placements}
    for g in sorted(bgas):
        sites, field, _ = pl.bga_sites(g)
        other = BOTTOM if placements[g].side == TOP else TOP
        bad = []
        for r, p in placements.items():
            if r == g or p.side != other:
                continue
            nets = pl.pin_nets(r)
            for num, (_x, _y, b) in pl.pad_boxes(r, p.side, p.rotation, p.x, p.y).items():
                if b.x1 < field.x0 or b.x0 > field.x1 or b.y1 < field.y0 or b.y0 > field.y1:
                    continue
                if any(n != nets.get(num) and math.hypot(max(b.x0 - x, 0.0, x - b.x1), max(b.y0 - y, 0.0, y - b.y1))
                       < keep for (x, y), n in sites.items()):
                    bad.append(r)
                    break
        out[g] = sorted(bad)
    return out


# ---------------------------------------------------------------------------- plan from data

_BLOCK_KEYS = ("box_mm", "side", "main", "anchor", "refs", "rotation", "support_block", "max_height_mm",
               "under_bga", "escape_ring_mm", "copy_of", "note")


def plan_from_dict(doc: dict) -> BlockPlan:
    """A plan from data (a YAML section), every key checked:

    .. code-block:: yaml

        blocks:
          soc: {box_mm: [20, 20, 45, 45], side: top, main: U1, anchor: c, support_block: soc_bottom}
          soc_bottom: {box_mm: [20, 20, 45, 45], side: bottom}
        keepouts:
          - {box_mm: [0, 0, 10, 10], side: both, max_height_mm: 0, note: mounting}
        holes: [[3.2, 3.2, 3.0]]
        settings: {clearance_mm: 0.25}
    """
    unknown = sorted(set(doc) - {"blocks", "keepouts", "holes", "settings"})
    if unknown:
        raise ValueError("block plan: unknown section(s) %s" % ", ".join(unknown))
    blocks = {}
    for name, b in (doc.get("blocks") or {}).items():
        bad = sorted(set(b) - set(_BLOCK_KEYS))
        if bad:
            raise ValueError("block %s: unknown key(s) %s" % (name, ", ".join(bad)))
        x0, y0, x1, y1 = (float(v) for v in b["box_mm"])
        blocks[name] = Block(name, Box(x0, y0, x1, y1), side=b.get("side", TOP), main=b.get("main", ""),
                             anchor=(tuple(float(v) for v in b["anchor"]) if isinstance(b.get("anchor"), list)
                                     else b.get("anchor", "c")), refs=tuple(b.get("refs", ())),
                             rotation=b.get("rotation"), support_block=b.get("support_block", ""),
                             max_height_mm=b.get("max_height_mm"), under_bga=tuple(b.get("under_bga", ())),
                             escape_ring_mm=b.get("escape_ring_mm"), copy_of=b.get("copy_of", ""),
                             note=b.get("note", ""))
    keepouts = []
    for k in doc.get("keepouts") or ():
        x0, y0, x1, y1 = (float(v) for v in k["box_mm"])
        keepouts.append(Keepout(Box(x0, y0, x1, y1), k.get("side", "both"), float(k.get("max_height_mm", 0.0)),
                                k.get("note", "")))
    plan = BlockPlan(blocks, keepouts, holes=[tuple(float(v) for v in h) for h in doc.get("holes") or ()])
    for k, v in (doc.get("settings") or {}).items():
        if not hasattr(plan, k) or k in ("blocks", "keepouts", "fixed", "holes"):
            raise ValueError("block plan: unknown setting %s" % k)
        setattr(plan, k, float(v))
    return plan
