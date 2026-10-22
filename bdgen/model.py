"""Core data model for board designs.

Everything downstream -- rules, port mapping, KiCad emission -- operates on the
objects defined here.  The model is deliberately declarative so that a design can
be built, serialised, diffed and re-checked without side effects.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Iterable


# --------------------------------------------------------------------------
# Enumerations
# --------------------------------------------------------------------------

class PinType(str, Enum):
    INPUT = "input"
    OUTPUT = "output"
    BIDIR = "bidir"
    TRISTATE = "tristate"
    PASSIVE = "passive"
    POWER_IN = "power_in"
    POWER_OUT = "power_out"
    OPEN_COLLECTOR = "open_collector"
    NC = "no_connect"
    UNSPECIFIED = "unspecified"


class BankKind(str, Enum):
    """Class of an FPGA I/O bank.  Drives what may legally be assigned to it."""
    HSIO = "hsio"            # high-speed I/O, 1.1-1.8 V
    GPIO = "gpio"            # general purpose, 1.2-3.3 V
    MSSIO = "mssio"          # hard processor subsystem I/O
    MSS_DDR = "mss_ddr"      # hard memory controller
    MSS_SGMII = "mss_sgmii"  # hard ethernet serdes
    JTAG = "jtag"            # JTAG / dedicated
    XCVR = "xcvr"            # gigabit transceiver
    PS_MIO = "ps_mio"        # Zynq processing-system multiplexed I/O
    PL_IO = "pl_io"          # Zynq programmable-logic bank
    NONE = "none"            # not an I/O bank (discrete parts)


class IOStandard(str, Enum):
    LVCMOS12 = "LVCMOS12"
    LVCMOS15 = "LVCMOS15"
    LVCMOS18 = "LVCMOS18"
    LVCMOS25 = "LVCMOS25"
    LVCMOS33 = "LVCMOS33"
    LVDS = "LVDS"
    LVDS25 = "LVDS25"
    MINI_LVDS = "MINI_LVDS"
    SSTL15 = "SSTL15"
    SSTL135 = "SSTL135"
    POD12 = "POD12"
    HSTL18 = "HSTL18"
    SGMII = "SGMII"
    ANALOG = "ANALOG"

    @property
    def rail(self):
        """Nominal bank supply voltage required by this standard, in volts."""
        return _IOSTD_RAIL.get(self)

    @property
    def differential(self) -> bool:
        return self in (IOStandard.LVDS, IOStandard.LVDS25,
                        IOStandard.MINI_LVDS, IOStandard.SGMII)


# LVDS on PolarFire GPIO banks is legal on 1.8 V and 2.5 V; the tuple form lets
# the bank checker accept either without inventing a second enum member.
_IOSTD_RAIL = {
    IOStandard.LVCMOS12: 1.2,
    IOStandard.LVCMOS15: 1.5,
    IOStandard.LVCMOS18: 1.8,
    IOStandard.LVCMOS25: 2.5,
    IOStandard.LVCMOS33: 3.3,
    IOStandard.LVDS: 1.8,
    IOStandard.LVDS25: 2.5,
    IOStandard.MINI_LVDS: 2.5,
    IOStandard.SSTL15: 1.5,
    IOStandard.SSTL135: 1.35,
    IOStandard.POD12: 1.2,
    IOStandard.HSTL18: 1.8,
    IOStandard.SGMII: 2.5,
    IOStandard.ANALOG: None,
}


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"

    @property
    def rank(self) -> int:
        return {"error": 2, "warning": 1, "info": 0}[self.value]


# --------------------------------------------------------------------------
# Parts
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Pin:
    """One physical pin/ball of a part."""
    number: str                       # package designator, e.g. "AB12"
    name: str                         # functional name, e.g. "HSIO34PB0"
    type: PinType = PinType.UNSPECIFIED
    bank: str = ""                    # I/O bank id this pin belongs to
    pair: str = ""                    # differential pair id shared with partner
    polarity: str = ""                # "P" or "N" within the pair
    supply: str = ""                  # for power pins: rail name, e.g. "VDD18"
    functions: tuple = ()             # muxable functions, e.g. ("GEM0_TXD0",)

    @property
    def is_power(self) -> bool:
        return self.type in (PinType.POWER_IN, PinType.POWER_OUT)


@dataclass
class Bank:
    """An I/O bank with a single supply voltage."""
    id: str
    kind: BankKind
    allowed_voltages: tuple = ()
    supply_pin_name: str = ""         # e.g. "VDDI0"
    notes: str = ""
    #: Another bank whose supply this one physically shares, so the two can
    #: never be set to different voltages.  On MPFS095T-FCVG484 twelve bank-9
    #: I/O are bonded to bank-1 power inside the package substrate.  Declared
    #: last so existing positional Bank(...) calls keep their meaning.
    ties_to: str = ""

    def permits(self, volts: float) -> bool:
        if not self.allowed_voltages:
            return True
        return any(abs(volts - v) < 0.011 for v in self.allowed_voltages)


@dataclass
class Part:
    """A library part definition (symbol + package + electrical envelope)."""
    key: str                          # library key, e.g. "mpfs095t_fcvg484"
    mpn: str
    manufacturer: str = ""
    description: str = ""
    footprint: str = ""
    datasheet: str = ""
    pins: list = field(default_factory=list)
    banks: dict = field(default_factory=dict)
    rails: dict = field(default_factory=dict)   # supply requirements
    attributes: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.reindex()

    def reindex(self) -> None:
        self._by_number = {p.number: p for p in self.pins}
        self._by_name = {}
        for p in self.pins:
            self._by_name.setdefault(p.name, []).append(p)

    def pin(self, ref: str) -> Pin:
        if ref in self._by_number:
            return self._by_number[ref]
        hits = self._by_name.get(ref)
        if hits:
            return hits[0]
        raise KeyError("%s: no pin %r" % (self.key, ref))

    def has_pin(self, ref: str) -> bool:
        return ref in self._by_number or ref in self._by_name

    def pins_named(self, ref: str) -> list:
        if ref in self._by_name:
            return list(self._by_name[ref])
        if ref in self._by_number:
            return [self._by_number[ref]]
        return []

    def pins_in_bank(self, bank_id: str) -> list:
        return [p for p in self.pins if p.bank == bank_id]

    def power_pins(self, supply: str) -> list:
        return [p for p in self.pins if p.supply == supply]

    def pins_with_function(self, fn: str) -> list:
        return [p for p in self.pins if fn in p.functions]

    def free_io_pins(self, bank_id: str, used: set) -> list:
        return [p for p in self.pins_in_bank(bank_id)
                if p.number not in used and not p.is_power
                and p.type is not PinType.NC]


# --------------------------------------------------------------------------
# Design
# --------------------------------------------------------------------------

@dataclass
class Instance:
    """A placed part: a reference designator bound to a library part.

    ``mpn``/``manufacturer`` shadow the library part's.  They exist because a
    generic passive is one ``Part`` shared by hundreds of instances -- every
    resistor on the board is library key "R" -- while the thing you order is
    decided per instance by its value and its footprint.  Holding the ordering
    code on the part meant 366 of 431 placements shipped the same placeholder
    string, which is how "CAP" reached the BOM (DECISIONS D-035 finding 4).
    """
    ref: str                          # "U1", "R14"
    part: Part
    value: str = ""
    footprint: str = ""
    bank_voltages: dict = field(default_factory=dict)
    io_standards: dict = field(default_factory=dict)   # pin number -> IOStandard
    dnp: bool = False
    attributes: dict = field(default_factory=dict)
    #: instance-specific ordering code, empty when the part's own applies
    mpn: str = ""
    manufacturer: str = ""
    #: where ``mpn`` came from, or why there is none -- the same provenance
    #: discipline ``pin_source`` applies to pin data.  Never silently blank
    #: once a resolver has looked at the instance.
    mpn_source: str = ""
    #: pins deliberately left open on this placement: pin number -> reason.
    #: A pin that is NC on the part itself needs no entry; this is for a pin
    #: that could be used and is not (a spare I/O, an unused channel).  The
    #: reason is required so that "open on purpose" can be told from "forgot".
    no_connect: dict = field(default_factory=dict)

    @property
    def display_value(self) -> str:
        return self.value or self.part.mpn

    @property
    def bom_mpn(self) -> str:
        """The ordering code for this placement, or "" if there is not one.

        A part whose library entry is flagged ``mpn_placeholder`` reports ""
        rather than its placeholder string.  An empty cell in a BOM stops an
        order; "CAP" in an empty cell's place gets quoted, sourced and fitted.
        """
        if self.mpn:
            return self.mpn
        if self.part.attributes.get("mpn_placeholder"):
            return ""
        return self.part.mpn

    @property
    def bom_manufacturer(self) -> str:
        return self.manufacturer or self.part.manufacturer

    @property
    def bom_mpn_source(self) -> str:
        return self.mpn_source or self.part.attributes.get("mpn_source", "")


@dataclass(frozen=True)
class Connection:
    ref: str      # instance reference designator
    pin: str      # pin number on that instance


@dataclass
class Net:
    name: str
    connections: list = field(default_factory=list)
    net_class: str = "default"
    voltage: object = None            # set for power rails
    is_power: bool = False
    diff_pair: str = ""
    polarity: str = ""
    notes: str = ""

    def add(self, ref: str, pin: str) -> None:
        c = Connection(ref, pin)
        if c not in self.connections:
            self.connections.append(c)


@dataclass
class Rail:
    """A node in the power tree."""
    name: str
    voltage: float
    source_ref: str = ""              # instance that generates it
    parent: str = ""                  # upstream rail name
    budget_ma: float = 0.0            # capability of the source
    sequence_group: int = 0           # lower powers up first
    #: dcdc | ldo | linear | switch | input | derived.  A "switch" is a pass
    #: element -- a load switch, an ideal-diode ORing FET -- which carries its
    #: parent's voltage through rather than regulating a new one, so the
    #: headroom rules that apply to a linear regulator do not apply to it.
    kind: str = "dcdc"
    notes: str = ""


@dataclass
class Load:
    """A declared current draw on a rail, used by the power budget checker."""
    rail: str
    ref: str
    current_ma: float
    description: str = ""


@dataclass
class Design:
    name: str
    description: str = ""
    instances: dict = field(default_factory=dict)
    nets: dict = field(default_factory=dict)
    rails: dict = field(default_factory=dict)
    loads: list = field(default_factory=list)
    metadata: dict = field(default_factory=dict)

    # -- construction -----------------------------------------------------
    def add_instance(self, inst: Instance) -> Instance:
        if inst.ref in self.instances:
            raise ValueError("duplicate reference designator " + inst.ref)
        self.instances[inst.ref] = inst
        return inst

    def net(self, name: str, **kw) -> Net:
        n = self.nets.get(name)
        if n is None:
            n = Net(name=name, **kw)
            self.nets[name] = n
        elif kw:
            for k, v in kw.items():
                setattr(n, k, v)
        return n

    def connect(self, net_name: str, *pins, **kw) -> Net:
        """connect("VDD", ("U1", "A1"), ("C3", "1"))

        Every endpoint is validated against the part.  Silently accepting a
        pin that does not exist is the single easiest way to emit a netlist
        that looks complete and is not.
        """
        n = self.net(net_name, **kw)
        for ref, pin in pins:
            inst = self.instances.get(ref)
            if inst is None:
                raise KeyError("net %s: no instance %r" % (net_name, ref))
            if not inst.part.has_pin(pin):
                raise KeyError("net %s: %s (%s) has no pin %r"
                               % (net_name, ref, inst.part.key, pin))
            n.add(ref, inst.part.pin(pin).number)
        return n

    def add_rail(self, rail: Rail) -> Rail:
        self.rails[rail.name] = rail
        self.net(rail.name, is_power=True, voltage=rail.voltage,
                 net_class="power")
        return rail

    def add_load(self, rail: str, ref: str, current_ma: float,
                 description: str = "") -> None:
        self.loads.append(Load(rail, ref, current_ma, description))

    # -- queries ----------------------------------------------------------
    def nets_on(self, ref: str) -> dict:
        return {n.name: n for n in self.nets.values()
                if any(c.ref == ref for c in n.connections)}

    def net_of(self, ref: str, pin: str):
        target = Connection(ref, pin)
        for n in self.nets.values():
            if target in n.connections:
                return n
        return None

    def used_pins(self, ref: str) -> set:
        return {c.pin for n in self.nets.values() for c in n.connections
                if c.ref == ref}

    def accounted_pins(self, ref: str) -> set:
        """Pins on a net plus pins declared open (``Instance.no_connect``)."""
        return self.used_pins(ref) | set(self.instances[ref].no_connect)

    def unconnected_pins(self, ref: str) -> list:
        inst = self.instances[ref]
        done = self.accounted_pins(ref)
        return [p for p in inst.part.pins
                if p.number not in done and p.type is not PinType.NC]

    def instances_of(self, part_key: str) -> list:
        return [i for i in self.instances.values() if i.part.key == part_key]

    # -- serialisation ----------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "metadata": self.metadata,
            "stats": self.stats(),
            "instances": [
                {
                    "ref": i.ref,
                    "part": i.part.key,
                    "mpn": i.bom_mpn,
                    "mpn_source": i.bom_mpn_source,
                    "manufacturer": i.bom_manufacturer,
                    "value": i.display_value,
                    "footprint": i.footprint or i.part.footprint,
                    "bank_voltages": i.bank_voltages,
                    "dnp": i.dnp,
                    **({"no_connect": i.no_connect} if i.no_connect else {}),
                }
                for i in sorted(self.instances.values(),
                                key=lambda x: natural_key(x.ref))
            ],
            "rails": [asdict(r) for r in self.rails.values()],
            "nets": [
                {
                    "name": n.name,
                    "class": n.net_class,
                    "voltage": n.voltage,
                    "diff_pair": n.diff_pair or None,
                    "nodes": ["%s.%s" % (c.ref, c.pin) for c in n.connections],
                }
                for n in sorted(self.nets.values(), key=lambda x: x.name)
            ],
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    def stats(self) -> dict:
        return {
            "instances": len(self.instances),
            "unique_parts": len({i.part.key for i in self.instances.values()}),
            "nets": len(self.nets),
            "rails": len(self.rails),
            "nodes": sum(len(n.connections) for n in self.nets.values()),
        }


_NUM = re.compile(r"(\d+)")


def natural_key(s: str) -> tuple:
    return tuple((1, int(t)) if t.isdigit() else (0, t) for t in _NUM.split(s))


def group_diff_pairs(nets: Iterable) -> dict:
    """Return {pair_name: {"P": net, "N": net}} for nets tagged as pairs."""
    out = {}
    for n in nets:
        if n.diff_pair and n.polarity:
            out.setdefault(n.diff_pair, {})[n.polarity] = n
    return out


def design_fingerprint(design) -> str:
    """A short hash over everything a board file is built out of.

    This exists so an *artefact* can be checked against the design it claims to
    have come from.  DECISIONS D-035 found a 1.6 MB ``.kicad_pcb`` reporting 0
    DRC violations that contained no copper at all, and it had survived for days
    because nothing in the framework can compare a board file against a design:
    a file on disk carries a modification time and nothing else, and a
    modification time says when the *file* was written, not which design it was
    written from.  A design rebuilt from an edited source produces a different
    fingerprint; a stale artefact still carries the old one, and the two no
    longer match.  That is a fact, where "the .py is newer than the .kicad_pcb"
    is a guess -- an unrelated edit to the design module bumps the mtime without
    changing the board, and a file copied between machines loses its mtime
    entirely.

    What goes in is what the emitter reads: reference, part, footprint, value
    and DNP for every instance, then name, class and endpoints for every
    connected net.  A change to any of those changes the board that would be
    emitted, so it must change the fingerprint.  Deliberately *not* included:
    placement coordinates and routing.  Those are outputs of later stages run
    against the same design, and folding them in would mean a board could never
    match the design it was placed from.  Whether the board was placed and
    routed is recorded separately, in the emitted stamp's copper counts.

    Twelve hex digits, matching ``layout.calibration.weight_fingerprint``.  It
    guards against staleness, not tampering, so collision resistance beyond
    "two different designs will not collide by accident" buys nothing.
    """
    rows = ["design=" + design.name]
    for ref in sorted(design.instances, key=natural_key):
        inst = design.instances[ref]
        rows.append("inst\t%s\t%s\t%s\t%s\t%d" % (
            ref, inst.part.key, inst.footprint or inst.part.footprint,
            inst.display_value, int(inst.dnp)))
    for name in sorted(design.nets, key=natural_key):
        net = design.nets[name]
        if not net.connections:
            continue                  # unconnected nets never reach the board
        nodes = sorted("%s.%s" % (c.ref, c.pin) for c in net.connections)
        rows.append("net\t%s\t%s\t%s" % (name, net.net_class, " ".join(nodes)))
    blob = "\n".join(rows).encode("utf-8")
    return hashlib.sha1(blob).hexdigest()[:12]
