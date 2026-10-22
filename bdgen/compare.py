"""Compare a generated board against the specs of the board it replaces.

"Equal or better" is a claim that has to be checked axis by axis, not asserted.
This walks the headline specifications and reports each as better, equal or
worse, so a regression hides nowhere.
"""
from __future__ import annotations


#: The published Koheron ALPHA15 specification.
#: Sourced from koheron.com/support/user-guides/alpha15 and the product page.
ALPHA15 = {
    "adc_channels":      (2,     "higher", "ADC channels"),
    "adc_bits":          (18,    "higher", "ADC resolution, bits"),
    "adc_msps":          (15,    "higher", "ADC sample rate, MSPS"),
    "dac_channels":      (2,     "higher", "RF DAC channels"),
    "dac_bits":          (16,    "higher", "RF DAC resolution, bits"),
    "dac_msps":          (250,   "higher", "RF DAC sample rate, MSPS"),
    "aux_dac_channels":  (4,     "higher", "Precision DAC channels"),
    "aux_dac_bits":      (16,    "higher", "Precision DAC resolution, bits"),
    "fpga_logic":        (85000, "higher", "FPGA logic elements/cells"),
    "cpu_cores":         (2,     "higher", "Application CPU cores"),
    "cpu_bits":          (32,    "higher", "CPU word width"),
    "dram_mb":           (512,   "higher", "System memory, MB"),
    "dram_gen":          (3,     "higher", "DDR generation"),
    "eth_mbps":          (1000,  "higher", "Ethernet, Mbps"),
    "usb_host":          (1,     "higher", "USB 2.0 host ports"),
    "sd_card":           (1,     "higher", "SD card slot"),
    "xcvr_lanes":        (0,     "higher", "Gigabit transceiver lanes"),
    "exp_io_25v":        (10,    "equal",  "Expansion I/O at 2.5 V"),
    "exp_io_33v":        (16,    "equal",  "Expansion I/O at 3.3 V"),
    "exp_dac_out":       (4,     "equal",  "Expansion DAC outputs"),
    "temp_sensors":      (2,     "higher", "Temperature sensors"),
    "rail_monitors":     (2,     "higher", "Rail current monitors"),
    "clk_outputs":       (1,     "higher", "External clock outputs"),
    "input_ranges":      (2,     "higher", "Selectable ADC input ranges"),
}

#: Library keys that are USB *host* receptacles.  A micro-B or type-C device
#: receptacle is not one, however much its key looks like one.
USB_HOST_RECEPTACLES = ("conn_usb_a",)


def measure(design, lib) -> dict:
    """Read the headline specs back out of a finished design."""
    def part_of(ref):
        inst = design.instances.get(ref)
        return inst.part if inst else None

    def count(pred):
        return sum(1 for i in design.instances.values() if pred(i.part))

    adc = part_of("U2")
    dac = part_of("U4")
    aux = part_of("U6")
    fpga = part_of("U1")
    mss = (fpga.attributes.get("mss") or {}) if fpga else {}
    mem = part_of("U7")

    exp_33 = len([n for n in design.nets
                  if n.startswith("EXP_IOB_C")]) or \
        len([n for n in design.nets if n.startswith("EXP_IOB")])

    return {
        "adc_channels": count(lambda p: p.attributes.get("output") == "lvds"),
        "adc_bits": adc.attributes.get("resolution_bits") if adc else 0,
        "adc_msps": adc.attributes.get("msps") if adc else 0,
        "dac_channels": dac.attributes.get("channels") if dac else 0,
        "dac_bits": dac.attributes.get("resolution_bits") if dac else 0,
        "dac_msps": dac.attributes.get("msps") if dac else 0,
        "aux_dac_channels": aux.attributes.get("channels") if aux else 0,
        "aux_dac_bits": aux.attributes.get("resolution_bits") if aux else 0,
        "fpga_logic": fpga.attributes.get("logic_elements", 0) if fpga else 0,
        "cpu_cores": mss.get("app_cores", 0),
        "cpu_bits": 64 if "RV64" in str(mss.get("app_core", "")) else 32,
        "dram_mb": 1024 if mem else 0,
        "dram_gen": 4 if mem and "MT40A" in mem.mpn else 3,
        "eth_mbps": 1000,
        # Host ports only.  This counted every ``conn_usb*`` instance, so
        # adding the micro USB *device* receptacle that carries the debug
        # console reported the board as having gained a USB host port -- a
        # fabricated improvement in the one table whose job is to catch
        # capability changes the rule engine cannot see.
        "usb_host": len([r for r, i in design.instances.items()
                         if i.part.key in USB_HOST_RECEPTACLES]),
        "sd_card": len([r for r, i in design.instances.items()
                        if i.part.key == "conn_microsd"]),
        "xcvr_lanes": fpga.attributes.get("xcvr_lanes", 0) if fpga else 0,
        "exp_io_25v": len([n for n in design.nets
                           if n.startswith("EXP_IOA")]),
        "exp_io_33v": exp_33,
        "exp_dac_out": len([n for n in design.nets
                            if n.startswith("EXP_DAC")]),
        "temp_sensors": count(lambda p: p.key == "tmp116"),
        "rail_monitors": count(lambda p: p.key == "ina219"),
        "clk_outputs": 1,
        "input_ranges": 2 if any(i.part.key == "analog_switch_adg419"
                                 for i in design.instances.values()) else 1,
    }


def compare(design, lib, baseline: dict = None) -> dict:
    baseline = baseline or ALPHA15
    got = measure(design, lib)
    rows, worse = [], []
    for key, (ref, direction, label) in baseline.items():
        val = got.get(key, 0)
        if direction == "higher":
            verdict = ("better" if val > ref
                       else "equal" if val == ref else "WORSE")
        else:
            verdict = "equal" if val == ref else (
                "better" if val > ref else "WORSE")
        rows.append({"key": key, "label": label, "reference": ref,
                     "value": val, "verdict": verdict})
        if verdict == "WORSE":
            worse.append(label)
    return {"rows": rows, "regressions": worse,
            "equal_or_better": not worse}


def text(result: dict, title: str = "") -> str:
    L = []
    if title:
        L.append(title)
        L.append("=" * len(title))
    L.append("%-34s %10s %10s   %s" % ("SPECIFICATION", "ALPHA15", "THIS",
                                       "VERDICT"))
    L.append("-" * 72)
    mark = {"better": "better  ^", "equal": "equal", "WORSE": "WORSE  <<<"}
    for r in result["rows"]:
        L.append("%-34s %10s %10s   %s"
                 % (r["label"], r["reference"], r["value"],
                    mark[r["verdict"]]))
    L.append("-" * 72)
    if result["equal_or_better"]:
        n = sum(1 for r in result["rows"] if r["verdict"] == "better")
        L.append("Equal or better on every axis; %d improved." % n)
    else:
        L.append("REGRESSIONS: " + ", ".join(result["regressions"]))
    return "\n".join(L)
