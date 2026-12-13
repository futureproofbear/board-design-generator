"""A bdgen Design as the drawing engine's records and groups.

The circuit stays in the unit's bdgen design: parts, nets, values, DNP. This module only turns it into what the
drawing engine draws: one record per placed unit (symbol, reference, value, footprint, pin nets) in groups of "one IC
and the two-pin parts that serve it". The drawing never makes a part or a net of its own, so the drawn netlist is the
design's netlist (bdgen.readable.run checks it pin by pin).

Symbols: KiCad library symbols where the bdgen part came from one (pin_source "kicad:<lib>/<symbol>"); the discretes
as Device:R / C / L / FerriteBead; every other part from its bdgen pin table (kisch.table_symbol). What a unit sets
(its plan module, see bdgen.readable.run):
  STYLED          part keys drawn from their pin table even when they come from the KiCad library, so that a style
                  (styles.STYLES or the plan's STYLES) arranges their pins as the data sheet does
  UNITS           {part key: [(unit title, pin-name regex)]}: the part drawn in units, a pin to the first unit that
                  matches; inputs and supplies on the left, the others on the right
  BANK_UNITS      {part key: dict(name=, descr=, supply=[(title, {pin names})], banks=[(title, {bank ids})])}: a large
                  programmable part drawn as one unit per supply-rail group and one per I/O bank group
  CONNECTOR_KEYS  part-key prefixes of connectors drawn from a pin table (reference prefix J, pins in order)
  DISCRETE        {part key: (KiCad library, symbol)}, added to the default two-pin parts below
"""
import re

from . import kisch as K

DISCRETE = {"R": ("Device", "R"), "C": ("Device", "C"), "L": ("Device", "L"), "FB": ("Device", "FerriteBead"),
            "r_dnp": ("Device", "R")}
ETYPE = {"input": "input", "output": "output", "bidirectional": "bidirectional", "bidir": "bidirectional",
         "tri_state": "tri_state", "tristate": "tri_state", "open_drain": "open_collector", "nc": "no_connect",
         "passive": "passive", "power_in": "power_in", "power_out": "power_out", "open_collector": "open_collector",
         "open_emitter": "open_emitter", "no_connect": "no_connect", "unspecified": "unspecified",
         "free": "free"}


class Options:
    """The unit's symbol settings (from its plan): see the module text."""

    def __init__(self, plan=None):
        self.styled = set(getattr(plan, "STYLED", ()))
        self.units = dict(getattr(plan, "UNITS", {}))
        self.bank_units = dict(getattr(plan, "BANK_UNITS", {}))
        self.connector_keys = tuple(getattr(plan, "CONNECTOR_KEYS", ()))
        self.discrete = dict(DISCRETE)
        self.discrete.update(getattr(plan, "DISCRETE", {}))


def _et(p):
    return ETYPE.get(getattr(p.type, "value", str(p.type)).lower(), "passive")


def bank_symbol(part, spec, pin_net):
    """A large part as units: one per supply rail group (pins on the left, one run per net) and one per I/O bank
    group (pins by net, unused balls last, split over both sides). Pins, numbers and types are the bdgen part's.
    spec: dict(name=, descr=, supply=[(title, {pin names})], banks=[(title, {bank ids})]); pin_net: {pin: net}."""
    units, used = [], set()
    for title, names in spec["supply"]:
        pins = sorted((p for p in part.pins if p.name in names), key=lambda p: (p.name, len(p.number), p.number))
        used |= {p.number for p in pins}
        rows = [(p.number, p.name, _et(p)) for p in pins]
        if title == "Ground" or len(rows) > 12:   # long supply lists on both sides: the unit fits an A3 page
            half = (len(rows) + 1) // 2
            units.append((title, rows[:half], rows[half:]))
        else:
            units.append((title, rows, []))
    for title, banks in spec["banks"]:
        pins = [p for p in part.pins if p.number not in used and str(p.bank or "") in banks]
        used |= {p.number for p in pins}
        pins.sort(key=lambda p: (pin_net.get(p.number) is None, pin_net.get(p.number) or "", p.name))
        rows = [(p.number, p.name, _et(p)) for p in pins]
        half = (len(rows) + 1) // 2
        units.append((title, rows[:half], rows[half:]))
    left = [p.number for p in part.pins if p.number not in used]
    if left:
        raise SystemExit("%s pins in no unit: %s" % (part.key, left[:20]))
    return K.make_symbol(spec.get("name") or part.mpn or part.key, units, "U", descr=spec.get("descr", ""))


def unit_symbol(part, spec):
    units, used = [], set()
    for title, rx in spec:
        pins = [p for p in part.pins if p.number not in used and re.match(rx, p.name)]
        used |= {p.number for p in pins}
        left = [(p.number, p.name, _et(p)) for p in pins if _et(p) in ("input", "power_in")]
        right = [(p.number, p.name, _et(p)) for p in pins if _et(p) not in ("input", "power_in")]
        while len(left) > len(right) + 4:
            right.append(left.pop())
        while len(right) > len(left) + 4:
            left.append(right.pop())
        units.append((title, left, right))
    return K.make_symbol(re.sub(r"[^A-Za-z0-9_.+-]", "_", part.mpn or part.key), units, "U",
                         descr="%s; units: %s" % (part.mpn, ", ".join(t for t, _ in spec)))


class Group:
    """(topic, title, recs): one IC with the parts that serve it, or a named set of parts."""

    def __init__(self, topic, title):
        self.topic, self.title, self.recs = topic, title, []

    def __repr__(self):
        return "Group(%s, %r, %d)" % (self.topic, self.title[:40], len(self.recs))


class Bridge:
    """Symbols and records of one design (symbols cached by part key)."""

    def __init__(self, opts=None):
        self.opts = opts or Options()
        self.syms = {}
        self.pin_net = {}           # part key -> {pin: net} for parts drawn by bank (set before their symbol is made)

    def symbol(self, part):
        """Drawing symbol of a bdgen Part."""
        if part.key in self.syms:
            return self.syms[part.key]
        o = self.opts
        src = str(part.attributes.get("pin_source", ""))
        if part.key in o.bank_units:
            sym = bank_symbol(part, o.bank_units[part.key], self.pin_net.get(part.key, {}))
        elif part.key in o.units:
            sym = unit_symbol(part, o.units[part.key])
        elif part.key in o.styled:          # drawn with the data-sheet pin arrangement of a style, not the KiCad layout
            pins = [(str(p.number), p.name, _et(p)) for p in part.pins]
            sym = K.table_symbol(part.mpn or part.key, {"pins": pins, "source": src})
        elif part.key in o.discrete:
            sym = K.lib_symbol(*o.discrete[part.key])
        elif src.startswith("kicad:"):
            lib, name = src[len("kicad:"):].split("/", 1)
            sym = K.lib_symbol(lib, name)
        else:
            pins = [(str(p.number), p.name, _et(p)) for p in part.pins]
            prefix = "J" if o.connector_keys and part.key.startswith(o.connector_keys) else "U"
            sym = K.table_symbol(part.mpn or part.key, {"pins": pins, "source": src}, ref_prefix=prefix)
        self.syms[part.key] = sym
        return sym

    def records(self, d):
        """{ref: [record per unit]} for every placed part of the design."""
        pin_net = {}
        for net in d.nets.values():
            for c in net.connections:
                pin_net[(c.ref, str(c.pin))] = net.name
        out = {}
        notes = d.metadata.get("notes") or {}
        for (ref, pin), n in pin_net.items():
            key = d.instances[ref].part.key
            if key in self.opts.bank_units:
                self.pin_net.setdefault(key, {})[pin] = n
        for ref, inst in d.instances.items():
            sym = self.symbol(inst.part)
            value = inst.value or inst.part.mpn or inst.part.key
            recs = []
            for unit in sym.units:
                nets = {num: pin_net.get((ref, num)) for num in sym.unit_pins(unit)}     # None: not connected
                recs.append(dict(sym=sym, ref=ref, key=inst.part.key, value=value, footprint=inst.part.footprint or "",
                                 nets=nets, unit=unit, pn=inst.part.mpn or "", mfr=inst.part.manufacturer or "",
                                 note=notes.get(ref, ""), dnp=bool(getattr(inst, "dnp", False))))
            out[ref] = recs
        return out


def groups(d, blocks, split=None, home_override=None, unit_split=(), opts=None):
    """Groups per schematic block: each IC (part with more than two pins) of the block with the two-pin parts that
    serve it, titled "<ref> <value>". A two-pin part goes to the IC it shares a signal net with (a net that is not a
    supply), preferring the IC it decouples; otherwise to the IC it decouples; otherwise to the IC of a two-pin part
    it shares a signal net with; parts still left go to a group "<block> parts" of the block of their owner, or to
    "misc parts". blocks: {block name: [refs]} (d.metadata["schematic_blocks"]); every placed part lands in exactly
    one group. split, home_override, unit_split: the plan's SPLIT, HOME and UNIT_SPLIT; opts: Options."""
    recs = Bridge(opts).records(d)
    K.POWER_NETS.update(r for r in d.rails if not K.is_rail(r))
    topic_of = {}
    for topic, refs in blocks.items():
        for r in refs:
            topic_of.setdefault(r, topic)
    multi = [r for r in recs if len(recs[r][0]["sym"].pins) > 2]
    two = [r for r in recs if r not in multi]
    nets_of = {r: {n for rec in recs[r] for n in rec["nets"].values() if n} for r in recs}
    sig_ics = {}
    for ic in multi:
        for n in nets_of[ic]:
            if not K.is_power(n):
                sig_ics.setdefault(n, []).append(ic)
    home = {ic: ic for ic in multi}
    supply_only = [r for r in two if not any(not K.is_power(n) for n in nets_of[r])]
    pending = [r for r in two if r not in supply_only]
    for _ in range(4):                  # chains of two-pin parts (divider, filter) reach their IC in a few steps
        left = []
        for r in pending:
            own = d.instances[r].attributes.get("decouples")
            # the IC on the part's least shared signal net first (a sync resistor belongs to the part it feeds,
            # not to the source that also drives other parts)
            sig = sorted((n for n in nets_of[r] if not K.is_power(n) and sig_ics.get(n)),
                         key=lambda n: (len(set(sig_ics[n])), min(len(recs[i][0]["sym"].pins) for i in sig_ics[n]), n))
            cands = [ic for n in sig for ic in sorted(set(sig_ics[n]), key=lambda i: len(recs[i][0]["sym"].pins))]
            if not cands:
                left.append(r)
                continue
            home[r] = home[own] if own in cands else cands[0]
            for n in nets_of[r]:
                if not K.is_power(n):
                    sig_ics.setdefault(n, []).append(home[r])
        pending = left
    supply_only += pending
    # supply-only parts (decoupling, rail links, ferrites, output capacitors): the IC they decouple when that IC's
    # circuit (the IC or a part already with it) is on one of their supply nets; else the IC on their least shared
    # supply net (a rail link belongs to the part it feeds); else a part already placed on that net
    on_circuit = {}
    for r, h in home.items():
        for n in nets_of[r]:
            on_circuit.setdefault(h, set()).add(n)
    for r in supply_only:
        own = d.instances[r].attributes.get("decouples")
        rails = [n for n in nets_of[r] if n != "GND"]
        if own in home and set(rails) & on_circuit.get(home[own], set()):
            home[r] = home[own]
            continue
        on = {n: [ic for ic in multi if n in nets_of[ic]] for n in rails}
        best = sorted((len(v), n) for n, v in on.items() if v)
        if best:
            home[r] = on[best[0][1]][0]
            continue
        via = [h for h in two if h != r and h in home and nets_of[h] & set(rails)]
        if via:
            home[r] = home[via[0]]
    for r in two:
        home.setdefault(r, None)
    for r, ic in (home_override or {}).items():       # plan HOME: a person's placement wins
        home[r] = ic
    out, by_title = [], {}
    order = [ic for t in blocks for ic in blocks[t] if ic in home and home.get(ic) == ic] + \
            [ic for ic in multi if ic not in topic_of]
    for ic in dict.fromkeys(order):
        g = Group(topic_of.get(ic, "misc"), "%s %s" % (ic, recs[ic][0]["value"]))
        by_title[ic] = g
        out.append(g)
    for r in recs:
        h = home.get(r)
        if h in by_title:
            by_title[h].recs += recs[r]
        else:
            own = d.instances[r].attributes.get("decouples")
            topic = topic_of.get(own) or topic_of.get(r) or "misc"
            key = "%s parts" % topic
            if key not in by_title:
                by_title[key] = Group(topic, key)
                out.append(by_title[key])
            by_title[key].recs += recs[r]
    # unit_split: an IC drawn unit by unit (a large processor): one group per unit, titled "<ref> unit <n>:"; the
    # IC's parts go to the unit that carries one of their nets (a supply part to its rail's unit)
    for ref in unit_split:
        g0 = next((g for g in out if g.title.startswith(ref + " ")), None)
        if g0 is None:
            continue
        idx = out.index(g0)
        mine = [r for r in g0.recs if r["ref"] == ref]
        ugroups = {}
        for rec in mine:
            g = Group(g0.topic, "%s unit %d:" % (ref, rec["unit"]))
            g.recs.append(rec)
            ugroups[rec["unit"]] = g
        unit_nets = {rec["unit"]: {n for n in rec["nets"].values() if n} for rec in mine}
        for rec in g0.recs:
            if rec["ref"] == ref:
                continue
            nets = [n for n in rec["nets"].values() if n and n != "GND"]
            hit = [u for u in sorted(unit_nets) if set(nets) & unit_nets[u]]
            if not hit and "GND" in rec["nets"].values():
                hit = [u for u in sorted(unit_nets) if "GND" in unit_nets[u]]
            ugroups[(hit or sorted(unit_nets))[0]].recs.append(rec)
        out[idx:idx + 1] = [ugroups[u] for u in sorted(ugroups)]
    # split: {block: {title: [refs]}} takes named parts out of their groups into a group of their own
    for topic, named in (split or {}).items():
        for title, refs in named.items():
            g = Group(topic, title)
            for grp in out:
                take = [r for r in grp.recs if r["ref"] in refs]
                if take:
                    grp.recs = [r for r in grp.recs if r["ref"] not in refs]
                    g.recs += take
            missing = set(refs) - {r["ref"] for r in g.recs}
            if missing:
                raise SystemExit("plan SPLIT %s/%s: no such parts %s" % (topic, title, sorted(missing)))
            out.append(g)
    return out


def flag_sources(pages_recs):
    """PWR_FLAG positions for the drawn pages: every supply net drawn whose pins on the drawn pages include no
    power output gets one flag, at the pin where it is sourced: a series part's pin (inductor, ferrite, diode, FET,
    resistor between two supplies), else a connector pin, else the first pin. pages_recs: {page: [records]}.
    Returns [(page, net, ref, pin)]."""
    out, seen = [], set()
    pins = {}
    for page, recs in pages_recs.items():
        for r in recs:
            for num, n in r["nets"].items():
                if n:
                    pins.setdefault(n, []).append((page, r, num))
    for n, lst in pins.items():
        if not K.is_power(n) or n in seen:
            continue
        if any(r["sym"].pins[num][1] == "power_out" for _, r, num in lst):
            continue

        def rank(t):
            page, r, num = t
            lid = r["sym"].lib_id
            if re.match(r"Device:(L|FerriteBead|D|D_Schottky|Q_)", lid):
                return 0
            nets = [v for v in r["nets"].values() if v]
            if re.match(r"Device:R", lid) and len(nets) == 2 and all(K.is_power(v) and v != "GND" for v in nets):
                return 1
            if r["ref"].startswith(("J", "P")):
                return 2
            return 3
        page, r, num = sorted(lst, key=lambda t: (rank(t), t[1]["ref"]))[0]
        out.append((page, n, r["ref"], num))
        seen.add(n)
    return out
