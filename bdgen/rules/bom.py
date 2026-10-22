"""Can the board actually be bought?

Every other rule in this engine asks whether the design is *right*.  This one
asks whether it is *purchasable*, which is a separate question with a separate
failure mode -- and one that stayed invisible through a full end-to-end run
because nothing was looking.  `bdgen references` reported "39 verified, 0
inferred, 0 placeholder" and was telling the truth: it audits **pin data**.
Meanwhile 366 of 431 placements carried `CAP`, `RES` or `IND` in the MPN field
and 98 of 108 BOM lines had no manufacturer (DECISIONS D-035, finding 4).  Two
provenance questions, one of them unasked.

The rule groups placements the same way `kicad-cli sch export bom` does --
by value, footprint and MPN -- so what it reports is one row of the CSV a fab
house will actually receive, not an abstraction of one.

Severity is WARNING throughout, deliberately.  An unorderable BOM does not
stop a *bare board* -- the monolithic design's own verdict is that the Gerbers
are fine and only assembly is blocked -- and promoting it to ERROR would mark
a design unfit for the gate it actually passes.  The report says which gate is
blocked instead.

What counts as orderable
------------------------

Having a non-empty MPN string is not the test, because that is exactly the
test the old placeholders passed.  The test is **recorded provenance**: an
instance or its library part must carry an ``mpn_source`` saying where the
ordering code came from.  That makes "RJ45" and "TMP116xxDRV" -- stock KiCad
symbol names that read like part numbers, the second still carrying a masked
grade field -- fail, which is correct: neither is stocked by anybody.

The four tiers the rule distinguishes are four different jobs, and each lands
on a different desk -- which is the whole reason for separating them.  A single
count of "lines with no MPN" tells nobody what to do next:

*   **not stocked** -- the specification is complete and names a part nobody
    manufactures: a 50k resistor (E24 has 47k and 51k), a 0.1% E192 value, a
    10 mohm sense element ordered from a general-purpose thick-film series.
    The *designer* has to move the value.  This is the worst of the four
    precisely because it looks entirely ordinary on a schematic.
*   **placeholder** -- neither a code nor a specification.  Somebody has to
    select a part.
*   **underspecified** -- the design does not say enough to choose a part at
    all.  No catalogue lookup fixes this; the *designer* has to state the
    missing parameter.  The buck inductors and the ferrite beads are here,
    missing saturation and rated current.
*   **sourcing** -- the design pins down every electrical parameter and only
    the ordering code is missing.  *Purchasing* can buy this from the line
    item.  Every MLCC on the board is here, because the CL/GRM thickness field
    is not derivable (see ``bdgen.library.passives``).
"""
from __future__ import annotations

from bdgen.library import passives
from bdgen.model import Severity, natural_key
from bdgen.rules import Rule


#: What the buyer, or the designer, has to do next.  Mirrors the constants in
#: ``bdgen.library.passives``, with "placeholder" for everything no resolver
#: has looked at -- a part somebody still has to choose.
PLACEHOLDER = "placeholder"

#: Ordered worst-first, with the sentence the report leads on.  A line that is
#: not stocked comes first because it is the one that looks fine on a
#: schematic and only fails at the distributor.
TIERS = (
    (passives.NOT_STOCKED,
     "the value is not manufactured -- the design must move to a stocked one"),
    (PLACEHOLDER,
     "no ordering code and no specification -- a part has to be selected"),
    (passives.UNDERSPECIFIED,
     "specification incomplete -- the design does not state enough to choose "
     "a part"),
    (passives.SOURCING,
     "specified but not sourced -- buyable to specification, not by "
     "ordering code"),
)

#: Worst first, so ``min`` over a line's members picks the tier that decides
#: what happens to the line as a whole.
_RANK = {tier: i for i, (tier, _) in enumerate(TIERS)}
_RANK[passives.ORDERABLE] = len(TIERS)


def _tier_of(inst) -> str:
    """The tier of a single placement, before any grouping.

    A code *and* a citation for it is the only route to ``ORDERABLE``.  A
    resolver's own claim is not taken as proof of that, deliberately: this
    rule is the guard against an ordering code nobody can trace, so a
    resolver asserting "orderable" while leaving the MPN blank has to fail
    here rather than be believed.
    """
    if inst.bom_mpn and inst.bom_mpn_source:
        return passives.ORDERABLE
    # A resolver that looked at this placement said which of the four it is;
    # anything no resolver has looked at is a part nobody has chosen yet.
    tier = inst.attributes.get("order_tier")
    return tier if tier and tier != passives.ORDERABLE else PLACEHOLDER


def bom_lines(design) -> list:
    """Group placements into BOM rows exactly as ``kicad-cli`` groups them.

    The grouping key is ``Value, Footprint, MPN``, matching the ``--group-by``
    passed in ``bdgen.backends.kicad.export_bom``.  Reproducing the key rather
    than approximating it is the point: a count that disagrees with the CSV
    would be a third number to reconcile, and this rule exists because two
    numbers already disagreed.

    A group is *not* guaranteed to be one part, which is the uncomfortable
    thing this function surfaces.  Every placement's own tier and specification
    are kept, and the line reports the **worst** tier its members have rather
    than whichever member happened to sort first -- a "100nF 0402" row holding
    149 sourceable placements and 26 with no known working voltage is not a
    sourceable row.  ``bom.line_split`` reports the split itself.
    """
    groups: dict = {}
    for inst in design.instances.values():
        # Bare copper the fabricator draws -- fiducials, test pads, the card
        # edge -- is not a purchase.  Same flag the schematic writer uses to
        # keep them out of the exported CSV, so the two agree by construction.
        if inst.part.attributes.get("no_bom"):
            continue
        key = (inst.display_value, inst.footprint or inst.part.footprint,
               inst.bom_mpn)
        groups.setdefault(key, []).append(inst)

    lines = []
    for (value, footprint, mpn), insts in groups.items():
        insts.sort(key=lambda i: natural_key(i.ref))
        tiers = [_tier_of(i) for i in insts]
        worst = min(tiers, key=lambda t: _RANK.get(t, 0))
        # Report the gap and specification belonging to the tier that decides
        # the line, not to an arbitrary member of it.
        lead = insts[tiers.index(worst)]
        specs = sorted({i.attributes.get("order_spec", "") for i in insts}
                       - {""})
        lines.append({
            "value": value, "footprint": footprint, "mpn": mpn,
            "manufacturer": insts[0].bom_manufacturer,
            "source": lead.bom_mpn_source,
            "spec": lead.attributes.get("order_spec", ""),
            "gap": lead.attributes.get("order_gap", ""),
            "tier": worst,
            "specs": specs,
            "refs": [i.ref for i in insts],
            "quantity": len(insts),
        })
    lines.sort(key=lambda r: natural_key(r["refs"][0]))
    return lines


def classify(line: dict) -> str:
    """One of ``TIERS`` or ``ORDERABLE``, worst-case across the line.

    Having a non-empty MPN is not the test -- that is the test "CAP" passed.
    The test is a recorded ``mpn_source``, so a stock KiCad symbol name that
    reads like a part number ("RJ45", "TMP116xxDRV") fails it, correctly.
    """
    return line["tier"]


class OrderableMPN(Rule):
    id = "bom.orderable"
    description = "Every BOM line must name a part somebody can order"
    severity = Severity.WARNING

    def check(self, design, ctx):
        lines = bom_lines(design)
        tiers: dict = {}
        for line in lines:
            tiers.setdefault(classify(line), []).append(line)

        placements = sum(l["quantity"] for l in lines)
        ok = tiers.get(passives.ORDERABLE, [])
        ok_placements = sum(l["quantity"] for l in ok)

        for tier, headline in TIERS:
            for line in tiers.get(tier, ()):
                yield self.warn(
                    "%s: %s x%d -- %s"
                    % (tier, line["value"] or "?", line["quantity"],
                       line["gap"] or line["source"] or headline),
                    refs=tuple(line["refs"][:8]),
                    fix={"action": "assign_mpn",
                         "value": line["value"],
                         "footprint": line["footprint"],
                         "specification": line["spec"]},
                    data={"tier": tier, "quantity": line["quantity"],
                          "specification": line["spec"],
                          "footprint": line["footprint"],
                          "gap": line["gap"], "mpn_source": line["source"]})

        # The summary is an INFO so that a clean BOM still says so out loud.
        # A rule that goes silent on success is indistinguishable from a rule
        # that was skipped, and this project has already shipped one board
        # whose "0 violations" meant "nothing ran".
        yield self.info(
            "%d of %d BOM lines orderable (%d of %d placements); %s"
            % (len(ok), len(lines), ok_placements, placements,
               ", ".join("%d %s" % (len(tiers.get(t, ())), t)
                         for t, _ in TIERS)),
            data={"lines": len(lines), "orderable_lines": len(ok),
                  "placements": placements,
                  "orderable_placements": ok_placements,
                  "by_tier": {k: len(v) for k, v in sorted(tiers.items())},
                  "assembly_ready": len(ok) == len(lines)})


class ManufacturerNamed(Rule):
    """An ordering code without a manufacturer is ambiguous, not merely terse.

    Part numbers collide across manufacturers and second sources are routine;
    "24LC64" alone names a Microchip EEPROM and, near enough, several other
    people's.  A purchasing system keyed on MPN with no manufacturer resolves
    that collision by picking one.
    """
    id = "bom.manufacturer"
    description = "An orderable BOM line must name its manufacturer"
    severity = Severity.WARNING

    def check(self, design, ctx):
        missing = [l for l in bom_lines(design)
                   if classify(l) == passives.ORDERABLE
                   and not l["manufacturer"]]
        for line in missing:
            yield self.warn(
                "%s (%s x%d) has an ordering code but no manufacturer"
                % (line["mpn"], line["value"] or "?", line["quantity"]),
                refs=tuple(line["refs"][:8]),
                fix={"action": "set_manufacturer", "mpn": line["mpn"]},
                data={"mpn": line["mpn"], "quantity": line["quantity"]})


class BOMLineIsOnePart(Rule):
    """One BOM row has to be one thing you can put one order on.

    The grouping key a BOM export uses -- value, footprint, part number --
    is not sufficient for a capacitor, and this is not a reporting nicety.
    The 175 100 nF 0402 placements on this board sit on rails from 0.9 V to
    12 V, so they need five different voltage ratings; they arrive as *one*
    CSV row reading "100nF, C_0402, 175".  Buy that row as one part at the
    lowest rating and the parts on the 12 V input rail are over-volted.

    The reason it groups that way is that the voltage rating is not in the
    grouping key, and the reason for *that* is that it is not a schematic
    field -- it is derived here, from the rail each capacitor actually
    bridges.  Until it becomes one, the split has to be reported rather than
    exported, which is what this rule does.
    """
    id = "bom.line_split"
    description = "A BOM line must resolve to a single purchasable part"
    severity = Severity.WARNING

    def check(self, design, ctx):
        for line in bom_lines(design):
            if len(line["specs"]) < 2:
                continue
            yield self.warn(
                "%s x%d exports as one BOM line but needs %d different parts: "
                "%s" % (line["value"] or "?", line["quantity"],
                        len(line["specs"]),
                        "; ".join(line["specs"][:4])),
                refs=tuple(line["refs"][:8]),
                fix={"action": "split_bom_line",
                     "value": line["value"],
                     "footprint": line["footprint"],
                     "specifications": line["specs"]},
                data={"quantity": line["quantity"],
                      "distinct_specifications": len(line["specs"]),
                      "specifications": line["specs"]})


def rules():
    return [OrderableMPN(), ManufacturerNamed(), BOMLineIsOnePart()]
