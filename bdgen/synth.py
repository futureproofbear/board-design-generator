"""Turn a bind plan into real connectivity on the programmable device.

``bind()`` decides which bank each signal group lives in.  This module then
allocates concrete pins inside those banks, records the I/O standard on each
one, and creates the nets -- so the board file only has to wire the *other* end
of each net to whatever part it belongs to.
"""
from __future__ import annotations

from bdgen.model import IOStandard


def apply_bank_plan(builder, fpga_ref: str, bind_result) -> None:
    """Set every bank's supply voltage from the bind result."""
    inst = builder.design.instances[fpga_ref]
    for bank_id, volts in bind_result.bank_voltages.items():
        inst.bank_voltages[bank_id] = volts


def realise_groups(builder, fpga_ref: str, spec, bind_result,
                   skip: tuple = ()) -> dict:
    """Allocate pins and create nets for every placed signal group.

    Returns ``{signal_name: net_name}`` for differential groups the net name is
    the pair base, and the ``_P``/``_N`` nets are created underneath it.
    """
    design = builder.design
    placements = {p.group: p for p in bind_result.placements}
    created: dict = {}
    exhausted: list = []

    for group in spec.signal_groups():
        if group.name in skip:
            continue
        plc = placements.get(group.name)
        if plc is None:
            continue                       # unplaced; the report already says so

        for signal in group.signals:
          try:
            if group.differential:
                pins = builder.allocate(fpga_ref, plc.bank, 1,
                                        differential=True)
                pair = pins[0]
                pp, pn = pair["P"], pair["N"]
                for pin, pol in ((pp, "P"), (pn, "N")):
                    design.connect(
                        "%s_%s" % (signal, pol), (fpga_ref, pin.number),
                        net_class=group.net_class, diff_pair=signal,
                        polarity=pol)
                    builder.design.instances[fpga_ref].io_standards[
                        pin.number] = plc.io_standard
                created[signal] = signal
                if group.matched_group:
                    for pol in ("P", "N"):
                        design.nets["%s_%s" % (signal, pol)].notes = (
                            "group:" + group.matched_group)
            else:
                pin = builder.allocate(fpga_ref, plc.bank, 1)[0]
                design.connect(signal, (fpga_ref, pin.number),
                               net_class=group.net_class)
                builder.design.instances[fpga_ref].io_standards[
                    pin.number] = plc.io_standard
                created[signal] = signal
                if group.matched_group:
                    design.nets[signal].notes = "group:" + group.matched_group
          except RuntimeError as exc:
            # The bank ran out of pins.  Record it and carry on so the rule
            # engine can report the whole picture instead of the build dying
            # on the first signal that did not fit.
            exhausted.append({"group": group.name, "signal": signal,
                              "bank": plc.bank, "detail": str(exc)})

    if exhausted:
        design.metadata.setdefault("unplaced_signals", []).extend(exhausted)
        for e in exhausted:
            grp = e["group"]
            if grp not in bind_result.unplaced:
                bind_result.unplaced.append(grp)
        bind_result.feasible = False
        design.metadata["bind_feasible"] = False
        design.metadata["unplaced_groups"] = list(bind_result.unplaced)

    return created


def connect_bank_supplies(builder, fpga_ref: str, rail_for_voltage: dict,
                          default_rails: dict = None) -> dict:
    """Wire each bank's VDDI pins to the rail carrying that voltage.

    ``rail_for_voltage`` maps a voltage to a rail net name.  Banks whose
    voltage has no rail are reported back so the caller can add one.
    """
    design = builder.design
    inst = design.instances[fpga_ref]
    missing: dict = {}

    for bank_id, bank in inst.part.banks.items():
        if not bank.supply_pin_name:
            continue
        volts = inst.bank_voltages.get(bank_id)
        if volts is None:
            # An unused bank must still be powered; park it at the lowest
            # legal voltage so leakage paths through the ESD diodes are safe.
            if (default_rails or {}).get(bank_id) is None:
                continue
            volts = default_rails[bank_id]
            inst.bank_voltages[bank_id] = volts
        rail = rail_for_voltage.get(round(volts, 3))
        if rail is None:
            missing[bank_id] = volts
            continue
        for p in inst.part.power_pins(bank.supply_pin_name):
            design.connect(rail, (fpga_ref, p.number))
    return missing


def aux_voltage_for(bank_volts: float) -> float:
    """VDDAUXx that a bank at ``bank_volts`` requires.

    PolarFire SoC datasheet DS00004248, recommended operating conditions:
    "VDDAUXx must be connected to the VDDIx supply for that bank. If VDDIx for
    a given GPIO bank is <2.5V nominal, VDDAUXx per I/O bank must be powered at
    2.5V nominal."
    """
    return bank_volts if bank_volts >= 2.5 else 2.5


def connect_unused_bank_supplies(builder, fpga_ref: str,
                                 rail_for_voltage: dict,
                                 default_v: float = 1.8) -> dict:
    """Power the VDDIx/VDDAUXx of banks that carry no I/O.

    A bank with nothing routed to it still has to be supplied: leaving VDDIx
    floating leaves a leakage path through the I/O ESD diodes.  MPFS095T-FCVG784
    bonds out bank 7's supplies even though it bonds out none of its I/O, which
    is exactly the case that gets missed.
    """
    design = builder.design
    inst = design.instances[fpga_ref]
    wired = {}
    for pin in inst.part.pins:
        sup = pin.supply
        if not (sup.startswith("VDDI") or sup.startswith("VDDAUX")):
            continue
        bank_id = sup[len("VDDAUX"):] if sup.startswith("VDDAUX")             else sup[len("VDDI"):]
        if bank_id in inst.bank_voltages:
            continue                       # a used bank; handled elsewhere
        if design.net_of(fpga_ref, pin.number) is not None:
            continue
        volts = (aux_voltage_for(default_v) if sup.startswith("VDDAUX")
                 else default_v)
        rail = rail_for_voltage.get(round(volts, 3))
        if rail is None:
            continue
        design.connect(rail, (fpga_ref, pin.number))
        wired[sup] = (bank_id, volts, rail)
    return wired


def connect_aux_supplies(builder, fpga_ref: str,
                         rail_for_voltage: dict) -> dict:
    """Wire every VDDAUXx to the rail its bank's VDDIx implies."""
    design = builder.design
    inst = design.instances[fpga_ref]
    wired, missing = {}, {}

    for pin in inst.part.pins:
        if not pin.supply.startswith("VDDAUX"):
            continue
        bank_id = pin.supply[len("VDDAUX"):]
        volts = inst.bank_voltages.get(bank_id)
        if volts is None:
            continue
        aux = aux_voltage_for(volts)
        rail = rail_for_voltage.get(round(aux, 3))
        if rail is None:
            missing[pin.supply] = aux
            continue
        design.connect(rail, (fpga_ref, pin.number))
        wired[pin.supply] = (bank_id, volts, aux, rail)
    return {"wired": wired, "missing": missing}


def connect_core_supplies(builder, fpga_ref: str, mapping: dict) -> list:
    """Wire the device's own rails (VDD, VDD18, ...) to board nets.

    ``mapping`` is ``{device rail name: board net name}``.  Unmapped rails are
    returned so the caller can decide whether they are genuinely unused.
    """
    design = builder.design
    inst = design.instances[fpga_ref]
    unmapped = []
    for rail_name in inst.part.rails:
        net = mapping.get(rail_name)
        pins = inst.part.power_pins(rail_name)
        if not pins:
            continue
        if net is None:
            unmapped.append(rail_name)
            continue
        for p in pins:
            design.connect(net, (fpga_ref, p.number))
    return unmapped


def ground_device(builder, fpga_ref: str, gnd_net: str = "GND") -> int:
    design = builder.design
    inst = design.instances[fpga_ref]
    n = 0
    for name in ("VSS", "GND", "VSSA"):
        for p in inst.part.power_pins(name):
            design.connect(gnd_net, (fpga_ref, p.number))
            n += 1
    return n


def wire_mss_peripheral(builder, fpga_ref: str, peripheral: str,
                        signal_map: dict) -> list:
    """Connect an MSS hard peripheral's signals to board nets.

    ``signal_map`` is ``{MSS signal name: net name}``.

    Which *specific* MSSIO ball a given peripheral signal lands on is not a
    board decision -- it is chosen in Libero's MSS Configurator, within the
    bank that peripheral is wired to.  So this allocates the next free pin in
    that bank and records the intended function against it, rather than
    pretending the ball is predetermined.  The recorded intent is what the
    netlist and the MSS Configurator have to agree on.
    """
    from bdgen.library.devices import MSS_PERIPHERALS

    design = builder.design
    inst = design.instances[fpga_ref]
    spec = MSS_PERIPHERALS.get(peripheral, {})
    bank = spec.get("bank", "")
    intent = inst.attributes.setdefault("mss_pin_intent", {})
    unwired = []

    for sig, net in signal_map.items():
        # an explicitly named pin wins, if the part model has one
        pins = inst.part.pins_with_function(sig)
        if pins:
            pin = pins[0]
        elif bank:
            try:
                pin = builder.allocate(fpga_ref, bank, 1)[0]
            except RuntimeError:
                unwired.append(sig)
                continue
        else:
            unwired.append(sig)
            continue
        design.connect(net, (fpga_ref, pin.number))
        intent[pin.number] = {"peripheral": peripheral, "signal": sig,
                              "net": net, "bank": bank}

    builder.enable_mss(fpga_ref, peripheral)
    return unwired


def wire_named(builder, ref: str, mapping: dict, **kw) -> list:
    """Connect a part's pins by *pin name* to nets. Returns names not found."""
    design = builder.design
    part = design.instances[ref].part
    missing = []
    for pin_name, net in mapping.items():
        pins = part.pins_named(pin_name)
        if not pins:
            missing.append(pin_name)
            continue
        for p in pins:
            design.connect(net, (ref, p.number), **kw)
    return missing
