"""Signal-integrity intent rules.

These do not simulate anything.  They check that the design has *declared* the
constraints a layout tool will need -- net classes, impedance targets, matched
groups -- because an unclassified LVDS pair is a board that routes at 50 ohm
single-ended and fails at the bench, not at ERC.
"""
from __future__ import annotations

from bdgen.model import IOStandard, Severity, group_diff_pairs
from bdgen.rules import Rule

#: net class -> (impedance ohm, tolerance, coupling)
NET_CLASSES = {
    "default":    dict(impedance=50, single_ended=True),
    "power":      dict(impedance=None),
    "lvds":       dict(impedance=100, differential=True, skew_ps=10),
    "sgmii":      dict(impedance=100, differential=True, skew_ps=5),
    "ddr4_data":  dict(impedance=40, single_ended=True, skew_ps=5),
    "ddr4_addr":  dict(impedance=40, single_ended=True, skew_ps=15),
    "ddr4_clk":   dict(impedance=80, differential=True, skew_ps=2),
    "xcvr":       dict(impedance=100, differential=True, skew_ps=2),
    "rf_analog":  dict(impedance=50, single_ended=True),
    "clock":      dict(impedance=50, single_ended=True),
    #: JTAG TAP signals, tiered in `bdgen.layout.route.CRITICALITY` so they
    #: cannot evict each other during placement -- see DECISIONS D-030. That
    #: is a routing-order concern, not a signal-integrity one: JTAG is a slow
    #: synchronous scan chain with no differential pair and no matched-skew
    #: requirement, so all five get the same target as "default"/"clock"
    #: rather than an invented tighter number with nothing to back it.
    "ctrl":       dict(impedance=50, single_ended=True),
    "ctrl_clk":   dict(impedance=50, single_ended=True),
    "ctrl_tms":   dict(impedance=50, single_ended=True),
    "ctrl_tdi":   dict(impedance=50, single_ended=True),
    "ctrl_tdo":   dict(impedance=50, single_ended=True),
}


class DifferentialNetClass(Rule):
    id = "si.diff_net_class"
    description = "Differential pairs must carry a differential net class"
    severity = Severity.WARNING

    def check(self, design, ctx):
        for pair_name, halves in sorted(group_diff_pairs(design.nets.values()).items()):
            for pol, net in sorted(halves.items()):
                spec = NET_CLASSES.get(net.net_class, {})
                if not spec.get("differential"):
                    yield self.warn(
                        "pair %s half %s is on net class %r, which is not a "
                        "differential class" % (pair_name, net.name,
                                                net.net_class),
                        nets=(net.name,),
                        fix={"action": "set_net_class", "net": net.name,
                             "net_class": "lvds"})


class NetClassKnown(Rule):
    id = "si.net_class_known"
    description = "Net classes must be defined so layout can apply constraints"
    severity = Severity.WARNING

    def check(self, design, ctx):
        seen: dict = {}
        for net in design.nets.values():
            seen.setdefault(net.net_class, 0)
            seen[net.net_class] += 1
        for cls, count in sorted(seen.items()):
            if cls not in NET_CLASSES:
                yield self.warn(
                    "net class %r used by %d net(s) has no constraint "
                    "definition" % (cls, count),
                    fix={"action": "define_net_class", "net_class": cls})


class PairSkewGrouping(Rule):
    id = "si.matched_group"
    description = "Parallel buses should declare a length-matched group"
    severity = Severity.INFO

    def check(self, design, ctx):
        groups: dict = {}
        for net in design.nets.values():
            grp = net.notes if net.notes.startswith("group:") else ""
            if grp:
                groups.setdefault(grp, []).append(net.name)
        for grp, nets in sorted(groups.items()):
            yield self.info("matched group %s: %d nets"
                            % (grp[len("group:"):], len(nets)),
                            data={"nets": sorted(nets)})


class AnalogDigitalSeparation(Rule):
    id = "si.analog_separation"
    description = "Analog signal nets must not share a class with digital I/O"
    severity = Severity.WARNING

    def check(self, design, ctx):
        for net in design.nets.values():
            if net.net_class != "rf_analog":
                continue
            digital = []
            for c in net.connections:
                inst = design.instances.get(c.ref)
                if inst is None or not inst.part.has_pin(c.pin):
                    continue
                pin = inst.part.pin(c.pin)
                if pin.bank and inst.part.banks:
                    bank = inst.part.banks.get(pin.bank)
                    if bank and bank.kind.value in ("gpio", "hsio", "pl_io"):
                        digital.append("%s.%s" % (c.ref, c.pin))
            if digital:
                yield self.warn(
                    "analog net %s lands directly on FPGA digital I/O %s"
                    % (net.name, ", ".join(digital[:3])),
                    nets=(net.name,), pins=tuple(digital[:3]))


class ClockSourceDeclared(Rule):
    id = "si.clock_source"
    description = "Clock nets should trace back to a declared oscillator"
    severity = Severity.INFO

    def check(self, design, ctx):
        clocks = [n for n in design.nets.values()
                  if n.net_class in ("clock", "lvds")
                  and ("CLK" in n.name.upper() or "CNV" in n.name.upper())]
        sources = {ref for ref, i in design.instances.items()
                   if i.part.key in ("lmk04906", "XTAL")}
        unsourced = []
        for n in clocks:
            if not any(c.ref in sources for c in n.connections):
                unsourced.append(n.name)
        if unsourced:
            yield self.info(
                "%d clock net(s) do not originate at the clock generator or "
                "oscillator" % len(unsourced),
                nets=tuple(sorted(unsourced)[:10]))


class LogicLevelMargin(Rule):
    id = "si.logic_level"
    description = "A driver's guaranteed VOH must clear the receiver's VIH"

    def check(self, design, ctx):
        from bdgen import levels

        # receivers that publish real input thresholds
        receivers = {}
        for ref, inst in design.instances.items():
            spec = inst.part.attributes.get("input_levels")
            if spec:
                receivers[ref] = spec

        if not receivers:
            return

        reported = set()
        for net in design.nets.values():
            if net.is_power or net.net_class == "power":
                continue
            # Thresholds are specified per pin group.  The AD9747 quotes
            # VIH 2.0 V for its DATA PORT INPUTS; applying that to every pin
            # of the part would be over-reading the datasheet.
            rx = []
            for c in net.connections:
                spec = receivers.get(c.ref)
                if spec is None:
                    continue
                scope = spec.get("pins")
                if scope:
                    inst = design.instances[c.ref]
                    if not inst.part.has_pin(c.pin):
                        continue
                    name = inst.part.pin(c.pin).name
                    if not any(name.startswith(pfx) for pfx in scope):
                        continue
                rx.append((c, spec))
            if not rx:
                continue
            for c in net.connections:
                inst = design.instances.get(c.ref)
                if inst is None or not inst.io_standards:
                    continue
                std = inst.io_standards.get(c.pin)
                if std is None:
                    continue
                for rc, spec in rx:
                    key = (c.ref, std, rc.ref)
                    if key in reported:
                        continue
                    m = levels.margin(std, spec.get("vih_min", 0.0),
                                      spec.get("vil_max", 99.0), "min")
                    if not m.get("known"):
                        continue
                    reported.add(key)
                    if m["ok"]:
                        yield self.info(
                            "%s driving %s at %s: %+.0f mV of VOH margin at "
                            "the minimum supply corner"
                            % (c.ref, rc.ref, std.value,
                               m["high_margin_v"] * 1000),
                            refs=(c.ref, rc.ref), nets=(net.name,), data=m)
                    else:
                        yield self.err(
                            "%s driving %s at %s does not meet its VIH: "
                            "VOH_min %.3f V at VDDI %.3f V against VIH_min "
                            "%.2f V, short by %.0f mV"
                            % (c.ref, rc.ref, std.value, m["driver_voh_min"],
                               m["vddi"], m["receiver_vih_min"],
                               -m["high_margin_v"] * 1000),
                            refs=(c.ref, rc.ref), nets=(net.name,),
                            fix={"action": "raise_bank_voltage",
                                 "ref": c.ref,
                                 "needs_vih_min": m["receiver_vih_min"]},
                            data=m)


class SingleEndedLevelCompatibility(Rule):
    """The other half of si.logic_level.

    ``si.logic_level`` only recognises a receiver that carries an
    ``input_levels`` attribute -- exactly one part in the library does.  A pin
    with an assigned I/O standard is also a receiver, with thresholds the
    datasheet publishes (``levels.THRESHOLD``) and an absolute maximum
    (``levels.INPUT_MAX``).  Nothing was reading either, so an LVCMOS33 output
    tied to an LVCMOS12 input -- 3.45 V into a 1.26 V pin -- checked clean.
    """
    id = "si.level_compat"
    description = ("Mixed I/O standards on one net must be level-compatible "
                   "and within the receiver's absolute maximum")

    def check(self, design, ctx):
        from bdgen import levels

        for net in sorted(design.nets.values(), key=lambda n: n.name):
            if net.is_power or net.net_class == "power":
                continue
            ends = []
            for c in net.connections:
                inst = design.instances.get(c.ref)
                if inst is None or not inst.io_standards:
                    continue
                std = inst.io_standards.get(c.pin)
                if std is None or std.differential:
                    continue
                ends.append((c, std))
            if len({e[1] for e in ends}) < 2:
                continue

            seen = set()
            # Once a net is flagged as an absolute-maximum violation the pair
            # of standards on it is already condemned; also reporting the VIH
            # shortfall in the reverse direction just buries the finding.
            abs_max_hit = False
            for dc, dstd in ends:
                for rc, rstd in ends:
                    if dstd is rstd:
                        continue
                    key = (dstd, rstd)
                    if key in seen:
                        continue
                    seen.add(key)

                    # 1. absolute maximum.  Either end may drive, so the
                    #    worst case is the driver at its maximum supply.
                    _vol, _voh, vmax = levels.drive_levels(dstd, "max")
                    if vmax is not None and levels.overvoltage(rstd, vmax):
                        yield self.err(
                            "%s: a %s driver reaches %.3g V but a %s input on "
                            "this net is rated to %.3g V absolute maximum "
                            "(%s.%s -> %s.%s)"
                            % (net.name, dstd.value, vmax, rstd.value,
                               levels.INPUT_MAX[rstd], dc.ref, dc.pin,
                               rc.ref, rc.pin),
                            nets=(net.name,), refs=(dc.ref, rc.ref),
                            pins=("%s.%s" % (dc.ref, dc.pin),
                                  "%s.%s" % (rc.ref, rc.pin)),
                            fix={"action": "add_level_translator",
                                 "net": net.name,
                                 "driver_standard": dstd.value,
                                 "receiver_standard": rstd.value},
                            data={"driver_v_max": vmax,
                                  "receiver_abs_max":
                                      levels.INPUT_MAX[rstd]})
                        abs_max_hit = True
                        continue

                    # 2. VOH/VIH at the worst-case corner.
                    if abs_max_hit:
                        continue
                    vil, vih = levels.input_thresholds(rstd, "max")
                    if vih is None:
                        continue
                    m = levels.margin(dstd, vih, vil, "min")
                    if not m.get("known") or m["high_margin_v"] >= 0:
                        continue
                    yield self.err(
                        "%s: %s driving %s does not meet VIH -- VOH_min "
                        "%.3f V at VDDI %.3f V against VIH_min %.3f V, short "
                        "by %.0f mV (%s.%s -> %s.%s)"
                        % (net.name, dstd.value, rstd.value,
                           m["driver_voh_min"], m["vddi"], vih,
                           -m["high_margin_v"] * 1000, dc.ref, dc.pin,
                           rc.ref, rc.pin),
                        nets=(net.name,), refs=(dc.ref, rc.ref),
                        fix={"action": "raise_bank_voltage", "ref": dc.ref,
                             "needs_vih_min": round(vih, 3)},
                        data=m)


def rules():
    return [LogicLevelMargin(), SingleEndedLevelCompatibility(),
            DifferentialNetClass(), NetClassKnown(), PairSkewGrouping(),
            AnalogDigitalSeparation(), ClockSourceDeclared()]
