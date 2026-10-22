"""Power tree rules: sourcing, tolerance, budget and sequencing.

This is where a device swap most often goes wrong, so the checks are strict:
a device's declared rail set must be fully satisfied, at the right voltage,
within the source's current capability, in the vendor's power-up order.
"""
from __future__ import annotations

import re

from bdgen.model import PinType, Severity
from bdgen.rules import Rule


def _is_gnd_name(name: str) -> bool:
    n = (name or "").upper()
    return n.startswith("GND") or n in ("VSS", "AGND", "DGND", "PGND",
                                        "EARTH", "VSSA")


class RailHasSource(Rule):
    id = "power.rail_source"
    description = "Every rail must be produced by something"

    def check(self, design, ctx):
        for rail in design.rails.values():
            if rail.kind == "input":
                continue
            if not rail.source_ref:
                yield self.err("rail %s (%.3g V) has no source"
                               % (rail.name, rail.voltage),
                               nets=(rail.name,),
                               fix={"action": "add_regulator",
                                    "rail": rail.name,
                                    "voltage": rail.voltage})
            elif rail.source_ref not in design.instances:
                yield self.err("rail %s names source %s which is not placed"
                               % (rail.name, rail.source_ref),
                               nets=(rail.name,), refs=(rail.source_ref,))


class RailTreeConsistent(Rule):
    id = "power.rail_tree"
    description = "Rail parents must exist and must be higher voltage"

    def check(self, design, ctx):
        for rail in design.rails.values():
            if not rail.parent:
                continue
            parent = design.rails.get(rail.parent)
            if parent is None:
                yield self.err("rail %s has unknown parent %s"
                               % (rail.name, rail.parent), nets=(rail.name,))
                continue
            if rail.kind in ("ldo", "linear") and parent.voltage <= rail.voltage:
                yield self.err(
                    "LDO rail %s (%.3g V) cannot be derived from %s (%.3g V)"
                    % (rail.name, rail.voltage, parent.name, parent.voltage),
                    nets=(rail.name, parent.name),
                    fix={"action": "raise_parent_voltage", "rail": rail.name})
            elif (rail.kind in ("ldo", "linear")
                  and parent.voltage - rail.voltage < 0.3):
                yield self.warn(
                    "LDO %s has only %.3g V headroom from %s; check dropout"
                    % (rail.name, parent.voltage - rail.voltage, parent.name),
                    nets=(rail.name,))

        # cycle detection
        for name in design.rails:
            seen, cur, hops = set(), name, 0
            while cur and hops < 32:
                if cur in seen:
                    yield self.err("power tree cycle through %s" % cur,
                                   nets=(cur,))
                    break
                seen.add(cur)
                r = design.rails.get(cur)
                cur = r.parent if r else ""
                hops += 1


class DeviceRailsSatisfied(Rule):
    id = "power.device_rails"
    description = "Each device's declared supply requirements must be met"

    def check(self, design, ctx):
        for ref, inst in design.instances.items():
            required = inst.part.rails
            if not required:
                continue
            for rail_name, spec in required.items():
                if spec.get("optional_if") in ctx.get("device_options", {}).get(ref, ()):
                    continue
                pins = inst.part.power_pins(rail_name)
                if not pins:
                    # The part model declares a supply requirement that no pin
                    # claims.  Skipping it silently means the requirement is
                    # never checked at all -- a 3.3 V part wired to 1.8 V then
                    # reads clean.  Say so instead.
                    yield self.warn(
                        "%s (%s): declares supply %s but no pin carries that "
                        "supply name, so its voltage cannot be checked"
                        % (ref, inst.part.key, rail_name), refs=(ref,),
                        fix={"action": "fix_part_rail_name", "ref": ref,
                             "part": inst.part.key, "supply": rail_name,
                             "pin_supplies": sorted(
                                 {p.supply for p in inst.part.pins
                                  if p.supply})})
                    continue
                found = {}
                for p in pins:
                    n = design.net_of(ref, p.number)
                    if n is not None:
                        found[n.name] = n
                nets = list(found.values())
                if not nets:
                    yield self.err(
                        "%s: supply %s (%s) not connected"
                        % (ref, rail_name, spec.get("description", "")),
                        refs=(ref,),
                        fix={"action": "connect_supply", "ref": ref,
                             "supply": rail_name,
                             "voltage": spec.get("nominal")})
                    continue
                if len(nets) > 1:
                    yield self.err(
                        "%s: supply %s split across nets %s"
                        % (ref, rail_name, sorted(found)),
                        refs=(ref,), nets=tuple(sorted(found)))
                    continue
                net = nets[0]
                nominal = spec.get("nominal")
                if nominal is None or net.voltage is None:
                    continue
                lo = spec.get("min", nominal * 0.95)
                hi = spec.get("max", nominal * 1.05)
                if not (lo <= net.voltage <= hi):
                    yield self.err(
                        "%s: supply %s needs %.4g V (%.4g-%.4g) but %s is %.4g V"
                        % (ref, rail_name, nominal, lo, hi, net.name,
                           net.voltage),
                        refs=(ref,), nets=(net.name,),
                        fix={"action": "retarget_rail", "ref": ref,
                             "supply": rail_name, "required_v": nominal})


class PowerBudget(Rule):
    id = "power.budget"
    description = "Declared loads must fit inside each rail's capability"

    #: assumed switching-converter efficiency when reflecting load upstream
    DCDC_EFFICIENCY = 0.90

    def check(self, design, ctx):
        direct = {}
        for load in design.loads:
            direct[load.rail] = direct.get(load.rail, 0.0) + load.current_ma

        # A load naming a rail that is not in the tree is not "zero current",
        # it is current that vanished.  Only rails get summed below, so a
        # renamed or misspelt rail takes its whole draw off the books with no
        # message at all.
        for name in sorted(set(direct) - set(design.rails)):
            movers = sorted({l.ref for l in design.loads if l.rail == name})
            yield self.err(
                "%.0f mA of load is declared on %r, which is not a rail in "
                "the power tree; it is counted against nothing"
                % (direct[name], name), nets=(name,), refs=tuple(movers[:8]),
                fix={"action": "retarget_load", "rail": name,
                     "known_rails": sorted(design.rails),
                     "refs": movers},
                data={"orphan_ma": round(direct[name], 1)})

        # Every part model carries its own datasheet current per supply.  The
        # budget only ever sums hand-declared loads, so a part that is placed
        # and wired but never passed to load() draws nothing at all as far as
        # this rule is concerned.  Compare the two.
        declared_by_ref = {}
        for load in design.loads:
            declared_by_ref[load.ref] = (declared_by_ref.get(load.ref, 0.0)
                                         + load.current_ma)
        for ref, inst in sorted(design.instances.items()):
            if inst.dnp:
                continue
            sheet = sum((spec.get("current_ma") or 0.0)
                        for spec in (inst.part.rails or {}).values())
            if not sheet:
                continue
            got = declared_by_ref.get(ref, 0.0)
            if got + 0.5 < sheet:
                yield self.warn(
                    "%s (%s) declares %.0f mA of load but its part model "
                    "quotes %.0f mA across its supplies; %.0f mA is missing "
                    "from the budget" % (ref, inst.part.key, got, sheet,
                                         sheet - got),
                    refs=(ref,),
                    fix={"action": "declare_load", "ref": ref,
                         "missing_ma": round(sheet - got, 1),
                         "per_supply": {k: v.get("current_ma")
                                        for k, v in inst.part.rails.items()
                                        if v.get("current_ma")}},
                    data={"declared_ma": round(got, 1),
                          "datasheet_ma": round(sheet, 1)})

        children = {}
        for r in design.rails.values():
            if r.parent:
                children.setdefault(r.parent, []).append(r)

        # A rail carries its own loads plus everything downstream of it, so
        # the tree has to be summed leaves-first.  Walking the dict in
        # insertion order silently under-counts every upstream rail.
        totals = {}

        def total(name, seen=()):
            if name in totals:
                return totals[name]
            if name in seen:                       # cycle; rail_tree reports it
                return direct.get(name, 0.0)
            rail = design.rails.get(name)
            acc = direct.get(name, 0.0)
            for child in children.get(name, ()):
                sub = total(child.name, seen + (name,))
                if (child.kind == "dcdc" and child.voltage and rail
                        and rail.voltage):
                    # a converter draws input current in proportion to the
                    # power it delivers; magnitudes, so an inverting rail
                    # still costs its parent something
                    sub = (sub * abs(child.voltage) / abs(rail.voltage)
                           / self.DCDC_EFFICIENCY)
                # an LDO or a pass switch draws what it delivers, 1:1
                acc += abs(sub)
            totals[name] = acc
            return acc

        for name in design.rails:
            total(name)

        for name, rail in sorted(design.rails.items()):
            draw = totals.get(name, 0.0)
            if not rail.budget_ma:
                if draw:
                    yield self.info(
                        "rail %s draws %.0f mA; no budget declared"
                        % (name, draw), nets=(name,),
                        data={"draw_ma": round(draw, 1)})
                continue
            util = draw / rail.budget_ma
            payload = {"draw_ma": round(draw, 1),
                       "budget_ma": rail.budget_ma,
                       "utilisation": round(util, 3),
                       "direct_ma": round(direct.get(name, 0.0), 1),
                       "downstream_ma": round(draw - direct.get(name, 0.0), 1)}
            if util > 1.0:
                yield self.err(
                    "rail %s over budget: %.0f mA drawn vs %.0f mA available"
                    % (name, draw, rail.budget_ma), nets=(name,),
                    fix={"action": "increase_rail_capacity", "rail": name,
                         "needed_ma": round(draw, 1)},
                    data=payload)
            elif util > 0.85:
                yield self.warn(
                    "rail %s at %.0f%% of budget (%.0f/%.0f mA); little margin"
                    % (name, util * 100, draw, rail.budget_ma), nets=(name,),
                    data=payload)
            else:
                yield self.info(
                    "rail %s at %.0f%% of budget (%.0f/%.0f mA)"
                    % (name, util * 100, draw, rail.budget_ma), nets=(name,),
                    data=payload)


class PowerSequencing(Rule):
    id = "power.sequencing"
    description = "Device power-up order must be enforceable by the design"

    def check(self, design, ctx):
        for ref, inst in design.instances.items():
            groups: dict = {}
            for rail_name, spec in (inst.part.rails or {}).items():
                grp = spec.get("sequence_group")
                if grp is None:
                    continue
                pins = inst.part.power_pins(rail_name)
                if not pins:
                    continue
                net = design.net_of(ref, pins[0].number)
                if net is None:
                    continue
                groups.setdefault(grp, []).append((rail_name, net.name))

            if len(groups) < 2:
                continue
            ordered = sorted(groups)
            for a, b in zip(ordered, ordered[1:]):
                for _, net_a in groups[a]:
                    for _, net_b in groups[b]:
                        if net_a == net_b:
                            # both device supplies share one board rail, so
                            # there is nothing to sequence between them
                            continue
                        ra = design.rails.get(net_a)
                        rb = design.rails.get(net_b)
                        if ra is None or rb is None:
                            continue
                        if ra.sequence_group >= rb.sequence_group:
                            yield self.err(
                                "%s requires %s before %s, but the power tree "
                                "sequences them %d then %d"
                                % (ref, net_a, net_b, ra.sequence_group,
                                   rb.sequence_group),
                                refs=(ref,), nets=(net_a, net_b),
                                fix={"action": "set_sequence_group",
                                     "rail": net_b,
                                     "after": net_a})

        # A design with more than two sequenced rails wants a real sequencer.
        seq_rails = [r for r in design.rails.values() if r.sequence_group > 0]
        has_sequencer = any(
            i.part.attributes.get("sequencer") for i in design.instances.values())
        if len(seq_rails) >= 2 and not has_sequencer:
            yield self.warn(
                "%d rails carry sequencing constraints but no sequencer or "
                "PMIC is placed; enable pins must be daisy-chained"
                % len(seq_rails),
                fix={"action": "add_sequencer"})


class GroundPresent(Rule):
    id = "power.ground"
    description = "A ground net must exist and be widely connected"

    def check(self, design, ctx):
        gnd = None
        for name in ("GND", "GNDA", "AGND", "VSS", "0"):
            if name in design.nets:
                gnd = design.nets[name]
                break
        if gnd is None:
            yield self.err("no ground net found (looked for GND/VSS/AGND)",
                           fix={"action": "add_net", "net": "GND"})
            return
        refs = {c.ref for c in gnd.connections}
        # A resistor between two signals has no business touching ground; the
        # rule is here to catch a floating IC.
        #
        # An inverting converter is the one legitimate exception, and it is a
        # real one rather than a convenience: the part's GND pin *is* its
        # negative output, which is what makes the topology inverting, and
        # tying it to board ground instead would short the rail. So a part
        # whose library entry declares `negative_output` is exempt -- but only
        # if its GND pin actually reaches a rail whose voltage is negative,
        # because the exemption must not also excuse a part that was simply
        # left unwired.
        def _inverting(ref, inst):
            if not inst.part.attributes.get("negative_output"):
                return False
            for pin in inst.part.pins:
                if (pin.name or "").upper() not in ("GND", "VSS"):
                    continue
                net = design.net_of(ref, pin.number)
                if net is None:
                    continue
                rail = design.rails.get(net.name)
                if rail is not None and rail.voltage < 0:
                    return True
            return False

        floating = [r for r, i in design.instances.items()
                    if r not in refs
                    and any(p.type is PinType.POWER_IN for p in i.part.pins)
                    and not _inverting(r, i)]
        if floating:
            yield self.warn(
                "%d instance(s) have no connection to %s"
                % (len(floating), gnd.name),
                refs=tuple(sorted(floating)[:10]), nets=(gnd.name,))


#: Pin-name prefixes that mark a regulator's *input* rather than its output.
#: Matched as a prefix, and checked against the pin name rather than its type,
#: because a switcher's input and output pins are both POWER_IN/POWER_OUT
#: depending on how the symbol was drawn and several vendor symbols get it
#: wrong in both directions.
#:
#: Prefixes, not substrings. A first version used substrings including a bare
#: "IN", and matched the MCP16502's ``nINTO`` -- an open-drain interrupt
#: *output* -- as a power input, which put ``PMIC_INT_N`` in the list of rails
#: the PMIC draws power from. A rule that reports a signal net as a supply is
#: worse than no rule, because the first thing a reader does is stop trusting
#: the rest of its output.
_INPUT_PIN_PREFIXES = ("PVIN", "AVIN", "SVIN", "LVIN", "VCCIN", "VIN", "VDDIN")

#: Exact names that are inputs on simple two-terminal regulators.
_INPUT_PIN_EXACT = ("IN", "VI")

#: Prefixes and fragments that mark something that is definitely not an input:
#: outputs, switching nodes, feedback, enables and references.
_NOT_INPUT_TOKENS = ("OUT", "SW", "FB", "SENSE", "EN", "REF", "SS", "COMP",
                     "BOOT", "BST", "GND", "PG", "NC", "INT")


def _input_nets(design, ref: str, exclude: set) -> set:
    """Nets on the pins that actually feed power *into* ``ref``."""
    inst = design.instances.get(ref)
    if inst is None:
        return set()
    out = set()
    for pin in inst.part.pins:
        name = (pin.name or "").upper().replace("_", "")
        if any(t in name for t in _NOT_INPUT_TOKENS):
            continue
        if not (name in _INPUT_PIN_EXACT
                or any(name.startswith(t) for t in _INPUT_PIN_PREFIXES)):
            continue
        net = design.net_of(ref, pin.number)
        if net is None or net.name in exclude:
            continue
        out.add(net.name)
    return out


class RailParentMatchesWiring(Rule):
    id = "power.rail_parent_matches_wiring"
    description = "A rail's declared parent must be what its regulator is wired to"
    severity = Severity.ERROR

    def check(self, design, ctx):
        """Catch a power tree that disagrees with the netlist.

        This exists because a 1650 mA error sat on this board's 5 V rail while
        ``bdgen check`` reported zero errors, and it was found by a person doing
        a mezzanine partition, not by a rule.

        All four MCP16502 output rails declared ``parent="VDD_3V3"``. The PMIC's
        six input pins -- SVIN, LVIN and PVIN1..4 -- were all wired to
        ``VDD_5V0``. :class:`PowerBudget` reflects a child rail's load upstream
        through ``Rail.parent``, so 7.00 W of SoC draw was charged to the 3.3 V
        rail, which had the headroom to absorb it, while the rail the copper
        actually drew from was charged 54 mA of op-amp quiescent current.

        Every existing rule passed. :class:`RailHasSource` checks a source
        exists. :class:`RailTreeConsistent` checks the tree is acyclic and that
        parents are declared rails. :class:`PowerBudget` sums loads *through*
        the tree and so inherits the error rather than detecting it. None of
        them compared the declared parent against the nets on the regulator's
        input pins -- the two places the same fact is written down.

        That is the general shape: a fact stored twice, each copy internally
        consistent, nothing comparing them. Cheap to check, and invisible until
        something forces the two representations into the same calculation.

        Deliberately conservative about what counts as an input pin, and silent
        when it cannot identify one -- a rail fed from a bare connector or a
        discrete FET has no input pin to read, and guessing there would trade a
        real finding for a stream of false alarms.
        """
        gnd = {n for n, net in design.nets.items() if _is_gnd_name(n)}
        for name, rail in sorted(design.rails.items()):
            if getattr(rail, "kind", "") == "input" or not rail.parent:
                continue
            if not rail.source_ref or rail.source_ref not in design.instances:
                continue
            # a regulator's own outputs are not its inputs
            own = {r for r, x in design.rails.items()
                   if x.source_ref == rail.source_ref}
            ins = _input_nets(design, rail.source_ref, gnd | own)
            if not ins:
                continue
            if rail.parent in ins:
                continue
            yield self.err(
                "rail %s declares parent %s, but its source %s takes power "
                "from %s; the budget is reflected upstream through the "
                "declared parent, so %s is charged for this rail and %s is not"
                % (name, rail.parent, rail.source_ref,
                   " / ".join(sorted(ins)), rail.parent,
                   " / ".join(sorted(ins))),
                nets=(name, rail.parent) + tuple(sorted(ins)),
                refs=(rail.source_ref,),
                fix={"action": "reparent_rail", "rail": name,
                     "declared_parent": rail.parent,
                     "wired_to": sorted(ins)},
                data={"rail": name, "declared_parent": rail.parent,
                      "wired_inputs": sorted(ins),
                      "source": rail.source_ref})


class RailTestPoints(Rule):
    id = "power.test_points"
    description = "Regulated rails have a probe-accessible test point"
    severity = Severity.WARNING

    #: A rail this small a distribution net is a fan-out, not a single
    #: measurement point -- probing any one of its many branches already
    #: characterises the rail, so this does not ask for one. Below it, a
    #: rail with no dedicated ``TestPoint:`` footprint has no accessible
    #: probe point at all, only component leads.
    MIN_MEMBERS_TO_SKIP = 6

    def check(self, design, ctx):
        tp_nets = set()
        for ref, inst in design.instances.items():
            fp = inst.footprint or inst.part.footprint
            if fp.startswith("TestPoint:"):
                tp_nets.update(design.nets_on(ref))

        missing = []
        for name, rail in sorted(design.rails.items()):
            if rail.kind in ("input", "switch"):
                continue
            net = design.nets.get(name)
            members = len(net.connections) if net is not None else 0
            if 0 < members < self.MIN_MEMBERS_TO_SKIP and name not in tp_nets:
                missing.append(name)
        if missing:
            yield self.warn(
                "%d regulated rail(s) have no dedicated test point: %s%s"
                % (len(missing), ", ".join(missing[:10]),
                   "..." if len(missing) > 10 else ""),
                nets=tuple(missing[:20]),
                fix={"action": "add_test_point", "rails": missing},
                data={"missing_count": len(missing)})


class RailHasCopperPath(Rule):
    """Every big supply rail is either poured by a layer or routed as a net.

    **Neither** is what happened on the ALPHA15, and it cost eight rails and
    216 pads.  `LayoutContext` drops a net from `routable_nets` when it has
    enough pads and its name looks like power or ground -- name and size alone,
    because the context is deliberately stackup-agnostic.  It excluded 13 nets;
    the stackup pours 5.  `VDD_1V2_DDR` (57 pads, the DDR4 core supply),
    `VDD_5V0_ADC` (40), `VDD_3V3_CLK` (27), `VDD_5V0` (22), `VDD_N3V3_EXP`
    (20), `VDD_1V0_PHY` (19), `VDD_2V5_ADC` (16) and `VDD_3V3_DAC` (15) got
    neither, and carried no copper at all.

    Nothing reported it for the life of the project, because each metric was
    individually right: routing completion excludes plane nets on purpose,
    KiCad's `unconnected_items` saturates at 499 so it read the same on this
    board as on an empty one, and no check compared "skipped as poured" with
    "actually poured".

    `route()` now routes what nothing pours, so this is a **warning** and not
    an error -- the copper will exist either way.  It stays because a 57-pad
    1.2 V supply routed as a spanning tree is copper that exists rather than a
    power distribution network, and that is a stackup decision somebody should
    make on purpose rather than inherit from a fallback.
    """
    id = "power.rail_copper_path"
    description = ("Large supply rails should be poured by a plane layer, not "
                   "left to the router")
    severity = Severity.WARNING

    #: Matches `benchmark.BoardContext.PLANE_NET_NODES`, which is the number
    #: that actually decides whether a net is dropped from routing.  Imported
    #: rather than repeated, so the two cannot drift into disagreeing about
    #: which nets this rule is even about.
    def check(self, design, ctx):
        stack = ctx.get("stackup")
        if stack is None:
            return
        from bdgen.layout.benchmark import BoardContext
        from bdgen.layout.planevia import plane_nets
        try:
            poured = set(plane_nets(stack))
        except Exception:
            return
        threshold = getattr(BoardContext, "PLANE_NET_NODES", 12)

        for name, net in sorted(design.nets.items()):
            pads = len(net.connections)
            if pads < threshold:
                continue
            if not (net.is_power or name.upper().startswith(("GND", "VSS"))):
                continue
            if name in poured:
                continue
            yield self.warn(
                "%s has %d pads and no plane layer pours it, so the router "
                "must carry the whole supply as tracks" % (name, pads),
                nets=(name,),
                fix={"action": "pour_rail", "net": name, "pads": pads},
                data={"pads": pads, "poured": sorted(poured)})


class RailKindMatchesSource(Rule):
    """A rail's declared ``kind`` must match the part that actually sources it.

    Six rails on the ALPHA15 declare ``kind="dcdc"`` and are sourced by an
    ADP7118, which is a low-dropout linear regulator: `VDD_3V3`, `VDD_3V3_EXP`,
    `VDD_5V0`, `VDD_5V0_EXP`, `VDD_6V0`, `VDD_N3V3_EXP`.

    It is not a labelling nicety.  Three things read ``kind`` and each gets a
    different answer than the hardware would give:

    * :meth:`RailTreeConsistent.check` only applies its dropout test when
      ``kind in ("ldo", "linear")``, so a linear regulator declared ``dcdc``
      **escapes the headroom check entirely** -- and a linear part is the only
      one that check exists for, because a buck can step down arbitrarily.
    * :func:`bdgen.layout.constraints.auto_load_proximity` only derives a
      load-proximity bound for ``ldo``/``linear`` rails, so these six get no
      placement constraint pulling them toward what they feed.
    * A linear regulator dissipates ``(Vin - Vout) x I`` as heat and a switcher
      does not.  ``VDD_5V0`` from a 12 V input is 7 V of drop; whether that is
      acceptable is a question nobody is being asked while the rail claims to
      be a converter.

    Reported per rail rather than once, because the fix is per rail: either the
    declaration is wrong, or the part is.
    """
    id = "power.rail_kind_matches_source"
    description = "Declared rail kind agrees with the part that sources it"
    severity = Severity.WARNING

    #: Substrings that mark a part as a linear regulator.  Matched against the
    #: library key and the description, because a board may carry a linear
    #: part this project has never seen and the description is the only field
    #: guaranteed to say what it is.
    LINEAR = ("ldo", "low dropout", "low-dropout", "linear regulator")
    SWITCHING = ("buck", "boost", "dcdc", "dc-dc", "switching regulator",
                 "step-down converter", "pmic")

    def check(self, design, ctx):
        for name, rail in sorted(design.rails.items()):
            src = design.instances.get(rail.source_ref or "")
            if src is None:
                continue
            blob = " ".join([str(src.part.key or ""),
                             str(src.part.description or "")]).lower()
            linear = any(t in blob for t in self.LINEAR)
            switching = any(t in blob for t in self.SWITCHING)
            if linear == switching:
                continue            # unknown, or both -- say nothing
            declared_linear = rail.kind in ("ldo", "linear")
            declared_switch = rail.kind == "dcdc"
            if declared_switch and linear:
                yield self.warn(
                    "%s declares kind=%r but %s is %s: the dropout check in "
                    "power.rail_tree and the auto load-proximity in "
                    "constraints.auto_load_proximity both skip it, and its "
                    "dissipation is (Vin - Vout) x I"
                    % (name, rail.kind, rail.source_ref, src.part.key),
                    refs=(rail.source_ref,), nets=(name,),
                    fix={"action": "set_rail_kind", "rail": name,
                         "kind": "ldo"},
                    data={"declared": rail.kind, "part": src.part.key})
            elif declared_linear and switching:
                yield self.warn(
                    "%s declares kind=%r but %s is %s: it will be held to a "
                    "dropout requirement a switching converter does not have"
                    % (name, rail.kind, rail.source_ref, src.part.key),
                    refs=(rail.source_ref,), nets=(name,),
                    fix={"action": "set_rail_kind", "rail": name,
                         "kind": "dcdc"},
                    data={"declared": rail.kind, "part": src.part.key})


class SourceCanSupplyTheRail(Rule):
    """A rail's declared budget must fit the part that sources it, and the
    polarity must be physically possible.

    Seven rails on the ALPHA15 fail this and nothing reported any of them:

    ==============  ==========  ==========  ======================
    rail            budget mA   part mA     source
    ==============  ==========  ==========  ======================
    VDD_3V3              5000         200   ADP7118  (25x)
    VDD_5V0              2500         200   ADP7118  (12.5x)
    VDD_5V0_EXP          1300         200   ADP7118
    VDD_6V0              1000         200   ADP7118
    VDD_3V3_EXP          1000         200   ADP7118
    VDD_N3V3_EXP          800         200   ADP7118, and it is POSITIVE
    VDD_3V3_CLK           600         500   LT3045
    ==============  ==========  ==========  ======================

    Six are ``mpn_placeholder`` symbols -- grabbed for their real KiCad pin
    data and never replaced with the buck converters the design's own comments
    describe ("12 V -> 5 V buck", "-3.3 V inverting").  ``bom.orderable``
    reports those six as unbuyable, which is true and is not this: it says
    nothing about current, so it would stay silent if someone gave U22 a real
    MPN for the same 200 mA part.

    **And the seventh is not a placeholder.**  ``VDD_3V3_CLK`` draws 600 mA
    from a genuine 500 mA LT3045.  No existing rule sees it: ``power.budget``
    compares declared *loads* against the declared budget, never the budget
    against what the part can deliver.

    Keyed off the **part**, not the declared ``kind``.  These rails declare
    ``dcdc``, so every check gated on ``kind in ("ldo", "linear")`` -- the
    dropout test in :class:`RailTreeConsistent`, the load-proximity derivation
    in ``constraints.auto_load_proximity`` -- skips them.  A check that asks
    what a part can do must read the part.

    The rating comes from ``attributes["iout_max_a"]`` when the library states
    one, and is otherwise parsed from the part description; a part with
    neither is **skipped, not guessed**.  Anything else would turn a missing
    datum into a false pass.  See :meth:`rated_ma` for why the attribute has
    to win.
    """
    id = "power.source_current_rating"
    description = ("The regulator sourcing a rail can supply the rail's "
                   "declared budget, at the right polarity")
    severity = Severity.ERROR

    #: "200mA", "500 mA", "1.5A", "3 A" -- the forms the library uses.
    #: The trailing word boundary is load-bearing: without it ADP7118ACPZN
    #: matches as "7118 A" and a 200 mA part reads as rated for 7.1 million mA,
    #: which turns this rule into a guaranteed pass. A parse error that grants
    #: a pass is the worst failure mode a check can have.
    _MA = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*(mA|A)\b")

    @classmethod
    def rated_ma(cls, part) -> float:
        """Output current the part can actually supply, in mA.

        ``attributes["iout_max_a"]`` wins over the description whenever a
        library entry states it, because the description is a marketing
        string and the attribute is a curated number read off a datasheet.
        They usually agree; where they do not, the description is the one
        that is wrong.

        The LT3581 is why this exists. It is described -- by its own
        datasheet's title -- as a "3.3A Boost/Inverting DC/DC Converter", and
        3.3 A is the **combined switch** limit (a 1.9 A master plus a 1.4 A
        slave). What it delivers as an inverting converter from 12 V is
        1.5 A, which is the figure its typical application is rated at and
        the figure the library records. Parsing the title would have let this
        rule pass a rail budgeting 3 A on a part good for half that -- a
        false pass, which is the failure mode this whole rule was written to
        avoid.
        """
        a = part.attributes.get("iout_max_a")
        if a:
            try:
                return float(a) * 1000.0
            except (TypeError, ValueError):
                pass
        m = cls._MA.search(str(part.description or ""))
        if not m:
            return 0.0
        v = float(m.group(1))
        return v * 1000.0 if m.group(2) == "A" else v

    def check(self, design, ctx):
        for name, rail in sorted(design.rails.items()):
            src = design.instances.get(rail.source_ref or "")
            if src is None or rail.kind == "input":
                continue
            blob = " ".join([str(src.part.key or ""),
                             str(src.part.description or ""),
                             str(src.part.attributes.get("keywords", ""))
                             ]).lower()

            # Polarity first: no current rating makes this survivable.
            if (rail.voltage is not None and rail.voltage < 0
                    and "positive" in blob and "invert" not in blob):
                yield self.err(
                    "%s is %.1f V but %s (%s) is a positive-output regulator: "
                    "it cannot produce a negative rail"
                    % (name, rail.voltage, rail.source_ref, src.part.key),
                    refs=(rail.source_ref,), nets=(name,),
                    fix={"action": "replace_part", "ref": rail.source_ref,
                         "need": "inverting converter"},
                    data={"voltage": rail.voltage, "part": src.part.key})

            # Paralleled regulators sum. `Rail.source_ref` names one part,
            # but the LT3045 datasheet documents paralleling for exactly this
            # case -- tie the SET and IN pins together, join the outputs
            # through small ballast resistors -- and `VDD_3V3_CLK` uses two to
            # reach 600 mA from 500 mA parts while keeping the 0.8 uVrms noise
            # that an ADM7172 would have cost 7.5x. Declared in
            # `metadata["parallel_regulators"]` rather than inferred from the
            # netlist: a second regulator wired to the same rail could equally
            # be a redundant supply or a mistake, and which of the three it is
            # is not visible in connectivity.
            group = (design.metadata.get("parallel_regulators") or {}).get(name)
            if group:
                rated = sum(self.rated_ma(design.instances[r].part)
                            for r in group if r in design.instances)
            else:
                rated = self.rated_ma(src.part)
            if not rated or not rail.budget_ma:
                continue
            if rail.budget_ma > rated:
                place = src.part.attributes.get("mpn_placeholder")
                yield self.err(
                    "%s budgets %d mA but %s (%s) is rated %d mA -- %.1fx "
                    "over%s" % (name, rail.budget_ma, rail.source_ref,
                                src.part.key, rated, rail.budget_ma / rated,
                                "; the symbol is an unresolved placeholder"
                                if place else ""),
                    refs=(rail.source_ref,), nets=(name,),
                    fix={"action": "replace_part", "ref": rail.source_ref,
                         "need_ma": rail.budget_ma},
                    data={"budget_ma": rail.budget_ma, "rated_ma": rated,
                          "placeholder": bool(place)})


def rules():
    return [RailHasSource(), RailTreeConsistent(), DeviceRailsSatisfied(),
            PowerBudget(), PowerSequencing(), GroundPresent(),
            RailParentMatchesWiring(), RailTestPoints(),
            RailHasCopperPath(), RailKindMatchesSource(),
            SourceCanSupplyTheRail()]
