"""A small builder DSL over the data model.

Keeps design files readable: reference designators are auto-allocated, buses and
differential pairs expand in one call, and decoupling is declared next to the
part it belongs to.
"""
from __future__ import annotations

import re

from bdgen.library import passives
from bdgen.model import (Design, Instance, IOStandard, Rail, natural_key)


class BoardBuilder:
    def __init__(self, name: str, library, description: str = ""):
        self.design = Design(name=name, description=description)
        self.lib = library
        self._counters: dict = {}
        self._owner = ""

    # -- placement --------------------------------------------------------
    #: reference-designator prefix by library key or part class
    REF_PREFIX = {
        "R": "R", "C": "C", "L": "L", "FB": "FB", "XTAL": "Y",
    }

    def prefix_for(self, part) -> str:
        if part.key in self.REF_PREFIX:
            return self.REF_PREFIX[part.key]
        if part.key.startswith("conn_"):
            return "J"
        return "U"

    def place(self, part_key: str, ref: str = "", value: str = "",
              prefix: str = "", **attrs) -> Instance:
        part = self.lib.get(part_key)
        prefix = attrs.pop("refdes_prefix", prefix) or self.prefix_for(part)
        ref = ref or self._next_ref(prefix)
        inst = Instance(ref=ref, part=part, value=value,
                        footprint=attrs.pop("footprint", part.footprint),
                        attributes=attrs)
        self._resolve_ordering(inst)
        return self.design.add_instance(inst)

    def _resolve_ordering(self, inst: Instance) -> None:
        """Give a generic passive its own ordering code, or its own gap.

        Hooked here rather than in ``resistor()``/``capacitor()`` so that it
        also covers a design that reaches for ``place("R", ...)`` directly --
        the ordering code depends on the value and the footprint, and this is
        the one point both are settled.  Capacitors are revisited in
        ``capacitor()``, which is the only caller that knows what the part
        stands off.
        """
        cls = inst.part.attributes.get("passive_class")
        if not cls:
            return
        passives.apply_to(inst, passives.select(
            cls, inst.value, inst.footprint or inst.part.footprint))

    def _next_ref(self, prefix: str) -> str:
        n = self._counters.get(prefix, 0) + 1
        self._counters[prefix] = n
        while "%s%d" % (prefix, n) in self.design.instances:
            n += 1
            self._counters[prefix] = n
        return "%s%d" % (prefix, n)

    def resistor(self, value: str, net_a: str, net_b: str,
                 ref: str = "") -> Instance:
        """A two-terminal resistor between two nets."""
        r = self.place("R", ref=ref, value=value)
        self.design.connect(net_a, (r.ref, "1"))
        self.design.connect(net_b, (r.ref, "2"))
        return r

    def inductor(self, value: str, net_a: str, net_b: str,
                 ref: str = "") -> Instance:
        l = self.place("L", ref=ref, value=value)
        self.design.connect(net_a, (l.ref, "1"))
        self.design.connect(net_b, (l.ref, "2"))
        return l

    def ferrite(self, net_a: str, net_b: str, value: str = "600R@100MHz",
                ref: str = "") -> Instance:
        f = self.place("FB", ref=ref, value=value)
        self.design.connect(net_a, (f.ref, "1"))
        self.design.connect(net_b, (f.ref, "2"))
        return f

    #: smallest sane chip package for a given capacitance, in farads
    CAP_PACKAGES = (
        (1e-6,  "Capacitor_SMD:C_0402_1005Metric"),
        (10e-6, "Capacitor_SMD:C_0603_1608Metric"),
        (33e-6, "Capacitor_SMD:C_0805_2012Metric"),
        (1.0,   "Capacitor_SMD:C_1210_3225Metric"),
    )

    @staticmethod
    def parse_value(value: str) -> float:
        """"4.7uF" -> 4.7e-6.  Returns 0 for anything unparseable."""
        m = re.match(r"\s*([0-9.]+)\s*([munpk]?)", value.lower())
        if not m:
            return 0.0
        try:
            v = float(m.group(1))
        except ValueError:
            return 0.0
        return v * {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3,
                    "k": 1e3, "": 1.0}[m.group(2)]

    def owned_by(self, ref: str):
        """Scope in which new capacitors belong to a given part.

        ``with b.owned_by("U4"): b.decouple(...)`` records that those caps
        decouple U4.  The association is known at the moment the cap is
        created, so recording it beats reconstructing it from topology later --
        a decap's only nets are a rail and a ground plane, which carry no
        placement signal at all.
        """
        builder = self

        class _Scope:
            def __enter__(self):
                self._prev = builder._owner
                builder._owner = ref
                return builder

            def __exit__(self, *exc):
                builder._owner = self._prev
                return False

        return _Scope()

    def _owner_for(self, net_a: str, owner: str) -> str:
        """Explicit owner, else the regulator that sources the rail."""
        if owner:
            return owner
        if self._owner:
            return self._owner
        rail = self.design.rails.get(net_a)
        # Bulk on a rail belongs at that rail's source, not at a logic pin.
        return rail.source_ref if rail else ""

    def capacitor(self, value: str, net_a: str, net_b: str = "GND",
                  ref: str = "", owner: str = "",
                  working_v: float = None,
                  footprint: str = "") -> Instance:
        # A 47 uF part does not exist in 0402; picking the package from the
        # value keeps the BOM buildable. An explicit `footprint` wins, because
        # a datasheet sometimes specifies the case size and the reason is
        # electrical rather than mechanical: the LTC2387-18 asks for "10uF
        # (X7R, 0805 size)" on REFBUF, and MLCC capacitance falls with DC bias
        # and falls further in a smaller case, so the 0603 this table would
        # pick may not deliver the charge the ADC's reference needs between
        # conversions.
        if not footprint:
            farads = self.parse_value(value)
            footprint = self.CAP_PACKAGES[-1][1]
            for limit, fp in self.CAP_PACKAGES:
                if farads <= limit:
                    footprint = fp
                    break
        c = self.place("C", ref=ref, value=value, footprint=footprint)
        who = self._owner_for(net_a, owner)
        if who:
            c.attributes["decouples"] = who
        c.attributes["decouples_net"] = net_a
        self.design.connect(net_a, (c.ref, "1"))
        self.design.connect(net_b, (c.ref, "2"))
        passives.apply_to(c, passives.select(
            "capacitor", value, c.footprint,
            working_v=(working_v if working_v is not None
                       else self._working_voltage(net_a, net_b))))
        if working_v is not None:
            c.attributes["working_v_source"] = "stated by the design"
        if footprint:
            c.attributes["footprint_source"] = "stated by the design"
        return c

    def _working_voltage(self, net_a: str, net_b: str):
        """Volts across a two-terminal part, or None where it is not known.

        Overridden by ``capacitor(..., working_v=)`` where the design knows a
        voltage this cannot derive. That parameter exists because refusing to
        guess is right and leaving no way to *state* the answer is not: 60
        capacitors sit on signal nets -- SGMII AC coupling, crystal load, PLL
        loop filter, a buck's bootstrap -- where a real working voltage exists
        and no rail declares it, and they held the whole 178-placement 100nF
        BOM line at `underspecified` because a line takes its worst member.

        Only declared rails carry a voltage, so this answers for decoupling
        and bulk -- the great majority -- and returns None for a capacitor
        sitting in a signal path.  None is deliberately not 0: a coupling cap
        on a +-4 V front-end node has a working voltage, the model simply does
        not know it, and a voltage rating chosen from a guess is the failure
        this whole module exists to avoid.
        """
        a = self.design.rails.get(net_a)
        b = self.design.rails.get(net_b)
        if a is None and b is None:
            return None
        # Ground is not a declared rail on this board, so a missing side is
        # 0 V as long as the other side is a real rail.
        return abs((a.voltage if a else 0.0) - (b.voltage if b else 0.0))

    def decouple(self, net: str, values, ground: str = "GND",
                 owner: str = "") -> list:
        """decouple("VDD_1V05", ["22uF", "100nF", "100nF"], owner="U1")"""
        return [self.capacitor(v, net, ground, owner=owner) for v in values]

    # -- power ------------------------------------------------------------
    def rail(self, name: str, voltage: float, source_ref: str = "",
             parent: str = "", budget_ma: float = 0.0, kind: str = "dcdc",
             sequence_group: int = 0, notes: str = "") -> Rail:
        return self.design.add_rail(Rail(
            name=name, voltage=voltage, source_ref=source_ref, parent=parent,
            budget_ma=budget_ma, kind=kind, sequence_group=sequence_group,
            notes=notes))

    def load(self, rail: str, ref: str, current_ma: float,
             description: str = "") -> None:
        self.design.add_load(rail, ref, current_ma, description)

    def supply(self, ref: str, supply_name: str, net: str) -> int:
        """Tie every pin of a named supply group on a part to a net."""
        inst = self.design.instances[ref]
        pins = inst.part.power_pins(supply_name)
        for p in pins:
            self.design.connect(net, (ref, p.number))
        return len(pins)

    def no_connect(self, ref: str, *pins: str, reason: str) -> int:
        """Declare pins of a placement deliberately open, by number or name
        (every pin with that name).  Returns the number of pins declared."""
        if not reason.strip():
            raise ValueError("%s: a no-connect needs a reason" % ref)
        inst = self.design.instances[ref]
        n = 0
        for p in pins:
            hits = inst.part.pins_named(p)
            if not hits:
                raise KeyError("%s (%s) has no pin %r" % (ref, inst.part.key, p))
            for pin in hits:
                inst.no_connect[pin.number] = reason
                n += 1
        return n

    # -- connectivity -----------------------------------------------------
    def wire(self, net: str, *endpoints, **kw):
        """wire("SPI_SCK", ("U1","A4"), ("U7","3"))"""
        return self.design.connect(net, *endpoints, **kw)

    def pair(self, base_net: str, p_end: tuple, n_end: tuple,
             net_class: str = "lvds", pair_name: str = "", **kw):
        """Create a P/N net pair and connect both halves."""
        pair_name = pair_name or base_net
        np_ = self.design.connect(base_net + "_P", p_end,
                                  net_class=net_class, diff_pair=pair_name,
                                  polarity="P", **kw)
        nn = self.design.connect(base_net + "_N", n_end,
                                 net_class=net_class, diff_pair=pair_name,
                                 polarity="N", **kw)
        return np_, nn

    def bus(self, pattern: str, width: int, endpoints_fn,
            net_class: str = "default", group: str = "") -> list:
        """Expand a numbered bus.

        ``endpoints_fn(i)`` returns the list of (ref, pin) tuples for bit i.
        """
        nets = []
        for i in range(width):
            name = pattern % i
            n = self.design.connect(name, *endpoints_fn(i),
                                    net_class=net_class)
            if group:
                n.notes = "group:" + group
            nets.append(n)
        return nets

    # -- FPGA helpers -----------------------------------------------------
    def set_bank(self, ref: str, bank_id: str, voltage: float) -> None:
        self.design.instances[ref].bank_voltages[bank_id] = voltage

    def assign(self, ref: str, pin_name: str, net: str,
               io_standard: IOStandard = None, **kw):
        """Connect an FPGA pin by functional name and record its I/O standard."""
        inst = self.design.instances[ref]
        pin = inst.part.pin(pin_name)
        self.design.connect(net, (ref, pin.number), **kw)
        if io_standard is not None:
            inst.io_standards[pin.number] = io_standard
        return pin

    def assign_pair(self, ref: str, pair_pin_base: str, base_net: str,
                    io_standard: IOStandard = IOStandard.LVDS,
                    net_class: str = "lvds", far_p: tuple = None,
                    far_n: tuple = None):
        """Assign a differential net pair onto a named FPGA pin pair."""
        inst = self.design.instances[ref]
        pp = inst.part.pin(pair_pin_base + "P")
        pn = inst.part.pin(pair_pin_base + "N")
        ends_p = [(ref, pp.number)] + ([far_p] if far_p else [])
        ends_n = [(ref, pn.number)] + ([far_n] if far_n else [])
        np_ = self.design.connect(base_net + "_P", *ends_p,
                                  net_class=net_class, diff_pair=base_net,
                                  polarity="P")
        nn = self.design.connect(base_net + "_N", *ends_n,
                                 net_class=net_class, diff_pair=base_net,
                                 polarity="N")
        inst.io_standards[pp.number] = io_standard
        inst.io_standards[pn.number] = io_standard
        return np_, nn

    def banks_pooled_with(self, ref: str, bank_id: str) -> list:
        """``bank_id`` plus any bank whose supply is tied to it."""
        part = self.design.instances[ref].part
        out = [bank_id]
        for bid, bank in part.banks.items():
            if bid != bank_id and bank.ties_to == bank_id:
                out.append(bid)
        return out

    def allocate(self, ref: str, bank_id: str, count: int = 1,
                 differential: bool = False) -> list:
        """Grab the next free I/O pins in a bank.

        Banks whose supply is physically tied to this one are drawn from too:
        the twelve bank-9 I/O on MPFS095T-FCVG484 sit on bank-1 power, so a
        group assigned to bank 1 may legitimately land on them.
        """
        inst = self.design.instances[ref]
        used = self.design.used_pins(ref)
        free = []
        for bid in self.banks_pooled_with(ref, bank_id):
            free.extend(inst.part.free_io_pins(bid, used))
        if differential:
            pairs: dict = {}
            for p in free:
                if p.pair:
                    pairs.setdefault(p.pair, {})[p.polarity] = p
            whole = [v for v in pairs.values() if set(v) == {"P", "N"}]
            if len(whole) < count:
                raise RuntimeError(
                    "%s bank %s: need %d free pairs, have %d"
                    % (ref, bank_id, count, len(whole)))
            return whole[:count]
        if len(free) < count:
            raise RuntimeError("%s bank %s: need %d free pins, have %d"
                               % (ref, bank_id, count, len(free)))
        return free[:count]

    def enable_mss(self, ref: str, *peripherals: str) -> None:
        inst = self.design.instances[ref]
        cur = set(inst.attributes.get("mss_peripherals", ()))
        cur.update(peripherals)
        inst.attributes["mss_peripherals"] = sorted(cur)

    # -- output -----------------------------------------------------------
    def build(self) -> Design:
        return self.design


#: Reference-designator prefixes for two-terminal support parts.  These carry
#: no placement signal of their own -- they must sit beside whatever they
#: serve, which is why ownership has to be recorded rather than derived from
#: the netlist.
SUPPORT_PREFIXES = ("C", "R", "L", "FB", "D", "TP")


def _prefix(ref: str) -> str:
    return re.match(r"[A-Za-z]+", ref).group(0) if ref else ""


#: A net touching more than this many parts is a plane or a bus -- it says
#: nothing about where anything belongs.  Matches ``layout.PLANE_NET_NODES``.
PLANE_NET_NODES = 12


def resolve_ownership(design: Design, plane_nodes: int = PLANE_NET_NODES) -> dict:
    """Fill in the owner of every support part that does not have one.

    Explicit ``owned_by``/``owner=`` always wins.  Where nothing was recorded,
    a support part whose local nets touch exactly one active part belongs to
    that part -- a soft-start cap on an LDO's SS pin, a set-point divider on a
    feedback pin, an AC-coupling cap in one device's output path.

    A *local* net is one that is neither a declared rail nor a plane.  Ground
    is not flagged ``is_power`` in the model, so it has to be excluded by
    fan-out rather than by kind; missing that is what made an earlier version
    of this resolve nothing at all.

    Returns ``{ref: owner}`` for the ones this call resolved, so a caller can
    tell an inferred association from a stated one.
    """
    local = []
    for net in design.nets.values():
        if net.is_power or len(net.connections) > plane_nodes:
            continue
        local.append(net)

    touching = {}
    for net in local:
        for conn in net.connections:
            touching.setdefault(conn.ref, []).append(net)

    inferred = {}
    for inst in design.instances.values():
        if _prefix(inst.ref) not in SUPPORT_PREFIXES:
            continue
        if inst.attributes.get("decouples"):
            continue
        active = {c.ref
                  for net in touching.get(inst.ref, ())
                  for c in net.connections
                  if _prefix(c.ref) not in SUPPORT_PREFIXES}
        if len(active) == 1:
            owner = active.pop()
            inst.attributes["decouples"] = owner
            inst.attributes["owner_source"] = "inferred"
            inferred[inst.ref] = owner
            continue

        # Exactly two candidates, one of them a connector: the connector wins.
        #
        # A support part between a connector and a device is genuinely ambiguous
        # by connectivity, and the first version of this left it unowned for that
        # reason. But the two candidates are not symmetric in the way that
        # matters for placement. A connector's position is a product requirement
        # -- it is set by the enclosure and locked before the optimiser runs --
        # so it is the one that cannot move to meet the support part. The device
        # can be placed to suit.
        #
        # Twenty passives on this board were unowned for this reason, and the
        # aux-to-parent term therefore ignored all of them. The ones that matter:
        # R14 (249k 1%) and C137 (20pF) are the first tap of the 1 Mohm input
        # attenuator, sitting on the RF_ADC0_IN node at the SMA. Unowned, nothing
        # pulled them to the connector; a 249k resistor and a 20 pF compensation
        # cap 40 mm from the input turn a high-impedance node into an antenna and
        # leave the 20 pF trimming trace capacitance instead of the divider. Also
        # the USB D+/D- pulldowns, the JTAG pull-ups and the microSD card-detect
        # pull-up -- every one a part whose whole purpose is to sit at a
        # connector.
        if len(active) == 2:
            conns = [r for r in active if _is_connector_ref(design, r)]
            if len(conns) == 1:
                owner = conns[0]
                inst.attributes["decouples"] = owner
                inst.attributes["owner_source"] = "inferred: connector wins"
                inferred[inst.ref] = owner
    return inferred


def _is_connector_ref(design, ref: str) -> bool:
    """Whether ``ref`` is a connector, by designator and by footprint.

    Both, because neither alone is reliable: a reference designator convention
    is a convention, and a footprint library name is a library name. Requiring
    only one of them to agree is the right threshold for a tie-break that has no
    consequence when it is wrong -- the part gets pulled to a device instead of a
    connector, which is where it sat anyway.
    """
    if _prefix(ref).upper() == "J":
        return True
    inst = design.instances.get(ref)
    if inst is None:
        return False
    fp = (inst.footprint or inst.part.footprint or "").lower()
    return fp.startswith("connector") or ":conn" in fp
