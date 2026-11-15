"""Classic ERC: connectivity and drive conflicts."""
from __future__ import annotations

from bdgen.model import PinType, Severity
from bdgen.rules import Rule

DRIVERS = (PinType.OUTPUT, PinType.POWER_OUT)
DRIVABLE = (PinType.OUTPUT, PinType.BIDIR, PinType.TRISTATE,
            PinType.POWER_OUT, PinType.OPEN_COLLECTOR)
SINKS = (PinType.INPUT, PinType.POWER_IN)


class UnconnectedPowerPins(Rule):
    id = "erc.unconnected_power"
    description = "Every power_in pin must be tied to a net"

    def check(self, design, ctx):
        for ref, inst in design.instances.items():
            used = design.used_pins(ref)
            missing = [p for p in inst.part.pins
                       if p.type is PinType.POWER_IN and p.number not in used
                       and p.number not in inst.no_connect]
            declared = [p for p in inst.part.pins
                        if p.type is PinType.POWER_IN and p.number in inst.no_connect]
            if declared:
                # A supply pin left open on purpose is unusual enough to show.
                yield self.info(
                    "%s: %d power pin(s) declared open: %s" % (
                        ref, len(declared), "; ".join(sorted(
                            {"%s (%s)" % (p.name, inst.no_connect[p.number])
                             for p in declared}))),
                    refs=(ref,), pins=tuple(p.number for p in declared[:8]))
            if not missing:
                continue
            # Report per supply group rather than per ball: a 484-ball FPGA
            # would otherwise produce hundreds of identical lines.
            groups: dict = {}
            for p in missing:
                groups.setdefault(p.supply or p.name, []).append(p.number)
            for supply, numbers in sorted(groups.items()):
                yield self.err(
                    "%s: %d %s pin(s) unconnected" % (ref, len(numbers), supply),
                    refs=(ref,), pins=tuple(numbers[:8]),
                    fix={"action": "connect_power",
                         "ref": ref, "supply": supply,
                         "pins": numbers})


class UnconnectedSignalPins(Rule):
    id = "erc.unconnected_signal"
    description = "Signal pins should be connected or explicitly no-connect"
    severity = Severity.WARNING

    def check(self, design, ctx):
        for ref, inst in design.instances.items():
            used = design.accounted_pins(ref)
            missing = [p for p in inst.part.pins
                       if p.type not in (PinType.POWER_IN, PinType.NC,
                                         PinType.PASSIVE)
                       and p.number not in used]
            if not missing:
                continue
            # Unused fabric I/O on an FPGA is normal and expected.
            fabric = [p for p in missing if p.bank and inst.part.banks]
            other = [p for p in missing if p not in fabric]
            if other:
                yield self.warn(
                    "%s: %d signal pin(s) unconnected" % (ref, len(other)),
                    refs=(ref,), pins=tuple(p.number for p in other[:10]),
                    data={"names": [p.name for p in other[:10]]})
            if fabric:
                yield self.info(
                    "%s: %d fabric I/O unused (available for expansion)"
                    % (ref, len(fabric)), refs=(ref,))


class NetDrive(Rule):
    id = "erc.net_drive"
    description = "Nets need exactly one driver unless open-drain or a bus"

    def check(self, design, ctx):
        for net in design.nets.values():
            if is_power_net(design, net):
                continue
            if len(net.connections) < 2:
                continue
            types = []
            for c in net.connections:
                inst = design.instances.get(c.ref)
                if inst is None or not inst.part.has_pin(c.pin):
                    continue
                types.append((c, inst.part.pin(c.pin).type))

            drivers = [c for c, t in types if t in DRIVERS]
            drivable = [c for c, t in types if t in DRIVABLE]
            sinks = [c for c, t in types if t in SINKS]
            open_drain = [c for c, t in types
                          if t is PinType.OPEN_COLLECTOR]
            # A passive endpoint -- a connector, a divider, a pull-up -- can
            # perfectly well be where a signal comes from.
            passives = [c for c, t in types
                        if t in (PinType.PASSIVE, PinType.UNSPECIFIED)]

            # Count *devices*, not pins. A part whose datasheet says to tie
            # several pins together is one driver, however many pins it uses
            # to do it: the LT8645S has five SW pins ("Tie these pins together
            # and connect them to the inductor"), the LT8610AC three. Counting
            # pins reported "SW_VDD_3V3 has 5 simultaneous drivers" the moment
            # a real switching regulator entered the design -- a contention
            # that cannot exist, because one silicon switch drives all five.
            #
            # Two pins of the same part driving one net through *different*
            # internal circuits is a real fault, and this no longer catches
            # it. That is the right trade: the false positive fires on every
            # multi-pin power device, and the true positive needs pin-level
            # internal-topology data the library does not carry.
            driver_refs = {c.ref for c in drivers}
            if len(driver_refs) > 1:
                yield self.err(
                    "net %s has %d simultaneous drivers"
                    % (net.name, len(driver_refs)),
                    nets=(net.name,),
                    pins=tuple("%s.%s" % (c.ref, c.pin) for c in drivers),
                    fix={"action": "resolve_contention", "net": net.name})
            elif (not drivable and sinks and not open_drain
                    and not passives):
                yield self.warn(
                    "net %s drives %d input(s) but has no driver"
                    % (net.name, len(sinks)),
                    nets=(net.name,),
                    fix={"action": "add_driver", "net": net.name})


class DanglingNets(Rule):
    id = "erc.dangling_net"
    description = "A net with fewer than two nodes connects nothing"
    severity = Severity.WARNING

    def check(self, design, ctx):
        for net in design.nets.values():
            if len(net.connections) == 0:
                yield self.warn("net %s has no nodes" % net.name,
                                nets=(net.name,))
            elif len(net.connections) == 1 and not net.is_power:
                c = net.connections[0]
                yield self.warn(
                    "net %s has a single node (%s.%s)" % (net.name, c.ref, c.pin),
                    nets=(net.name,),
                    fix={"action": "connect_or_remove", "net": net.name})


#: nets that are power distribution even when not declared as a Rail
GROUND_NAMES = ("GND", "GNDA", "AGND", "DGND", "VSS", "VSSA", "GNDPWR", "0")


def is_power_net(design, net) -> bool:
    if net.is_power or net.net_class == "power":
        return True
    if net.name.upper() in GROUND_NAMES:
        return True
    return net.name in design.rails


class PowerPinOnSignalNet(Rule):
    id = "erc.power_pin_on_signal"
    description = "power_in pins must sit on a declared power rail"

    def check(self, design, ctx):
        # Reported per (part, net) rather than per ball: a 784-ball FPGA would
        # otherwise emit hundreds of identical lines for one mistake.
        offenders: dict = {}
        for net in design.nets.values():
            if is_power_net(design, net):
                continue
            for c in net.connections:
                inst = design.instances.get(c.ref)
                if inst is None or not inst.part.has_pin(c.pin):
                    continue
                pin = inst.part.pin(c.pin)
                if pin.type is not PinType.POWER_IN:
                    continue
                if inst.part.attributes.get("passive"):
                    continue
                offenders.setdefault((c.ref, net.name), []).append(
                    (c.pin, pin.name))

        for (ref, net_name), pins in sorted(offenders.items()):
            names = sorted({n for _, n in pins})
            yield self.err(
                "%s: %d power input pin(s) (%s) sit on net %s, which is not a "
                "declared rail" % (ref, len(pins), ", ".join(names[:3]),
                                   net_name),
                refs=(ref,), nets=(net_name,),
                pins=tuple(p for p, _ in pins[:8]),
                fix={"action": "declare_rail", "net": net_name})


class DuplicateRefdes(Rule):
    id = "erc.refdes"
    description = "Reference designators must be unique and well formed"

    def check(self, design, ctx):
        import re
        for ref in design.instances:
            if not re.fullmatch(r"[A-Z]{1,3}\d+", ref):
                yield self.warn("malformed reference designator %r" % ref,
                                refs=(ref,))
        return


class PinOnOneNet(Rule):
    """A pin belongs to exactly one net.

    Two nets sharing a pin are one node wearing two names. The model accepts
    it silently -- `connect()` appends, it does not replace -- and every
    downstream consumer then disagrees about what the board is:

    * `bdgen`'s own netlist lists the pin under both names;
    * the **schematic cannot represent it at all**, because a pin carries one
      label, so one of the two nets quietly loses that connection;
    * the router sees two nets to route where the board has one node.

    This is the third time this shape has appeared. D-012 found `U32`'s VOUT
    on both `ADC_REF_4V096` and `REF_4V096` -- two lines of capture, the
    second not knowing about the first -- and fixed the instance. Nothing was
    added to stop it recurring, and it recurred: `U13`/`U14` pin `IN+` ended
    up on both `<rail>` and `<rail>_SENSE_P` the same way, and stayed hidden
    until a schematic-to-netlist comparison found two nets whose membership
    disagreed.

    A pin on two nets is almost always a *naming* mistake rather than an
    intent: the fix is to decide which name the node has and use it in both
    places, not to introduce a zero-ohm link.
    """

    id = "erc.pin_one_net"
    description = "Every pin belongs to exactly one net"
    severity = Severity.ERROR

    def check(self, design, ctx):
        seen = {}
        for net in design.nets.values():
            for c in net.connections:
                seen.setdefault((c.ref, c.pin), set()).add(net.name)
        for (ref, pin), names in sorted(seen.items()):
            if len(names) < 2:
                continue
            yield self.err(
                "%s pin %s is on %d nets at once (%s); they are one node with "
                "two names, and the schematic can only carry one of them"
                % (ref, pin, len(names), ", ".join(sorted(names))),
                refs=(ref,), nets=tuple(sorted(names)),
                fix={"action": "merge_nets", "ref": ref, "pin": pin,
                     "nets": sorted(names)},
                data={"pin": pin, "nets": sorted(names)})


class NoConnectDeclarations(Rule):
    id = "erc.no_connect_declaration"
    description = ("A pin declared open exists on the part, has a reason, and "
                   "is not also on a net")

    def check(self, design, ctx):
        for ref, inst in sorted(design.instances.items()):
            if not inst.no_connect:
                continue
            used = design.used_pins(ref)
            for pin, reason in sorted(inst.no_connect.items()):
                if not inst.part.has_pin(pin):
                    yield self.err(
                        "%s: pin %r declared open is not a pin of %s"
                        % (ref, pin, inst.part.key), refs=(ref,), pins=(pin,))
                elif pin in used:
                    yield self.err(
                        "%s pin %s is declared open and is also on net %s"
                        % (ref, pin, design.net_of(ref, pin).name),
                        refs=(ref,), pins=(pin,),
                        fix={"action": "remove_no_connect", "ref": ref, "pin": pin})
                elif not str(reason).strip():
                    yield self.warn(
                        "%s pin %s is declared open without a reason" % (ref, pin),
                        refs=(ref,), pins=(pin,))


class ParallelPullups(Rule):
    """One pull-up per shared line, not one per device on it.

    A wired-AND or open-drain line shared by several devices (power-good,
    alert, reset, I2C) needs one pull-up to its rail. A schematic generated
    per device -- a loop over five identical devices, each with its own parts --
    puts one on the line per device, all in parallel: five pull-ups are a
    fifth of the value, a sink current five times what was meant, and a weaker
    low level for every device on the line. *found on a private design,
    2026-11: five in parallel, caught in review, not by ERC*

    A deliberate split (pull-ups at both ends of a long bus) is a judgement
    call, hence a warning.
    """

    id = "erc.parallel_pullup"
    description = "A signal line has one pull-up (or pull-down) per rail"
    severity = Severity.WARNING

    def check(self, design, ctx):
        net_at = {(c.ref, c.pin): n for n in design.nets.values() for c in n.connections}
        for net in design.nets.values():
            if is_power_net(design, net):
                continue
            by_rail: dict = {}
            for c in net.connections:
                inst = design.instances.get(c.ref)
                if inst is None or inst.dnp or not c.ref.startswith("R")                         or c.ref.startswith("RN") or len(inst.part.pins) != 2:
                    continue
                other = next((p.number for p in inst.part.pins if p.number != c.pin), None)
                far = net_at.get((c.ref, other))
                if far is not None and far is not net and is_power_net(design, far):
                    by_rail.setdefault(far.name, []).append(inst)
            for rail, parts in sorted(by_rail.items()):
                if len(parts) < 2:
                    continue
                refs = tuple(sorted(i.ref for i in parts))
                yield self.warn(
                    "net %s has %d resistors in parallel to %s (%s); a shared "
                    "line needs one" % (net.name, len(parts), rail,
                                        ", ".join("%s %s" % (i.ref, i.value) for i in
                                                  sorted(parts, key=lambda i: i.ref))),
                    refs=refs, nets=(net.name, rail),
                    fix={"action": "keep_one_pullup", "net": net.name,
                         "rail": rail, "remove": list(refs[1:])})


def rules():
    return [UnconnectedPowerPins(), UnconnectedSignalPins(), NetDrive(),
            DanglingNets(), PowerPinOnSignalNet(), DuplicateRefdes(),
            PinOnOneNet(), NoConnectDeclarations(), ParallelPullups()]
