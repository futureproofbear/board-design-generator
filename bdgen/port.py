"""Bind a device-independent BoardSpec to a concrete programmable device.

The interesting part of a device swap is not renaming pins, it is discovering
what the new silicon cannot do.  ``bind()`` solves the bank-assignment problem
and, when it is unsatisfiable, says precisely which constraint failed and what
the cheapest escapes are -- rather than emitting a design that only falls over
in the vendor tool.

Bank assignment is a colouring problem: each signal group demands an I/O
standard, each standard demands a bank supply voltage, and each fabric bank can
hold exactly one voltage.  Groups are packed into banks by voltage; if the
number of distinct required voltages exceeds the number of fabric banks that can
supply them, the port is infeasible as specified.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from bdgen.model import BankKind, IOStandard, Severity

FABRIC_KINDS = (BankKind.HSIO, BankKind.GPIO, BankKind.PL_IO)


@dataclass
class GroupPlacement:
    group: str
    bank: str
    voltage: float
    io_standard: IOStandard
    pins: int
    substituted: bool = False
    original_standard: str = ""
    note: str = ""


@dataclass
class Finding:
    severity: Severity
    code: str
    message: str
    detail: dict = field(default_factory=dict)
    options: list = field(default_factory=list)

    def to_dict(self) -> dict:
        d = {"severity": self.severity.value, "code": self.code,
             "message": self.message}
        if self.detail:
            d["detail"] = self.detail
        if self.options:
            d["options"] = self.options
        return d


@dataclass
class BindResult:
    device: str
    spec: str
    feasible: bool = True
    placements: list = field(default_factory=list)
    bank_voltages: dict = field(default_factory=dict)
    peripheral_map: dict = field(default_factory=dict)
    findings: list = field(default_factory=list)
    unplaced: list = field(default_factory=list)
    #: {root bank: [banks pooled into it]} where supplies are physically tied
    bank_members: dict = field(default_factory=dict)

    def errors(self) -> list:
        return [f for f in self.findings if f.severity is Severity.ERROR]

    def to_dict(self) -> dict:
        return {
            "device": self.device,
            "spec": self.spec,
            "feasible": self.feasible,
            "bank_voltages": self.bank_voltages,
            "bank_members": self.bank_members,
            "placements": [
                {"group": p.group, "bank": p.bank, "voltage": p.voltage,
                 "io_standard": p.io_standard.value, "pins": p.pins,
                 "substituted": p.substituted,
                 "original_standard": p.original_standard or None,
                 "note": p.note or None}
                for p in self.placements],
            "unplaced": self.unplaced,
            "peripheral_map": self.peripheral_map,
            "findings": [f.to_dict() for f in self.findings],
        }

    def text(self) -> str:
        lines = ["Bind %s -> %s: %s"
                 % (self.spec, self.device,
                    "FEASIBLE" if self.feasible else "INFEASIBLE")]
        lines.append("-" * len(lines[0]))
        if self.bank_voltages:
            lines.append("Bank plan:")
            for b, v in sorted(self.bank_voltages.items()):
                groups = [p.group for p in self.placements if p.bank == b]
                pins = sum(p.pins for p in self.placements if p.bank == b)
                lines.append("  bank %-4s %.4g V  %3d pins  %s"
                             % (b, v, pins, ", ".join(groups)))
        if self.unplaced:
            lines.append("Unplaced groups: " + ", ".join(self.unplaced))
        if self.peripheral_map:
            lines.append("Peripherals:")
            for k, v in sorted(self.peripheral_map.items()):
                lines.append("  %-10s %s" % (k, v))
        if self.findings:
            lines.append("Findings:")
            for f in self.findings:
                lines.append("  %-8s %-26s %s"
                             % (f.severity.value.upper(), f.code, f.message))
                for opt in f.options:
                    lines.append("             option: " + opt)
        return "\n".join(lines)


# --------------------------------------------------------------------------

def _required_voltage(std: IOStandard) -> float:
    return std.rail


def _bank_supports(bank, std: IOStandard, volts: float) -> bool:
    """Can this bank, at this voltage, carry this I/O standard?"""
    if not bank.permits(volts):
        return False
    if std.differential:
        # LVDS is legal on 1.8 V and 2.5 V GPIO; HSIO has no true differential
        # output driver, so it can only receive.
        if std in (IOStandard.LVDS, IOStandard.LVDS25):
            return volts in (1.8, 2.5) or abs(volts - 1.8) < 0.011 \
                or abs(volts - 2.5) < 0.011
        return bank.kind is not BankKind.HSIO
    need = _required_voltage(std)
    return need is None or abs(need - volts) < 0.011


def bind(spec, device_part, prefer_package_note: bool = True) -> BindResult:
    """Assign every fabric signal group of ``spec`` to a bank of ``device_part``."""
    res = BindResult(device=device_part.mpn, spec=spec.name)

    all_fabric = {bid: b for bid, b in device_part.banks.items()
                  if b.kind in FABRIC_KINDS}

    # Banks that physically share a supply cannot hold different voltages, so
    # they are pooled into the one they tie to.  On MPFS095T-FCVG484 twelve
    # bank-9 I/O are bonded to bank-1 power in the substrate; treating them as
    # an independent bank would invent a second 3.3 V-capable bank that the
    # silicon does not have.
    def root_of(bid):
        seen = set()
        while bid in all_fabric and all_fabric[bid].ties_to:
            if bid in seen:
                break
            seen.add(bid)
            bid = all_fabric[bid].ties_to
        return bid

    pooled = {}
    for bid in all_fabric:
        pooled.setdefault(root_of(bid), []).append(bid)

    fabric_banks = {r: all_fabric[r] for r in pooled}
    capacity = {r: sum(len([p for p in device_part.pins_in_bank(m)
                            if not p.is_power])
                       for m in members)
                for r, members in pooled.items()}
    res.bank_members = {r: sorted(m) for r, m in pooled.items() if len(m) > 1}

    groups = sorted(spec.signal_groups(),
                    key=lambda g: (-g.pin_count, g.name))

    # -- 1. what voltage does each group want? ---------------------------
    demand: dict = {}
    for g in groups:
        v = _required_voltage(g.io_standard)
        demand.setdefault(v, []).append(g)

    voltages = sorted(v for v in demand if v is not None)

    # -- 2. which banks can supply each voltage? -------------------------
    suppliers = {
        v: [bid for bid, b in fabric_banks.items() if b.permits(v)]
        for v in voltages
    }

    # -- 3. pack ---------------------------------------------------------
    # Each bank holds exactly one voltage, but a voltage class may span as many
    # banks as it needs.  Voltages that few banks can supply are committed
    # first, so a flexible class does not squat on the only bank a rigid one
    # could have used.
    assigned: dict = {}          # bank -> voltage
    used: dict = {bid: 0 for bid in fabric_banks}

    def _place_group(g, std, volts) -> str:
        """Put one group in a bank at ``volts``; return the bank id or ""."""
        cands = [bid for bid, b in fabric_banks.items()
                 if b.permits(volts)
                 and assigned.get(bid, volts) == volts
                 and _bank_supports(b, std, volts)
                 and capacity[bid] - used[bid] >= g.pin_count]
        if not cands:
            return ""
        # fill an already-committed bank before opening a new one
        cands.sort(key=lambda b: (assigned.get(b) is None,
                                  -(capacity[b] - used[b])))
        bid = cands[0]
        assigned[bid] = volts
        used[bid] += g.pin_count
        return bid

    order = sorted(voltages,
                   key=lambda v: (len(suppliers[v]),
                                  -sum(g.pin_count for g in demand[v])))
    for v in order:
        # largest groups first: they are the hardest to fit
        for g in sorted(demand[v], key=lambda g: -g.pin_count):
            bid = _place_group(g, g.io_standard, v)
            if bid:
                res.placements.append(GroupPlacement(
                    group=g.name, bank=bid, voltage=v,
                    io_standard=g.io_standard, pins=g.pin_count))
                continue

            # -- try an alternative standard on a different bank voltage --
            if _try_substitution(res, g, fabric_banks, capacity, used,
                                 assigned, _place_group):
                continue

            res.feasible = False
            res.unplaced.append(g.name)
            res.findings.append(_explain_voltage_failure(
                v, [g], fabric_banks, capacity, used, assigned))

    res.bank_voltages = dict(assigned)

    # -- 4. capacity and utilisation notes -------------------------------
    for bid, v in sorted(assigned.items()):
        pins = used[bid]
        cap = capacity[bid]
        if pins > cap:
            res.feasible = False
            res.findings.append(Finding(
                Severity.ERROR, "bank.overflow",
                "bank %s needs %d pins but only has %d" % (bid, pins, cap),
                detail={"bank": bid, "needed": pins, "available": cap}))
        else:
            res.findings.append(Finding(
                Severity.INFO, "bank.utilisation",
                "bank %s at %.4g V uses %d/%d pins" % (bid, v, pins, cap),
                detail={"bank": bid, "used": pins, "available": cap}))

    # -- 5. differential drive capability --------------------------------
    for p in res.placements:
        bank = fabric_banks.get(p.bank)
        if bank is None or not p.io_standard.differential:
            continue
        grp = spec.group(p.group)
        if bank.kind is BankKind.HSIO and grp.direction == "output":
            res.findings.append(Finding(
                Severity.ERROR, "bank.no_diff_driver",
                "%s drives %s out of HSIO bank %s, which has no true "
                "differential output driver"
                % (p.group, p.io_standard.value, p.bank),
                detail={"group": p.group, "bank": p.bank},
                options=["move the group to a GPIO bank",
                         "use an external LVDS driver"]))
            res.feasible = False
        elif bank.kind is BankKind.HSIO:
            res.findings.append(Finding(
                Severity.WARNING, "bank.no_diff_termination",
                "%s receives %s on HSIO bank %s, which has no on-die 100 ohm "
                "differential termination; fit external 100 ohm resistors"
                % (p.group, p.io_standard.value, p.bank),
                detail={"group": p.group, "bank": p.bank}))

    # -- 6. peripherals ---------------------------------------------------
    res.peripheral_map = _map_peripherals(spec, device_part, res)

    # -- 7. total I/O headroom -------------------------------------------
    total_need = spec.total_fabric_pins()
    total_have = sum(capacity.values())
    res.findings.append(Finding(
        Severity.INFO, "fabric.io_budget",
        "spec needs %d fabric pins; %s bonds out %d across banks %s"
        % (total_need, device_part.mpn, total_have,
           ",".join(sorted(fabric_banks))),
        detail={"needed": total_need, "available": total_have}))

    if prefer_package_note and not res.feasible:
        res.findings.append(_package_escape(device_part, voltages))

    return res


def _try_substitution(res, g, fabric_banks, capacity, used, assigned,
                      place_group) -> bool:
    """Place a group by renegotiating its I/O standard, if that is permitted.

    A group whose far-end part fixes the logic level returns no alternatives,
    so this correctly refuses to "solve" the problem by inventing a voltage the
    attached silicon cannot accept.
    """
    for alt in g.alternatives():
        if alt is g.io_standard:
            continue
        av = _required_voltage(alt)
        if av is None:
            continue
        bid = place_group(g, alt, av)
        if not bid:
            continue
        res.placements.append(GroupPlacement(
            group=g.name, bank=bid, voltage=av, io_standard=alt,
            pins=g.pin_count, substituted=True,
            original_standard=g.io_standard.value,
            note="substituted %s for %s to fit bank %s"
                 % (alt.value, g.io_standard.value, bid)))
        res.findings.append(Finding(
            Severity.WARNING, "io.standard_substituted",
            "%s moved from %s to %s to fit bank %s at %.4g V"
            % (g.name, g.io_standard.value, alt.value, bid, av),
            detail={"group": g.name, "from": g.io_standard.value,
                    "to": alt.value, "bank": bid}))
        return True

    if g.level_fixed:
        res.findings.append(Finding(
            Severity.INFO, "io.level_fixed",
            "%s cannot be re-standardised: %s"
            % (g.name, g.level_fixed_reason or "level fixed by the far end"),
            detail={"group": g.name,
                    "io_standard": g.io_standard.value}))
    return False


def _explain_voltage_failure(voltage, groups, fabric_banks, capacity, used,
                             assigned) -> Finding:
    """Say exactly why a voltage class could not be placed."""
    need = sum(g.pin_count for g in groups)
    can_supply = [bid for bid, b in fabric_banks.items() if b.permits(voltage)]
    taken = {bid: assigned[bid] for bid in can_supply if bid in assigned}

    if not can_supply:
        limits = ", ".join(
            "bank %s (%s) max %.4g V"
            % (bid, b.kind.value, max(b.allowed_voltages or [0]))
            for bid, b in sorted(fabric_banks.items()))
        return Finding(
            Severity.ERROR, "bank.voltage_unavailable",
            "no fabric bank can supply %.4g V for %s (%d pins); %s"
            % (voltage, ", ".join(g.name for g in groups), need, limits),
            detail={"voltage": voltage, "pins": need,
                    "groups": [g.name for g in groups]},
            options=[
                "level-shift these signals to a supported bank voltage",
                "choose a package with an additional GPIO bank",
                "replace the peripheral with one having a lower-voltage or "
                "differential interface",
            ])

    return Finding(
        Severity.ERROR, "bank.voltage_contention",
        "%.4g V is supported only by bank(s) %s, already committed to %s; "
        "%s needs %d pins at %.4g V"
        % (voltage, ",".join(sorted(can_supply)),
           ", ".join("%s=%.4gV" % (b, v) for b, v in sorted(taken.items()))
           or "nothing",
           ", ".join(g.name for g in groups), need, voltage),
        detail={"voltage": voltage, "pins": need,
                "candidate_banks": sorted(can_supply),
                "already_assigned": {k: v for k, v in taken.items()},
                "groups": [g.name for g in groups]},
        options=[
            "level-shift the group onto an already-assigned bank voltage",
            "choose a package that bonds out a second bank of this type",
            "re-reference the peripheral to the assigned bank voltage if its "
            "datasheet permits",
        ])


def _package_escape(device_part, voltages) -> Finding:
    """Suggest a package of the same die with more banks of the needed type."""
    from bdgen.library.devices import MPFS095T_BANKS

    if device_part.attributes.get("family") != "polarfire_soc":
        return Finding(Severity.INFO, "package.no_suggestion",
                       "no alternative package data for this family")
    return Finding(
        Severity.INFO, "package.alternative",
        "MPFS095T-FCVG484 bonds out one GPIO bank (1) and one HSIO bank (0). "
        "MPFS095T-FCVG784 bonds out two GPIO banks (1 and 9) and two HSIO "
        "banks (0 and 8), which resolves a two-voltage fabric requirement "
        "without changing die.",
        detail={"current_package": "FCVG484",
                "suggested_package": "FCVG784",
                "distinct_fabric_voltages_required": sorted(
                    v for v in voltages if v is not None)},
        options=["MPFS095T-1FCVG784I: same 93K die, 784 balls, 23x23 mm"])


def _map_peripherals(spec, device_part, res) -> dict:
    """Resolve each PeripheralNeed against the device's hard macros."""
    family = device_part.attributes.get("family", "")
    out: dict = {}
    for need in spec.peripherals:
        provider = need.providers.get(family)
        if provider:
            out[need.name] = provider
            continue
        out[need.name] = "UNMAPPED"
        if need.required:
            res.findings.append(Finding(
                Severity.ERROR, "peripheral.unmapped",
                "no %s provider declared for family %r (needed by %s)"
                % (need.kind, family, need.name),
                detail={"peripheral": need.name, "kind": need.kind}))
            res.feasible = False

    # PolarFire-specific: SDIO and eMMC contend for bank 4.
    if family == "polarfire_soc":
        kinds = [n.kind for n in spec.peripherals]
        if kinds.count("sdcard") and "emmc" in kinds:
            res.findings.append(Finding(
                Severity.ERROR, "peripheral.mss_conflict",
                "MSS SDIO and eMMC share bank 4 pins; only one may be fitted",
                options=["fit an SD socket only", "fit eMMC only",
                         "add a mux, as the Icicle Kit does"]))
            res.feasible = False
    return out


# --------------------------------------------------------------------------

def diff_bindings(reference: BindResult, target: BindResult) -> dict:
    """What changed between the reference device and the ported one."""
    ref_by_group = {p.group: p for p in reference.placements}
    tgt_by_group = {p.group: p for p in target.placements}

    moved, restandardised, dropped = [], [], []
    for name, rp in sorted(ref_by_group.items()):
        tp = tgt_by_group.get(name)
        if tp is None:
            dropped.append(name)
            continue
        if tp.bank != rp.bank or abs(tp.voltage - rp.voltage) > 0.011:
            moved.append({
                "group": name,
                "from": {"bank": rp.bank, "voltage": rp.voltage},
                "to": {"bank": tp.bank, "voltage": tp.voltage},
            })
        if tp.io_standard is not rp.io_standard:
            restandardised.append({
                "group": name,
                "from": rp.io_standard.value,
                "to": tp.io_standard.value,
            })

    return {
        "reference_device": reference.device,
        "target_device": target.device,
        "reference_feasible": reference.feasible,
        "target_feasible": target.feasible,
        "groups_moved": moved,
        "io_standards_changed": restandardised,
        "groups_unplaced_on_target": dropped + list(target.unplaced),
        "peripheral_changes": {
            k: {"from": reference.peripheral_map.get(k),
                "to": target.peripheral_map.get(k)}
            for k in sorted(set(reference.peripheral_map)
                            | set(target.peripheral_map))
            if reference.peripheral_map.get(k) != target.peripheral_map.get(k)
        },
    }
