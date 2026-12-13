"""Pin arrangements of the generated IC symbols, as each data sheet's application circuit draws the part: power in on
the left, power out on the right, control inputs left, status outputs right, empty rows where a pin's parts hang or
stand. Only the drawing changes: pin numbers, names, types and units are the pin table's.

STYLES: symbol name (in the unit's generated library, bdgen.readable.kisch.LIB) -> one dict per unit with the sides
L, R, T, B; entries are a pin name (every pin of that name) or number, an int is that many empty rows. This table holds
public parts drawn as their data sheets draw them; a unit adds its own parts (placeholders, connectors arranged for
its drawing) or overrides an entry with its plan's STYLES."""
import re

from . import kisch as K
from . import recipes as R

STYLES = {
    # TI LM74700-Q1 SNOSD17: ANODE in left, CATHODE out right, GATE up to the FET, VCAP to CATHODE
    "LM74700QDBVRQ1": [dict(L=["ANODE", "EN"], R=["CATHODE", 3, "VCAP"], T=["GATE"], B=["GND"])],
    # TI LMR33630-Q1 SNVSB26C typical application: VIN, EN left; BOOT, SW, FB, PG right; VCC cap to GND
    "LMR33630ADDAR": [dict(L=["VIN", 3, "EN", 3, "VCC"], R=["SW", 2, "BOOT", 6, "PG", 6, "FB"], B=["GND"])],
    # TI LM5156-Q1 SNVSBI7B typical boost: BIAS, EN/UVLO left with RT, SS, COMP to GND; GATE, CS to the FET right
    "LM5156QPWPRQ1": [dict(L=["BIAS", 2, "EN/UVLO/SYNC", 3, "DITHOFF", 2, "RT", 3, "SS", 3, "COMP"],
                              R=["VCC", 3, "GATE", 3, "CS", 3, "FB", 3, "PGOOD", 2, "NC"], B=["PGND", "AGND"])],
    # TI LM27761 SNVSA85D: VIN, EN, flying capacitor left; VOUT, VFB divider, CPOUT right
    "LM27761DSGR": [dict(L=["VIN", 3, "EN", 3, "C+", 2, "C-"], R=["VOUT", 3, "VFB", 3, "CPOUT"], B=["GND", "PAD"])],
    "ADL5320ARKZ-R7": [dict(L=["RFIN"], R=["RFOUT_VCC"], B=["GND"])],
    "TGA2237-SM": [dict(L=["RF_IN", 2, "VG"], R=["RF_OUT"], T=["VD"], B=["GND"])],
    "ADL5519ACPZ-R7": [dict(L=["INHA", "INLA", 3, "INHB", "INLB", 3, "FBKA", "VSTA", 3, "FBKB", "VSTB", 3, "TADJ"],
                               R=["OUTA", 3, "OUTB", 3, "CLPA", 3, "CLPB", 3, "OUTP", "OUTN", "VREF"],
                               T=["VPSA", "VPSB"], B=["COMM"])],
    # ADI ADP7118 data sheet: VIN, EN, SS left; VOUT, SENSE right
    "ADP7118ACPZN-R7": [dict(L=["VIN", 3, "EN", 3, "SS"], R=["VOUT", 2, "SENSE/ADJ"], B=["GND"])],
    # TI TPS25947 SLVSFC9C Fig. 8-2: IN, EN/UVLO-OVLO divider left; OUT, FLT, AUXOFF right; ILM, DVDT, ITIMER to GND
    "TPS259470LRPWR": [dict(L=["IN", 4, "EN/UVLO", 4, "OVLO"],
                               R=["AUXOFF", 2, "OUT", 4, "~{FLT}", 1, "ITIMER", 5, "DVDT", 5, "ILM"], B=["GND"])],
    # UVLO/OVLO divider, the supervisor cut resistor and the ITIMER, DVDT and ILM parts each hang at their own pin
    "TPS259470ARPWR": [dict(L=["IN", 4, "EN/UVLO", 4, "OVLO"],
                               R=["AUXOFF", 2, "OUT", 4, "~{FLT}", 1, "ITIMER", 5, "DVDT", 5, "ILM"], B=["GND"])],
    # TI INA381 SBOS848B: IN-/IN+ left (the shunt is drawn above them), ALERT, VOUT = CMPIN, CMPREF divider right
    "INA381A1QDGSRQ1": [dict(L=["IN-", 2, "IN+", 3, "RESET", 2, "NC"], R=["~{ALERT}", 2, "VOUT", "CMPIN", 5, "CMPREF"],
                                 T=["VS+"], B=["GND"])],
    # Microchip MIC22705 / MIC22405 typical application circuits
    "MIC22705YML-TR": [dict(L=["PVIN", 2, "SVIN", 4, "EN/DLY", 4, "RC", 4, "COMP"], R=["SW", 4, "FB", 5, "PG", "NC"],
                                B=["PGND", "SGND", "GND"])],
    "MIC22405YML-TR": [dict(L=["PVIN", 2, "SVIN", 4, "EN/DLY", 4, "RC", 4, "COMP"],
                                R=["SW", 4, "FB", 5, "CF", 4, "PG", "NC"], B=["PGND", "SGND", "GND"])],
    # TI TPS6287x-Q1 SLVSFJ3E Fig. 9-1
    "TPS62870QWRXSRQ1": [dict(L=["VIN", 2, "EN", 2, "MODE/SYNC", 3, "VSEL", 4, "FSEL", 4, "SDA", 5, "SCL"],
                                  R=["SW", 4, "VOSNS", 3, "GOSNS", 3, "COMP", 5, "PG", "SYNC_OUT"], B=["GND", "EP"])],
    # TI TPS7A52-Q1 SBVS296B Fig. 8-1
    "TPS7A5201WQRTKRQ1": [dict(L=["IN", 2, "EN", 5, "NR/SS", 3, "BIAS"], R=["OUT", 5, "FB", 5, "PG", 1, "NC", "DNC"],
                                   B=["GND", "EP"])],
    "LM3880MF-1AA_NOPB": [dict(L=[5, "EN"], R=[5, "FLAG1", 5, "FLAG2", 5, "FLAG3"], T=["VCC"], B=["GND"])],
    "TPS22918TDBVRQ1": [dict(L=["VIN", 2, "ON", 2, "CT"], R=["VOUT", "QOD"], B=["GND"])],
    "TPS70933QDBVRQ1": [dict(L=["IN", 3, "EN"], R=["OUT", 3, "NC"], B=["GND"])],
    "TPS70925QDBVRQ1": [dict(L=["IN", 3, "EN"], R=["OUT", 3, "NC"], B=["GND"])],
    # line transceivers: logic left, each bus pair on the right with its lines 6-7 rows apart (the TVS fits between them)
    "TCAN3413DR": [dict(L=["TXD", 2, "STB"], R=["RXD", 3, "CANH", 7, "CANL"], T=["VCC", "VIO"], B=["GND"])],
    "ESD2CAN24DBZRQ1": [dict(L=["1"], R=["2"], B=["3"])],
    "THVD2452VDR": [dict(L=["D", 1, "R", 1, "SLR", 1, "NC", 2, "DE", "~{RE}"], R=["Y", 6, "Z", 3, "A", 6, "B"],
                             T=["VCC", "VIO"], B=["GND"])],
    "THVD2450VDRCR": [dict(L=["D", 1, "SLR", 3, "R", 4, "DE", "~{RE}"], R=[2, "A", 6, "B"], T=["VCC", "VIO"],
                               B=["GND", "EP"])],
    "AM26LV32EIRGYR": [dict(L=["1Y", 2, "2Y", 2, "3Y", 2, "4Y", 4, "G", 2, "~{G}"],
                                R=["1A", 6, "1B", 3, "2A", 6, "2B", 3, "3A", 6, "3B", 3, "4A", 2, "4B"], T=["VCC"],
                                B=["GND", "EP"])],
    # Micron DDR4 x16: address and command left, data lanes right (lower byte, then upper byte), supplies top
    "MT40A1G16TD-062E_AAT_F": [dict(
        L=["A0", "A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8", "A9", "A10/AP", "A11", "A12/BC_n", "A13", "WE_n/A14",
           "CAS_n/A15", "RAS_n/A16", 1, "BA0", "BA1", "BG0", 1, "ACT_n", "CS_n", "CKE", "ODT", "PAR", 1, "CK_t", "CK_c", 5,
           "ALERT_n", 5, "RESET_n", 8, "TEN"],    # (rows apart: each pull stands or hangs at its pin)
        R=["DQ0", "DQ1", "DQ2", "DQ3", "DQ4", "DQ5", "DQ6", "DQ7", "LDQS_t", "LDQS_c", 5, "LDM_n/LDBI_n", 1, "DQ8", "DQ9",
           "DQ10", "DQ11", "DQ12", "DQ13", "DQ14", "DQ15", 5, "UDQS_c", 5, "UDM_n/UDBI_n", 1, "UDQS_t", 5, "ZQ", 4, "NC"],
        T=["VDD", "VDDQ", "VPP", "VREFCA"], B=["VSS", "VSSQ"])],
    # Microchip MIC5166 DS20006085B Fig. 6-1
    "MIC5166YML-TR": [dict(L=["VIN", 2, "VDDQ", 3, "EN", 4, "PG"], R=["VTT", 2, "SNS", 3, "VREF"], T=["BIAS"],
                               B=["PGND", "AGND", "ePAD"])],
    # TI TLA2528 SBAS961A: the eight inputs left, each with its divider / series resistor and filter capacitor
    "TLA2528IRTER": [dict(L=sum(([f"AIN{k}/GPIO{k}", 4] for k in range(8)), [])[:-1],
                              R=["SDA", "SCL", 2, "ADDR", 5, "DECAP", 5, "NC"], T=["AVDD", "DVDD"], B=["GND", "EP"])],
    # TI ADS7138-Q1 SBAS977A: TLA2528 pinout, pin 12 ALERT (left open) in place of NC
    "ADS7138QRTERQ1": [dict(L=sum(([f"AIN{k}/GPIO{k}", 4] for k in range(8)), [])[:-1],
                                R=["SDA", "SCL", 2, "ADDR", 5, "DECAP", 5, "ALERT"], T=["AVDD", "DVDD"], B=["GND", "EP"])],
    # TI SN74LVC2G07-Q1: inputs left, open-drain outputs right
    "SN74LVC2G07BDCKRQ1": [dict(L=["1A", 3, "2A"], R=["1Y", 3, "2Y"], T=["VCC"], B=["GND"])],
    "SN74LVC1G125DCKR": [dict(L=["A", 2, "~{OE}"], R=["Y"], T=["VCC"], B=["GND"])],
    "SN74LVC1G00BDCKRQ1": [dict(L=["A", 2, "B"], R=["Y"], T=["VCC"], B=["GND"])],
    "SN74LVC1G38DCKR": [dict(L=["A", 2, "B"], R=["Y"], T=["VCC"], B=["GND"])],
    # TI TMP1075 / PCA9538 / TPS3431
    "TCAL9538PWR": [dict(L=["SDA", "SCL", 2, "~{RESET}", 2, "A0", "A1"], R=["P0", 5, "P1", "P2", 5, "P3", "P4", "P5", "P6",
                                                                             "P7", 2, "~{INT}"], T=["VCC"], B=["GND"])],
    "TPS3431SDRBR": [dict(L=["WDI", 1, "SET1", 5, "EN"], R=["~{WDO}", 5, "ENOUT", 5, "CWD"], T=["VDD"], B=["GND", "EP"])],
    "TPS3431SQDRBRQ1": [dict(L=["WDI", 1, "SET1", 5, "EN"], R=["~{WDO}", 5, "ENOUT", 5, "CWD"], T=["VDD"], B=["GND", "EP"])],
    # Microchip oscillators and clock generator
    "DSC1001DL5-050.0000": [dict(L=["STANDBY#"], R=["OUT"], T=["VDD"], B=["GND"])],
    "DSC1123CL2-125.0000": [dict(L=[5, "Enable", 1, "N/C"], R=["OUT", 1, "OUT-"], T=["VDD"], B=["Ground"])],
    "DSC557-0344FL1T": [dict(L=["OE", 1, "NC"], R=["CLK0+", 5, "CLK0-", 5, "CLK1+", 5, "CLK1-"], T=["VDD0", "VDD1"],
                                 B=["VSS", "EP"])],
    "RV-3032-C7-32.768KHZ-2.5PPM-TA-QA": [dict(L=["VBACKUP", 5, "EVI"], R=[5, "SDA", 5, "SCL", 5, "INT", 1, "CLKOUT"],
                                                   T=["VDD"], B=["VSS"])],
    "ERF8-010-05.0-L-DV-K-TR": [dict(L=[str(k) for k in range(1, 21)])],
    # TI AM26LV31E (SLLS848C): inputs and enables left, each output pair Y/Z together on the right (TVS between them)
    "AM26LV31ESDREP": [dict(L=["1A", 9, "2A", 9, "3A", 9, "4A", 7, "G", "~{G}"],
                               R=["1Y", 6, "1Z", 2, "2Y", 6, "2Z", 2, "3Y", 6, "3Z", 2, "4Y", 6, "4Z"], T=["VCC"], B=["GND"])],
    # FTDI FT4232H DS_FT4232H section 6: supply and USB left, the four ports right
    "FT4232H-56Q-REEL": [dict(
        L=["RESET#", 5, "EECS", 5, "EECLK", 1, "EEDATA", 1, "VREGIN", 1, "VREGOUT", 1, "DP", "DM", 1, "TEST", 2, "REF", 4,
           "OSCI", 4, "OSCO"],
        R=[f"ADBUS{k}" for k in range(8)] + [1] + [f"BDBUS{k}" for k in range(8)] + [1] + [f"CDBUS{k}" for k in range(8)]
        + [1] + [f"DDBUS{k}" for k in range(8)] + [1, "PWREN#", "SUSPEND#"],
        T=["VCORE", 2, "VCCIO", 2, "VPHY", "VPLL"], B=["GND"])],
    "74CBTLV3245APWRQ1": [dict(L=sum(([f"A{k}", 1] for k in range(1, 9)), []) + [1, "~{OE}"],
                                   R=sum(([f"B{k}", 1] for k in range(1, 9)), []) + [1, "NC"], T=["VCC"], B=["GND"])],
    "93LC56BT-I_OT": [dict(L=[5, "CS", 5, "CLK", 1, "DI"], R=[5, "DO"], T=["VCC"], B=["VSS"])],
    "TLV3011BQDBVRQ1": [dict(L=["IN+", 2, "IN-", 1, "REF"], R=["OUT"], T=["V+"], B=["V-"])],
    "TPS3703A4330DSERQ1": [dict(L=["SENSE", 1, "~{MR}", 5, "CT"], R=["~{RESET}"], T=["VDD"], B=["GND"])],
    "MT25QL01GBBB8ESF-0AAT": [dict(L=["C", "S#", "DQ0", 1, "RESET#"], R=["DQ1", 5, "W#/DQ2", 5, "DQ3/HOLD#", 1, "DNU"],
                                       T=["VCC"], B=["VSS"])],
    "TPS22941DCKR": [dict(L=["VIN", 2, "~{ON}"], R=["VOUT", 2, "~{OC}"], B=["GND"])],
    "LM66200DRLR": [dict(L=["VIN1", 2, "VIN2", 2, "ON"], R=["VOUT", 5, "ST"], B=["GND"])],
    # connectors: pins in number order down the side facing their circuits
    "M83513_13-D02NP": [dict(L=[str(k) for k in range(1, 26)])],
}


def _nat(s):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def _iface(net):
    """Interface a SoC signal belongs to (pins of one interface sit together on the bank symbol)."""
    if net is None:
        return "~"
    p = net.split("_")
    m = re.match(r"MSS_DDR_DQS?_?[PN]?(\d+)$", net)
    if m:       # DDR byte lanes: DQ0-7 with DQS0, ...
        k = int(m.group(1))
        return f"MSS_DDR_LANE{k // 8 if 'DQS' not in net else k}"
    if p[0] in ("MSS", "XCVR") and len(p) > 2:
        return "_".join(p[:3]) if p[1] == "DDR" and p[2].startswith(("DQ", "DQS")) else "_".join(p[:2])
    return p[0]


SOC_SYMBOLS = ("PolarFireSoC-FCVG484",)     # symbol names soc_style re-arranges (a plan adds more with SOC_STYLE)


def soc_style(groups, names=()):
    """The SoC symbol: supply units as generated (pin groups with their gaps); every I/O unit with its pins ordered by
    signal, one interface after the other with an empty row between interfaces, unused balls last. (Units, pins and
    balls unchanged.) names: more symbol names to treat so, besides SOC_SYMBOLS."""
    ids = {f"{K.LIB}:{n}" for n in tuple(SOC_SYMBOLS) + tuple(names)}
    recs = [r for g in groups for r in g.recs if r["sym"].lib_id in ids]
    if not recs:
        return
    base = recs[0]["sym"]
    nets = {}
    for r in recs:
        for k, v in r["nets"].items():
            nets[k] = v
    units = []
    for u in base.units:
        pins = base.unit_pins(u)
        if u <= 7:
            spec = {}
            for side, ang in (("L", 0), ("R", 180)):
                lst = sorted(((p[4], n) for n, p in pins.items() if p[5] == ang), reverse=True)
                out, prev = [], None
                for y, n in lst:
                    if prev is not None and prev - y > 2.6:
                        out.append(int(round((prev - y) / 2.54)) - 1)
                    out.append(n)
                    prev = y
                spec[side] = out
            units.append(spec)
            continue
        order = sorted(pins, key=lambda n: (nets.get(n) is None, _nat(_iface(nets.get(n))), _nat(nets.get(n) or pins[n][0])))
        groups_ = []
        for n in order:
            k = _iface(nets.get(n))
            if groups_ and groups_[-1][0] == k:
                groups_[-1][1].append(n)
            else:
                groups_.append([k, [n]])
        total = len(order) + len(groups_)
        L, R_, acc = [], [], 0
        for k, lst in groups_:
            tgt = L if acc + len(lst) / 2 <= total / 2 or not L else R_
            if tgt and tgt[-1] != 1:
                tgt.append(1)
            tgt.extend(lst)
            acc += len(lst) + 1
        units.append(dict(L=L, R=R_))
    sym = R.gsym(base, units)
    for r in recs:
        r["sym"] = sym


def apply(groups, extra=None, soc_names=(), warn=print):
    """Replace the symbols of the records whose generated symbol has a style (one new symbol per lib_id). extra: the
    unit's own styles, added to STYLES or replacing an entry; a unit's entry is keyed by the generated symbol's name
    (the sanitised MPN) or by the bdgen part key, which survives an MPN change. A unit entry that matches no drawn
    part is reported through warn: a renamed MPN otherwise drops its style without a word and the page overflows."""
    soc_style(groups, soc_names)
    extra = dict(extra or {})
    table = dict(STYLES)
    table.update(extra)
    table = {f"{K.LIB}:{name}": spec for name, spec in table.items()}
    made, hit = {}, set()
    for g in groups:
        for r in g.recs:
            lid = r["sym"].lib_id
            name = lid.split(":", 1)[-1]
            spec = table.get(lid)
            if spec is not None:
                hit.add(name)
            elif lid.startswith(K.LIB + ":") and r.get("key") in extra:
                spec = extra[r["key"]]
                hit.add(r["key"])
            if spec is not None:
                if lid not in made:
                    made[lid] = R.gsym(r["sym"], spec)
                r["sym"] = made[lid]
    unused = sorted(k for k in extra if k not in hit)
    if unused and warn:
        warn("styles: unit entries that match no drawn part (renamed MPN or part key?): %s" % ", ".join(unused))
    return made
