"""Ordering codes for the two-terminal passives.

A netlist can say "100nF, 0402" and be complete.  A *bill of materials* cannot:
an assembly house buys ordering codes, and "CAP" is not one.  This module turns
the value and footprint a design already declares into either a real ordering
code or an explicit, reasoned refusal to write one.

Why a refusal is a first-class result
-------------------------------------

The obvious implementation -- a table of plausible part numbers -- is the exact
failure this project has recorded three times (DECISIONS D-005, D-006, D-007):
structurally sound reasoning producing a wrong *quantity*, believed because the
reasoning was sound.  A fabricated MPN is worse than a blank one, because a
blank one stops the order and a wrong one ships the wrong part.

So a series is only usable here if **every field of its ordering code is
derivable** from facts the design states.  That is a stronger test than "the
grammar is documented", and it splits the passives cleanly in two:

*   **Yageo RC thick-film resistors** pass.  The global part number is
    ``RC | size | tolerance | packaging | TCR | reel | resistance | L`` and
    nothing in it depends on the individual part -- size, tolerance and value
    are all stated by the design, and the remaining fields are constants.  The
    grammar and the per-size availability envelope below are transcribed from
    the vendor datasheet, ``RC_L series`` product specification V.14,
    14 November 2025.

*   **MLCCs fail**, and this is not a gap in effort.  Samsung's CL numbering
    (`CL 10 A 106 M P 8 N N N C`) puts a **thickness code** in field 7, and
    Murata's GRM numbering has the same field.  Thickness is a property of the
    individual part -- it varies with capacitance and voltage inside one case
    size -- so it cannot be derived from value, size, tolerance and voltage.
    It has to be read out of the manufacturer's product-lineup table.  Until
    that table is transcribed into ``vendor/``, constructing a CL or GRM code
    here would mean guessing one character, and a CL05B104K**?**5NNNC that
    does not exist orders nothing.

    What *is* derivable is the full purchasing specification -- case size,
    dielectric, capacitance, tolerance and the voltage rating the rail
    actually needs.  That is recorded instead, so the line is buyable by
    specification even while it is not orderable by code, and
    ``bom.orderable`` reports the difference.

*   **Inductors and ferrite beads fail for a different and more interesting
    reason**: the design does not state enough to select one.  A 2.2 uH buck
    inductor is defined by its saturation and RMS current, and a ferrite bead
    by its DC current rating; neither is anywhere in the model.  No ordering
    code could be correct here regardless of which series it came from, and
    saying so is the useful output.

Every result carries an ``mpn_source`` string, classified the same way
``bdgen.references`` classifies pin data: a citation when there is a part, a
reason when there is not.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


# --------------------------------------------------------------------------
# Parsing what the design already says
# --------------------------------------------------------------------------

#: EIA case code out of a KiCad footprint name, e.g.
#: "Resistor_SMD:R_0402_1005Metric" -> "0402".  The imperial code is the one
#: every ordering system keys on, and it is the first of the two.
_SIZE_RE = re.compile(r"_(\d{4})_\d{4}Metric")

#: "249k", "4k7", "49R9", "10m", "0" -- a magnitude with the multiplier either
#: trailing or standing in for the decimal point.  Case is load-bearing on
#: exactly one letter: "M" is mega and "m" is milli, which is how "10m 1%"
#: means a 10 milliohm sense resistor and not a 10 megohm one.
_MAGNITUDE_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*([RrKkMmGgpnuµ]?)(\d*)$")

_MULTIPLIER = {"": 1.0, "R": 1.0, "r": 1.0, "K": 1e3, "k": 1e3,
               "M": 1e6, "m": 1e-3, "G": 1e9, "g": 1e9,
               "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6}

_TOLERANCE_RE = re.compile(r"([\d.]+)\s*%")

#: "600R@100MHz" -- a ferrite bead is specified by impedance at a frequency,
#: not by a component value, so it does not go through the magnitude parser.
_BEAD_RE = re.compile(r"^([\d.]+)\s*[Rr]?\s*@\s*([\d.]+)\s*([kMG]?)Hz$")


def eia_size(footprint: str) -> str:
    """"Capacitor_SMD:C_0603_1608Metric" -> "0603".  "" if not a chip part."""
    m = _SIZE_RE.search(footprint or "")
    return m.group(1) if m else ""


def parse_tolerance(text: str):
    """Percentage tolerance stated in a value string, or None if it is not."""
    m = _TOLERANCE_RE.search(text or "")
    return float(m.group(1)) if m else None


def parse_magnitude(text: str):
    """"4k7" -> 4700.0, "10m" -> 0.01, "100nF" -> 1e-7.  None if unparseable.

    Distinct from ``BoardBuilder.parse_value``, which exists to pick a
    capacitor package and so only has to get the order of magnitude right.
    An ordering code is decided by the digits, so this one has to be exact and
    has to refuse rather than return 0.0 for input it does not understand.
    """
    if text is None:
        return None
    s = _TOLERANCE_RE.sub("", text).strip()
    # A trailing unit is not part of the number: "100nF" -> "100n", "1uH" ->
    # "1u", "220" -> "220".  Stripping it here keeps the magnitude regex from
    # having to know which quantity it is looking at.
    s = re.sub(r"[FHΩ]$", "", s)
    m = _MAGNITUDE_RE.match(s)
    if not m:
        return None
    head, mult, tail = m.groups()
    if mult not in _MULTIPLIER:
        return None
    try:
        value = float(head + ("." + tail if tail else ""))
    except ValueError:
        return None
    return value * _MULTIPLIER[mult]


# --------------------------------------------------------------------------
# Preferred-number series
# --------------------------------------------------------------------------

#: IEC 60063 E24 and E96 significands.  A resistor is only orderable if its
#: value is in the series the manufacturer actually stocks for that tolerance
#: grade -- "50k" reads like a round number and is not an E24 value (E24 has
#: 47k and 51k), so no thick-film manufacturer makes one.  This is the check
#: that turns "the BOM looks fine" into "three of these cannot be bought".
E24 = (100, 110, 120, 130, 150, 160, 180, 200, 220, 240, 270, 300,
       330, 360, 390, 430, 470, 510, 560, 620, 680, 750, 820, 910)

E96 = (100, 102, 105, 107, 110, 113, 115, 118, 121, 124, 127, 130,
       133, 137, 140, 143, 147, 150, 154, 158, 162, 165, 169, 174,
       178, 182, 187, 191, 196, 200, 205, 210, 215, 221, 226, 232,
       237, 243, 249, 255, 261, 267, 274, 280, 287, 294, 301, 309,
       316, 324, 332, 340, 348, 357, 365, 374, 383, 392, 402, 412,
       422, 432, 442, 453, 464, 475, 487, 499, 511, 523, 536, 549,
       562, 576, 590, 604, 619, 634, 649, 665, 681, 698, 715, 732,
       750, 768, 787, 806, 825, 845, 866, 887, 909, 931, 953, 976)


def significand(value: float) -> int:
    """The three-digit significand of a value, decade-normalised.

    249000 -> 249, 4.64 -> 464, 0.0499 -> 499.  Rounded rather than truncated
    because the value arrives as a float: 4.64e3 / 1e3 is not always exactly
    4.64, and truncating that would read as 463 and reject a stocked part.
    """
    if value <= 0:
        return 0
    decade = 1.0
    while value * decade < 100:
        decade *= 10.0
    while value * decade >= 1000:
        decade /= 10.0
    return int(round(value * decade))


def in_series(value: float, *series) -> bool:
    sig = significand(value)
    return any(sig in s for s in series)


# --------------------------------------------------------------------------
# The result of a selection
# --------------------------------------------------------------------------

#: What has to happen next for a line to become orderable.  These are four
#: genuinely different jobs landing on three different desks, and collapsing
#: them into "no MPN" is what makes a BOM gap report unactionable:
#:
#:   ORDERABLE      nothing; there is a code and a citation for it.
#:   SOURCING       purchasing looks the code up.  The design is complete and
#:                  correct and every electrical parameter is pinned down.
#:   UNDERSPECIFIED the *designer* states a missing parameter.  No catalogue
#:                  lookup helps: nobody can pick a buck inductor without a
#:                  saturation current.
#:   NOT_STOCKED    the *designer* changes the value.  The specification is
#:                  complete and names a part that is not manufactured -- a
#:                  50k resistor, a 0.1% E192 value.  Left alone this is the
#:                  worst of the four, because it looks entirely ordinary on
#:                  a schematic and fails at the distributor.
ORDERABLE = "orderable"
SOURCING = "sourcing"
UNDERSPECIFIED = "underspecified"
NOT_STOCKED = "not_stocked"


@dataclass
class Selection:
    """Either an ordering code, or the reason there is not one.

    ``mpn`` empty is a legitimate, expected outcome -- see the module
    docstring.  ``source`` always says something: a citation when the part is
    real, the reason when it is not, so nothing is ever silently blank.
    """
    mpn: str = ""
    manufacturer: str = ""
    #: complete purchasing specification, whether or not a code was found.
    #: "MLCC 0402 X7R 100nF +-10% 25V" is buyable by a human even with no MPN.
    spec: str = ""
    #: provenance, in the sense bdgen.references uses the word
    source: str = ""
    #: what is missing, when something is.  "" when the line is orderable.
    gap: str = ""
    #: one of the four constants above
    tier: str = ORDERABLE

    @property
    def orderable(self) -> bool:
        return bool(self.mpn)


# --------------------------------------------------------------------------
# Yageo RC thick-film chip resistors
# --------------------------------------------------------------------------

#: Vendor datasheet, RC_L series product specification V.14 (14 Nov 2025),
#: "GLOBAL PART NUMBER" and the per-size electrical table.  Recorded as a
#: citation on every part this module emits.
RC_SOURCE = ("datasheet: Yageo RC_L series product specification V.14, "
             "14 Nov 2025, GLOBAL PART NUMBER")

#: Tolerance percentage -> the datasheet's tolerance letter.
RC_TOLERANCE_CODE = {0.1: "B", 0.5: "D", 1.0: "F", 5.0: "J"}

#: Per size: (power rating, {tolerance: (min ohm, max ohm)}).  Transcribed row
#: by row from the datasheet's electrical table, standard-power variant.
#:
#: Carrying the envelope, not just the grammar, is the whole safeguard: the
#: grammar will happily produce a syntactically perfect ordering code for a
#: part the manufacturer does not make.  The rows genuinely differ -- 5% tops
#: out at 22 MΩ on 0603 and 1210 but 100 MΩ on 0402, 0805 and 1206 -- so a
#: size cannot be filled in by copying its neighbour.  A size that is not
#: listed here is refused rather than assumed.
RC_ENVELOPE = {
    "0201": ("1/20W", {5.0: (1, 100e6), 1.0: (1, 10e6),
                       0.5: (1, 1e6), 0.1: (10, 1e6)}),
    "0402": ("1/16W", {5.0: (1, 100e6), 1.0: (1, 10e6),
                       0.5: (1, 1e6), 0.1: (10, 1e6)}),
    "0603": ("1/10W", {5.0: (1, 22e6), 1.0: (1, 10e6),
                       0.5: (1, 1e6), 0.1: (10, 1e6)}),
    "0805": ("1/8W",  {5.0: (1, 100e6), 1.0: (1, 10e6),
                       0.5: (1, 1e6), 0.1: (10, 1e6)}),
    "1206": ("1/4W",  {5.0: (1, 100e6), 1.0: (1, 10e6),
                       0.5: (1, 1e6), 0.1: (10, 1e6)}),
    "1210": ("1/2W",  {5.0: (1, 22e6), 1.0: (1, 10e6),
                       0.5: (10, 1e6), 0.1: (10, 1e6)}),
    "1218": ("1W",    {5.0: (1, 1e6), 1.0: (1, 1e6),
                       0.5: (10, 1e6), 0.1: (10, 1e6)}),
    "2010": ("3/4W",  {5.0: (1, 22e6), 1.0: (1, 10e6),
                       0.5: (10, 1e6), 0.1: (10, 1e6)}),
    "2512": ("1W",    {5.0: (1, 22e6), 1.0: (1, 10e6),
                       0.5: (10, 1e6), 0.1: (10, 1e6)}),
}

#: Tolerance grades and the preferred-number series stocked at each.  1% and
#: tighter are "E24/E96" in the datasheet, i.e. the union -- which is why a
#: 240 ohm 1% part (E24, not E96) is orderable and a 12.9k 0.1% one (E192) is
#: not.
RC_SERIES_FOR = {5.0: (E24,), 1.0: (E24, E96),
                 0.5: (E24, E96), 0.1: (E24, E96)}

#: A resistor whose value the design leaves untoleranced is a pull-up, a
#: series damper or an LED ballast -- nothing that constrains it.  Ordering the
#: loosest grade is the choice that cannot be wrong on function, only on cost,
#: and it is recorded in the provenance string so the assumption is visible.
RC_DEFAULT_TOLERANCE = 5.0

#: Below this the RC series is a jumper part, not a resistor: the datasheet's
#: jumper criterion is "< 50 mohm" and its resistance range starts at 1 ohm.
RC_JUMPER_MAX_OHM = 0.05


def resistance_code(ohms: float) -> str:
    """Yageo's resistance field: digits with R/K/M standing in for the point.

    The datasheet gives "97R6 = 97.6", "9K76 = 9760", "1M = 1,000,000", i.e.
    the value is written in the unit the letter names and *trailing fractional
    zeros are dropped*.  That last part is the whole subtlety, and it is why
    11 kohm 1% is RC0402FR-0711KL and not RC0402FR-0711K0L, and 1.00 kohm 1%
    is RC0402FR-071KL and not RC0402FR-071K00L -- both confirmed against the
    manufacturer's own listings rather than reasoned from the grammar.
    """
    for letter, scale in (("M", 1e6), ("K", 1e3), ("R", 1.0)):
        if ohms >= scale:
            break
    # 0 ohm falls through to the R decade, giving "0R", the jumper code.
    digits = ("%.4g" % (ohms / scale))
    if "." in digits:
        digits = digits.rstrip("0").rstrip(".")
        whole, _, frac = digits.partition(".")
        return whole + letter + frac
    return digits + letter


def select_resistor(value: str, footprint: str) -> Selection:
    """A Yageo RC ordering code, or the reason the value cannot be bought."""
    size = eia_size(footprint)
    envelope = RC_ENVELOPE.get(size)
    ohms = parse_magnitude(value)
    tol = parse_tolerance(value)
    stated = tol is not None
    if tol is None:
        tol = RC_DEFAULT_TOLERANCE

    spec = "thick film %s %s %s" % (size or "?", value.strip(),
                                    "" if stated else "(tolerance not stated)")
    spec = " ".join(spec.split())

    if ohms is None:
        return Selection(spec=spec, source="value %r not parseable" % value,
                         gap="unparseable value",
                         tier=UNDERSPECIFIED)
    if envelope is None:
        return Selection(
            spec=spec,
            source="no ordering envelope for case size %r" % (size or "?"),
            gap="case size %s is not in the RC series envelope" % (size or "?"),
            tier=NOT_STOCKED)

    power, ranges = envelope
    code = RC_TOLERANCE_CODE.get(tol)
    if code is None or tol not in ranges:
        return Selection(
            spec=spec,
            source="RC series is not stocked at %g%% tolerance" % tol,
            gap="%g%% tolerance: RC offers only %s"
                % (tol, ", ".join("%g%%" % t for t in sorted(RC_TOLERANCE_CODE))),
            tier=NOT_STOCKED)

    # A jumper is a conductor, not a resistance: it has its own ordering code
    # ("0R") and its own criterion, and it sits below the resistance range.
    if ohms <= RC_JUMPER_MAX_OHM:
        if ohms != 0.0:
            return Selection(
                spec=spec,
                source="%g ohm is below the RC resistance range" % ohms,
                gap=("%s is a current-sense value, not a general-purpose "
                     "resistor; needs a metal-element sense series with a "
                     "stated power and temperature coefficient"
                     % value.strip()),
                tier=NOT_STOCKED)
        mpn = "RC%s%sR-07%sL" % (size, RC_TOLERANCE_CODE[5.0],
                                 resistance_code(0.0))
        return Selection(
            mpn=mpn, manufacturer="Yageo",
            spec="thick film jumper %s, %s" % (size, power),
            source=RC_SOURCE)

    low, high = ranges[tol]
    if not (low <= ohms <= high):
        return Selection(
            spec=spec,
            source="%g ohm is outside the RC%s %g%% range" % (ohms, size, tol),
            gap="RC%s at %g%% covers %g to %g ohm" % (size, tol, low, high),
            tier=NOT_STOCKED)

    if not in_series(ohms, *RC_SERIES_FOR[tol]):
        names = "E24" if tol == 5.0 else "E24/E96"
        return Selection(
            spec=spec,
            source="%s is not an %s preferred value" % (value.strip(), names),
            gap=("%s is not a stocked %s value -- no thick-film manufacturer "
                 "makes it; the design must move to an adjacent preferred "
                 "value" % (value.strip(), names)),
            tier=NOT_STOCKED)

    mpn = "RC%s%sR-07%sL" % (size, code, resistance_code(ohms))
    return Selection(
        mpn=mpn, manufacturer="Yageo",
        spec="thick film %s %s +-%g%% %s" % (size, value.strip().split()[0],
                                             tol, power),
        source=RC_SOURCE if stated
               else RC_SOURCE + "; tolerance not stated in the design, "
                                "ordered at the loosest grade (+-5%, E24)")


# --------------------------------------------------------------------------
# MLCCs -- specified here, ordered elsewhere
# --------------------------------------------------------------------------

#: Above this capacitance a class I dielectric is not available in chip sizes,
#: and below it a class II part's DC-bias and temperature coefficient would
#: swamp the value.  1 nF is the conventional dividing line and it puts every
#: front-end compensation capacitor on this board into C0G, which is where
#: they have to be.
CLASS_I_MAX_F = 1e-9

#: Standard MLCC voltage ratings, in volts.
MLCC_RATINGS = (6.3, 10.0, 16.0, 25.0, 50.0, 100.0, 250.0)

#: Class II ceramics lose a large fraction of their capacitance under DC bias,
#: so the working voltage is derated against the rating rather than compared
#: to it.  Two-to-one is the standard convention -- it is a practice, not a
#: datasheet number, and it is labelled as such wherever it is reported.
MLCC_DERATING = 2.0

MLCC_GAP = ("ordering code carries a part-specific thickness field (Samsung "
            "CL field 7, Murata GRM equivalent) that is not derivable from "
            "value, size, tolerance or voltage; it has to come from the "
            "manufacturer product-lineup table")


def dielectric_for(farads: float) -> str:
    return "C0G" if farads <= CLASS_I_MAX_F else "X7R"


def tolerance_for(farads: float) -> str:
    """The tolerance grade a part of this size is actually made to."""
    if farads < 10e-12:
        return "+-0.25pF"
    return "+-5%" if farads <= CLASS_I_MAX_F else "+-10%"


def voltage_rating_for(working_v: float):
    """Smallest standard rating that clears the derated working voltage."""
    needed = abs(working_v) * MLCC_DERATING
    for r in MLCC_RATINGS:
        if r >= needed:
            return r
    return None


def format_farads(farads: float) -> str:
    for unit, scale in (("uF", 1e-6), ("nF", 1e-9), ("pF", 1e-12)):
        if farads >= scale:
            return ("%g" % (farads / scale)) + unit
    return "%g F" % farads


def select_capacitor(value: str, footprint: str,
                     working_v: float = None) -> Selection:
    """The full purchasing specification for an MLCC.  Never an ordering code.

    ``working_v`` is the voltage across the part, which the design knows only
    where both of the capacitor's nets are declared rails.  Without it the
    specification is incomplete -- and an incomplete specification is a real
    finding, not a nuisance: nobody can buy a capacitor without knowing what
    it stands off.
    """
    size = eia_size(footprint)
    farads = parse_magnitude(value)
    if farads is None or not size:
        return Selection(
            source="value %r / footprint %r not recognised as a chip MLCC"
                   % (value, footprint),
            gap="unparseable capacitor",
            tier=UNDERSPECIFIED)

    dielectric = dielectric_for(farads)
    tol = tolerance_for(farads)
    head = "MLCC %s %s %s %s" % (size, dielectric, format_farads(farads), tol)

    if working_v is None:
        return Selection(
            spec=head + ", voltage rating UNSPECIFIED",
            source="working voltage unknown: neither terminal is on a "
                   "declared rail",
            gap=("no voltage rating can be chosen -- the capacitor's nets are "
                 "not declared rails, so the design never states what it "
                 "stands off"),
            tier=UNDERSPECIFIED)

    rating = voltage_rating_for(working_v)
    if rating is None:
        return Selection(
            spec=head + ", %.3g V working" % working_v,
            source="no standard MLCC rating clears %.3g V derated %g:1"
                   % (working_v, MLCC_DERATING),
            gap="working voltage %.3g V exceeds the chip MLCC range"
                % working_v,
            tier=NOT_STOCKED)

    # ``spec`` is the purchasable identity and nothing else -- two capacitors
    # with the same spec string are the same order line.  The working voltage
    # that produced the rating is rationale, so it goes in the provenance:
    # putting it in the spec made a 3.3 V and a 5 V decap on the same 10 V
    # part look like two different parts to ``bom.line_split``.
    return Selection(
        spec="%s %gV" % (head, rating),
        source="specified from the design: %.3g V working, derated %g:1; "
               "ordering code not sourced" % (working_v, MLCC_DERATING),
        gap=MLCC_GAP, tier=SOURCING)


# --------------------------------------------------------------------------
# Inductors and ferrite beads -- underspecified by the design, not by us
# --------------------------------------------------------------------------

def select_inductor(value: str, footprint: str) -> Selection:
    """A chip inductor cannot be selected from inductance and size alone.

    Two 2.2 uH 0603 inductors from the same series differ by a factor of three
    in saturation current and by an order of magnitude in DCR, and on this
    board they are buck output inductors, where saturation current *is* the
    specification.  The design states neither, so there is no series in which
    a correct ordering code exists -- which makes this a gap in the design,
    not in the catalogue.
    """
    size = eia_size(footprint)
    henries = parse_magnitude(value)
    spec = "chip inductor %s %s" % (size or "?", value.strip())
    if henries is None:
        return Selection(spec=spec, source="value %r not parseable" % value,
                         gap="unparseable inductance",
                         tier=UNDERSPECIFIED)
    return Selection(
        spec=spec + ", Isat/Irms and DCR UNSPECIFIED",
        source="design states inductance and size only",
        gap=("no saturation or RMS current is declared; a switching-regulator "
             "inductor cannot be selected without them"),
        tier=UNDERSPECIFIED)


def select_ferrite(value: str, footprint: str) -> Selection:
    """Same shape of gap as the inductor, one axis over.

    A bead is bought on impedance at a frequency *and* rated DC current, and
    the current is what decides whether it saturates into a straight wire on
    the rail it is filtering.
    """
    size = eia_size(footprint)
    m = _BEAD_RE.match((value or "").strip())
    if not m:
        return Selection(
            spec="ferrite bead %s %s" % (size or "?", value.strip()),
            source="value %r is not an impedance-at-frequency" % value,
            gap="unparseable bead impedance",
            tier=UNDERSPECIFIED)
    ohms, freq, mult = m.groups()
    return Selection(
        spec="ferrite bead %s, %s ohm @ %s %sHz, rated current UNSPECIFIED"
             % (size or "?", ohms, freq, mult),
        source="design states impedance and frequency only",
        gap=("no rated DC current is declared; a bead saturates well below "
             "its rating and the filter then does nothing"),
        tier=UNDERSPECIFIED)


# --------------------------------------------------------------------------
# Dispatch
# --------------------------------------------------------------------------

#: ``Part.attributes["passive_class"]`` -> selector.  Keyed on an explicit
#: attribute rather than on the library key or the reference designator, both
#: of which are conventions a new design is free to break.
SELECTORS = {
    "resistor": select_resistor,
    "capacitor": select_capacitor,
    "inductor": select_inductor,
    "ferrite": select_ferrite,
}


def select(passive_class: str, value: str, footprint: str,
           working_v: float = None) -> Selection:
    """Resolve one passive.  Unknown classes return an empty selection."""
    fn = SELECTORS.get(passive_class)
    if fn is None:
        return Selection(source="no selector for passive class %r"
                                % passive_class,
                         gap="unknown passive class",
                         tier=UNDERSPECIFIED)
    if fn is select_capacitor:
        return fn(value, footprint, working_v)
    return fn(value, footprint)


def apply_to(inst, selection: Selection) -> None:
    """Record a selection on an instance, MPN and provenance together."""
    inst.mpn = selection.mpn
    inst.manufacturer = selection.manufacturer
    inst.mpn_source = selection.source
    inst.attributes["order_tier"] = selection.tier
    if selection.spec:
        inst.attributes["order_spec"] = selection.spec
    if selection.gap:
        inst.attributes["order_gap"] = selection.gap
    else:
        inst.attributes.pop("order_gap", None)
