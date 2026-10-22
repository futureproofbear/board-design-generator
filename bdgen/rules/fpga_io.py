"""FPGA bank, I/O standard and hard-peripheral rules.

A device swap lives or dies here.  Bank supply voltages, which I/O standards
those voltages permit, whether a differential signal landed on a real pair, and
whether two hard peripherals are fighting over the same muxed pins are all
things the vendor tools only tell you late.  Checking them up front is the
point of the framework.
"""
from __future__ import annotations

from bdgen.model import BankKind, IOStandard, PinType, Severity
from bdgen.rules import Rule

FABRIC = (BankKind.HSIO, BankKind.GPIO, BankKind.PL_IO)


def _programmables(design):
    for ref, inst in design.instances.items():
        if inst.part.banks:
            yield ref, inst


class BankVoltageDeclared(Rule):
    id = "fpga.bank_voltage_declared"
    description = "Every bank carrying signals must have a declared VDDI"

    def check(self, design, ctx):
        for ref, inst in _programmables(design):
            used = design.used_pins(ref)
            banks_in_use = {inst.part.pin(n).bank for n in used
                            if inst.part.has_pin(n) and inst.part.pin(n).bank}
            for bank_id in sorted(banks_in_use):
                bank = inst.part.banks.get(bank_id)
                if bank is None or bank.kind is BankKind.XCVR:
                    continue
                if bank_id not in inst.bank_voltages:
                    yield self.err(
                        "%s bank %s carries signals but has no declared "
                        "supply voltage" % (ref, bank_id),
                        refs=(ref,),
                        fix={"action": "set_bank_voltage", "ref": ref,
                             "bank": bank_id,
                             "allowed": list(bank.allowed_voltages)})


class BankVoltageLegal(Rule):
    id = "fpga.bank_voltage_legal"
    description = "A bank's supply must be one the silicon permits"

    def check(self, design, ctx):
        for ref, inst in _programmables(design):
            for bank_id, volts in sorted(inst.bank_voltages.items()):
                bank = inst.part.banks.get(bank_id)
                if bank is None:
                    yield self.err("%s has no bank %s" % (ref, bank_id),
                                   refs=(ref,))
                    continue
                if not bank.permits(volts):
                    yield self.err(
                        "%s bank %s set to %.4g V; %s bank permits %s"
                        % (ref, bank_id, volts, bank.kind.value,
                           ", ".join("%.4g" % v for v in bank.allowed_voltages)),
                        refs=(ref,),
                        fix={"action": "set_bank_voltage", "ref": ref,
                             "bank": bank_id,
                             "allowed": list(bank.allowed_voltages)},
                        data={"requested": volts,
                              "bank_kind": bank.kind.value})


class BankSupplyNetMatches(Rule):
    id = "fpga.bank_supply_net"
    description = "The VDDI net wired to a bank must match its declared voltage"

    def check(self, design, ctx):
        for ref, inst in _programmables(design):
            for bank_id, volts in sorted(inst.bank_voltages.items()):
                bank = inst.part.banks.get(bank_id)
                if bank is None or not bank.supply_pin_name:
                    continue
                pins = inst.part.power_pins(bank.supply_pin_name)
                if not pins:
                    continue
                net = design.net_of(ref, pins[0].number)
                if net is None:
                    yield self.err(
                        "%s bank %s supply %s is not connected"
                        % (ref, bank_id, bank.supply_pin_name), refs=(ref,),
                        fix={"action": "connect_supply", "ref": ref,
                             "supply": bank.supply_pin_name,
                             "voltage": volts})
                elif net.voltage is not None and abs(net.voltage - volts) > 0.011:
                    yield self.err(
                        "%s bank %s declared %.4g V but %s is wired to %s "
                        "at %.4g V" % (ref, bank_id, volts,
                                       bank.supply_pin_name, net.name,
                                       net.voltage),
                        refs=(ref,), nets=(net.name,),
                        fix={"action": "rewire_bank_supply", "ref": ref,
                             "bank": bank_id, "required_v": volts})


class IOStandardFitsBank(Rule):
    id = "fpga.io_standard"
    description = "Assigned I/O standards must be legal at the bank voltage"

    def check(self, design, ctx):
        for ref, inst in _programmables(design):
            for pin_num, std in sorted(inst.io_standards.items()):
                if not inst.part.has_pin(pin_num):
                    yield self.err("%s: I/O standard set on unknown pin %s"
                                   % (ref, pin_num), refs=(ref,))
                    continue
                pin = inst.part.pin(pin_num)
                bank = inst.part.banks.get(pin.bank)
                if bank is None:
                    continue
                volts = inst.bank_voltages.get(pin.bank)
                if volts is None:
                    continue
                need = std.rail
                if need is None:
                    continue

                # LVDS receivers/drivers on PolarFire GPIO are legal on both
                # 1.8 V and 2.5 V; treat the pair as interchangeable.
                ok = abs(need - volts) < 0.011
                if std in (IOStandard.LVDS, IOStandard.LVDS25):
                    ok = any(abs(volts - v) < 0.011 for v in (1.8, 2.5))
                if ok:
                    continue
                yield self.err(
                    "%s.%s (%s): %s needs a %.4g V bank but bank %s is %.4g V"
                    % (ref, pin_num, pin.name, std.value, need, pin.bank, volts),
                    refs=(ref,), pins=("%s.%s" % (ref, pin_num),),
                    fix={"action": "reassign_pin", "ref": ref, "pin": pin_num,
                         "io_standard": std.value,
                         "needs_bank_voltage": need},
                    data={"bank": pin.bank, "bank_voltage": volts})

        # Differential outputs need a bank type that can actually drive them.
        for ref, inst in _programmables(design):
            for pin_num, std in inst.io_standards.items():
                if not std.differential or not inst.part.has_pin(pin_num):
                    continue
                pin = inst.part.pin(pin_num)
                bank = inst.part.banks.get(pin.bank)
                if bank is None:
                    continue
                if bank.kind is BankKind.HSIO and std in (
                        IOStandard.LVDS, IOStandard.LVDS25):
                    yield self.warn(
                        "%s.%s: %s on HSIO bank %s -- HSIO has no true "
                        "differential output driver; input/termination only"
                        % (ref, pin_num, std.value, pin.bank),
                        refs=(ref,), pins=("%s.%s" % (ref, pin_num),),
                        fix={"action": "move_to_gpio_bank", "ref": ref,
                             "pin": pin_num})


class DifferentialPairIntegrity(Rule):
    id = "fpga.diff_pair"
    description = "Differential nets must land on a true P/N pin pair"

    def check(self, design, ctx):
        from bdgen.model import group_diff_pairs

        pairs = group_diff_pairs(design.nets.values())
        for pair_name, halves in sorted(pairs.items()):
            if set(halves) != {"P", "N"}:
                yield self.err(
                    "differential pair %s is missing its %s half"
                    % (pair_name, "N" if "P" in halves else "P"),
                    nets=tuple(n.name for n in halves.values()),
                    fix={"action": "add_pair_half", "pair": pair_name})
                continue

            for ref, inst in _programmables(design):
                endpoints = {}
                for pol, net in halves.items():
                    for c in net.connections:
                        if c.ref == ref and inst.part.has_pin(c.pin):
                            endpoints[pol] = inst.part.pin(c.pin)
                if len(endpoints) != 2:
                    continue
                pp, pn = endpoints["P"], endpoints["N"]
                if not pp.pair or not pn.pair:
                    yield self.err(
                        "pair %s lands on %s pins %s/%s which are not a "
                        "differential-capable pair"
                        % (pair_name, ref, pp.number, pn.number),
                        refs=(ref,), nets=tuple(n.name for n in halves.values()),
                        fix={"action": "reassign_diff_pair", "ref": ref,
                             "pair": pair_name})
                elif pp.pair != pn.pair:
                    yield self.err(
                        "pair %s is split across pin pairs %s and %s on %s"
                        % (pair_name, pp.pair, pn.pair, ref),
                        refs=(ref,), nets=tuple(n.name for n in halves.values()),
                        fix={"action": "reassign_diff_pair", "ref": ref,
                             "pair": pair_name})
                elif pp.polarity != "P" or pn.polarity != "N":
                    yield self.err(
                        "pair %s is polarity-swapped on %s (%s=%s, %s=%s)"
                        % (pair_name, ref, pp.number, pp.polarity,
                           pn.number, pn.polarity),
                        refs=(ref,),
                        fix={"action": "swap_pair_polarity", "ref": ref,
                             "pair": pair_name})


class BankCapacity(Rule):
    id = "fpga.bank_capacity"
    description = "A bank cannot carry more signals than it has pins"

    def check(self, design, ctx):
        for ref, inst in _programmables(design):
            used = design.used_pins(ref)
            per_bank: dict = {}
            for n in used:
                if not inst.part.has_pin(n):
                    continue
                p = inst.part.pin(n)
                if p.bank and not p.is_power:
                    per_bank[p.bank] = per_bank.get(p.bank, 0) + 1
            for bank_id, count in sorted(per_bank.items()):
                avail = len([p for p in inst.part.pins_in_bank(bank_id)
                             if not p.is_power])
                if count > avail:
                    yield self.err(
                        "%s bank %s: %d signals assigned but only %d pins"
                        % (ref, bank_id, count, avail), refs=(ref,),
                        fix={"action": "rebalance_banks", "ref": ref,
                             "bank": bank_id})
                elif avail and count / avail > 0.9:
                    yield self.warn(
                        "%s bank %s is %.0f%% full (%d/%d)"
                        % (ref, bank_id, 100 * count / avail, count, avail),
                        refs=(ref,))
                else:
                    yield self.info(
                        "%s bank %s: %d/%d pins used"
                        % (ref, bank_id, count, avail), refs=(ref,),
                        data={"bank": bank_id, "used": count, "available": avail})


class HardPeripheralConflict(Rule):
    id = "fpga.peripheral_conflict"
    description = "Mutually exclusive hard peripherals must not both be enabled"

    def check(self, design, ctx):
        from bdgen.library.devices import MSS_PERIPHERALS

        for ref, inst in _programmables(design):
            if inst.part.attributes.get("family") != "polarfire_soc":
                continue
            enabled = set(inst.attributes.get("mss_peripherals", ()))
            if not enabled:
                continue
            for periph in sorted(enabled):
                spec = MSS_PERIPHERALS.get(periph)
                if not spec:
                    yield self.err(
                        "%s: unknown MSS peripheral %r" % (ref, periph),
                        refs=(ref,),
                        data={"known": sorted(MSS_PERIPHERALS)})
                    continue
                for other in spec.get("conflicts", ()):
                    if other in enabled:
                        yield self.err(
                            "%s: MSS %s and %s share bank %s pins and cannot "
                            "both be enabled" % (ref, periph, other,
                                                 spec["bank"]),
                            refs=(ref,),
                            fix={"action": "disable_peripheral",
                                 "ref": ref, "choose_one": [periph, other]})

            # Per-bank MSSIO budget.  The family total of 38 is not the
            # binding constraint: the pins are split unevenly between the two
            # MSSIO banks, and a peripheral can only use its own bank's.
            per_bank_need, per_bank_have = {}, {}
            for periph in enabled:
                spec2 = MSS_PERIPHERALS.get(periph)
                if not spec2:
                    continue
                bk = spec2.get("bank", "")
                per_bank_need[bk] = (per_bank_need.get(bk, 0)
                                     + len(spec2["signals"]))
            for pin in inst.part.pins:
                if pin.name.startswith("MSSIO") and pin.bank:
                    per_bank_have[pin.bank] = per_bank_have.get(pin.bank, 0) + 1
            for bk in sorted(per_bank_need):
                have = per_bank_have.get(bk)
                if have is None:
                    continue
                need_bk = per_bank_need[bk]
                if need_bk > have:
                    yield self.err(
                        "%s: MSS bank %s needs %d I/O but only %d are bonded "
                        "out" % (ref, bk, need_bk, have), refs=(ref,),
                        fix={"action": "reduce_mss_peripherals_in_bank",
                             "ref": ref, "bank": bk,
                             "needed": need_bk, "available": have})
                else:
                    yield self.info(
                        "%s: MSS bank %s usage %d/%d"
                        % (ref, bk, need_bk, have), refs=(ref,))

            # family total
            need = sum(len(MSS_PERIPHERALS[p]["signals"])
                       for p in enabled if p in MSS_PERIPHERALS)
            budget = inst.part.attributes.get("mss_io_count", 0)
            if budget and need > budget:
                yield self.err(
                    "%s: enabled MSS peripherals need %d I/O but the device "
                    "bonds out %d" % (ref, need, budget), refs=(ref,),
                    fix={"action": "reduce_mss_peripherals", "ref": ref,
                         "needed": need, "available": budget})
            elif budget:
                yield self.info(
                    "%s: MSS I/O usage %d/%d" % (ref, need, budget),
                    refs=(ref,), data={"used": need, "available": budget})


class FabricIOBudget(Rule):
    id = "fpga.fabric_io_budget"
    description = "Fabric signal count must fit the bonded-out I/O"

    def check(self, design, ctx):
        for ref, inst in _programmables(design):
            budget = inst.part.attributes.get("fabric_io") or {}
            if not budget:
                continue
            used = design.used_pins(ref)
            per_bank: dict = {}
            for n in used:
                if not inst.part.has_pin(n):
                    continue
                p = inst.part.pin(n)
                if p.bank in budget and not p.is_power:
                    per_bank[p.bank] = per_bank.get(p.bank, 0) + 1
            total_used = sum(per_bank.values())
            total_avail = sum(budget.values())
            yield self.info(
                "%s fabric I/O: %d/%d used across banks %s"
                % (ref, total_used, total_avail, ",".join(sorted(budget))),
                refs=(ref,),
                data={"used": total_used, "available": total_avail,
                      "per_bank": per_bank})


class ConfigurationStrategy(Rule):
    id = "fpga.configuration"
    description = "An SRAM FPGA needs a boot device; a flash FPGA does not"

    def check(self, design, ctx):
        for ref, inst in _programmables(design):
            nonvolatile = inst.part.attributes.get("nonvolatile_config")
            has_flash = any(
                i.part.key.startswith("spi_flash") or "flash" in i.part.key
                for i in design.instances.values())
            if nonvolatile is False and not has_flash:
                yield self.err(
                    "%s is an SRAM-configured FPGA with no configuration "
                    "memory placed" % ref, refs=(ref,),
                    fix={"action": "add_boot_flash", "ref": ref})
            if nonvolatile is True:
                yield self.info(
                    "%s is flash-configured: the fabric bitstream is on-die; "
                    "external flash is only needed for the software payload"
                    % ref, refs=(ref,))


class BankAuxSupply(Rule):
    id = "fpga.bank_aux_supply"
    description = "VDDAUXx must track its bank's VDDIx, or sit at 2.5 V"

    def check(self, design, ctx):
        from bdgen.synth import aux_voltage_for

        for ref, inst in _programmables(design):
            # One finding per VDDAUX *group*, not per ball -- but every group
            # that is wrong has to be reported.  Breaking out of the pin loop
            # after the first fault hides the other banks entirely, and a
            # device with five mis-supplied VDDAUX rails then reads as one.
            reported = set()
            for pin in inst.part.pins:
                if not pin.supply.startswith("VDDAUX"):
                    continue
                if pin.supply in reported:
                    continue
                bank_id = pin.supply[len("VDDAUX"):]
                volts = inst.bank_voltages.get(bank_id)
                if volts is None:
                    continue
                want = aux_voltage_for(volts)
                net = design.net_of(ref, pin.number)
                if net is None:
                    reported.add(pin.supply)
                    yield self.err(
                        "%s: %s is not connected; bank %s at %.4g V needs it "
                        "at %.4g V" % (ref, pin.supply, bank_id, volts, want),
                        refs=(ref,),
                        fix={"action": "connect_supply", "ref": ref,
                             "supply": pin.supply, "voltage": want})
                    continue
                if net.voltage is not None and abs(net.voltage - want) > 0.011:
                    reported.add(pin.supply)
                    yield self.err(
                        "%s: %s is on %s at %.4g V but bank %s at %.4g V "
                        "requires %.4g V"
                        % (ref, pin.supply, net.name, net.voltage, bank_id,
                           volts, want),
                        refs=(ref,), nets=(net.name,),
                        fix={"action": "rewire_bank_supply", "ref": ref,
                             "supply": pin.supply, "required_v": want})


class TiedBankVoltages(Rule):
    id = "fpga.tied_banks"
    description = "Banks sharing a supply must be set to the same voltage"

    def check(self, design, ctx):
        for ref, inst in _programmables(design):
            for bid, bank in sorted(inst.part.banks.items()):
                if not bank.ties_to:
                    continue
                a = inst.bank_voltages.get(bid)
                b = inst.bank_voltages.get(bank.ties_to)
                if a is None or b is None:
                    continue
                if abs(a - b) > 0.011:
                    yield self.err(
                        "%s bank %s is tied to bank %s in the package "
                        "substrate but they are set to %.4g V and %.4g V"
                        % (ref, bid, bank.ties_to, a, b), refs=(ref,),
                        fix={"action": "set_bank_voltage", "ref": ref,
                             "bank": bid, "must_equal_bank": bank.ties_to})


class ProvisionalPinData(Rule):
    id = "fpga.provisional_pins"
    description = "Refuse to sign off a design built on invented pin numbers"
    severity = Severity.WARNING

    def check(self, design, ctx):
        for ref, inst in sorted(design.instances.items()):
            attrs = inst.part.attributes
            note = attrs.get(
                "provisional_note",
                "Pin numbers are placeholders; import the vendor pin table.")
            if attrs.get("provisional_pins"):
                yield self.warn(
                    "%s (%s): %s" % (ref, inst.part.mpn, note), refs=(ref,),
                    fix={"action": "import_pin_table", "ref": ref,
                         "part": inst.part.key},
                    data={"pin_source": attrs.get("pin_source", "generated")})
            elif attrs.get("pin_source_derived"):
                # Not invented, but inferred from a sibling part.  Still needs
                # a human to diff it against the vendor table.
                yield self.warn(
                    "%s (%s): ball map is derived, not transcribed. %s"
                    % (ref, inst.part.mpn, note), refs=(ref,),
                    fix={"action": "verify_pin_table", "ref": ref,
                         "part": inst.part.key},
                    data={"pin_source": attrs.get("pin_source")})
            elif attrs.get("pin_source", "").startswith("kicad-symbols"):
                yield self.info(
                    "%s (%s): ball map from %s, cross-checks passed"
                    % (ref, inst.part.mpn, attrs["pin_source"]), refs=(ref,),
                    data={"pin_source": attrs["pin_source"]})


class BindPlanRealised(Rule):
    id = "fpga.bind_plan"
    description = "A design built from an infeasible bind is not a design"

    def check(self, design, ctx):
        meta = design.metadata
        if "bind_feasible" not in meta:
            return
        unplaced = meta.get("unplaced_groups") or []
        short = meta.get("unplaced_signals") or []
        if meta.get("bind_feasible") and not unplaced and not short:
            yield self.info(
                "bind plan for %s is feasible and fully realised"
                % meta.get("target_device", "the target device"))
            return
        if unplaced:
            yield self.err(
                "%s cannot host %d signal group(s): %s -- the netlist is "
                "missing every signal in them"
                % (meta.get("target_device", "the target device"),
                   len(unplaced), ", ".join(sorted(set(unplaced)))),
                fix={"action": "rebind", "unplaced": sorted(set(unplaced)),
                     "see": meta.get("bind_blockers", [])},
                data={"blockers": meta.get("bind_blockers", [])})
        if short:
            banks = sorted({e.get("bank", "?") for e in short})
            groups = sorted({e.get("group", "?") for e in short})
            yield self.err(
                "%s ran out of I/O: %d signal(s) across %s could not be "
                "allocated in bank(s) %s"
                % (meta.get("target_device", "the target device"), len(short),
                   ", ".join(groups), ", ".join(banks)),
                fix={"action": "reduce_io_or_change_package",
                     "signals": [e["signal"] for e in short][:20]},
                data={"count": len(short), "banks": banks,
                      "signals": [e["signal"] for e in short][:20]})
        for blocker in meta.get("bind_blockers", []):
            yield self.err("bind blocker [%s]: %s"
                           % (blocker.get("code"), blocker.get("message")),
                           data=blocker)


def rules():
    return [BindPlanRealised(), BankVoltageDeclared(),
            BankAuxSupply(), TiedBankVoltages(), BankVoltageLegal(), BankSupplyNetMatches(),
            IOStandardFitsBank(), DifferentialPairIntegrity(), BankCapacity(),
            HardPeripheralConflict(), FabricIOBudget(),
            ConfigurationStrategy(), ProvisionalPinData()]
