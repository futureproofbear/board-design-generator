"""tools/icd_check.py on small synthetic interface tables."""
import subprocess
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import icd_check as ic  # noqa: E402

SYSTEM_MD = """# System ICD

## 1. Other things

| Pin | Signal | CTRL | PWR | SENS | Level | Owner |
|---|---|---|---|---|---|---|
| J1.99 | DECOY | O | - | - | 3.3 V CMOS | CTRL |

## 3. Bus header

### 3.1 Pin table

| Pin | Header default | Signal | CTRL | PWR | SENS | Level | Safe state | Owner |
|---|---|---|---|---|---|---|---|---|
| J1.1 | P1.0 | **MOTOR_EN** | O (fabric) | - | I | 3.3 V CMOS | low: off | CTRL |
| J1.2 | P1.1 | SENS_DATA | I | - | O (tri-state) | 3.3 V CMOS | high impedance | SENS |
| J1.3 | TXD_RADIO | THR_FIRE_EN | - | O (main), I (add-on) | - | 3.3 V CMOS | low: fire off | PWR |
| J1.4 | RXD_RADIO | THR_REARM | - | O (main), I (add-on) | - | 3.3 V CMOS | low | PWR |
| J1.5 | -RESET | BUS_RST_N | OD (supervisor) | - | I | open drain | released | CTRL |
| J1.6 | USER0 | ABORT_N | OD | I | OD | 3.3 V open drain, bused | low: abort | shared |
| J1.7 | VBUS | +5V_MAIN | L | P (main) | - | 5 V, 3 A | off | PWR |
| J1.8 | GND | GND | G | G | G | ground | - | stack |
| J1.9 | USER1 | reserved | - | - | - | - | not connected | stack |
| J1.10 | USER2 | spare | - | - | - | - | not connected | stack |

## 4. Power
"""

# the control unit's table: clean except where a test patches it
CTRL_CSV = """header,pin,net,dir,level,note
J1,1,MOTOR_EN,out,3.3 V CMOS,pull-down = off
J1,2,SENS_DATA,in,3.3 V CMOS,
J1,3,,,,not connected on this unit
J1,4,,,,not connected on this unit
J1,5,BUS_RST_N,out,open drain,supervisor open-drain driver
J1,6,ABORT_N,io,open drain,driver and read-back
J1,7,+5V_IN,in,power,main feed
J1,8,GND,-,ground,
J1,9,,,,
J1,10,,,,
"""

PWR_MD = """# Power unit internal ICD

## 2.1 Stack lines

| Pins | Signal | main | add-on | Notes |
|---|---|---|---|---|
| J1.3 | THR_FIRE_EN | out (MCU pin) | in, 10 kΩ pull-down | key 2 |
| J1.4 | THR_REARM | out | in | high pulse |
| J1.6 | ABORT_N | through | in | stops thrust |
| J1.7 | +5V_MAIN_STK | out | through | 3 A trip |
| J1.8 | GND | ground | ground | |
"""

CONFIG = """
[design]
name = "test stack"

[check]
strip_suffixes = ["_STK"]

[aliases]
"+5V_MAIN" = ["+5V_IN"]

[[source]]
name = "system"
role = "system"
path = "system.md"
section = "3.1 Pin table"
[source.columns]
pin = "Pin"
signal = "Signal"
level = "Level"
owner = "Owner"
[source.unit_columns]
CTRL = "CTRL"
PWR = "PWR"
SENS = "SENS"

[[source]]
name = "ctrl table"
unit = "CTRL"
path = "ctrl.csv"
complete = true
[source.columns]
pin = ["header", "pin"]
signal = "net"
direction = "dir"
level = "level"

[[source]]
name = "pwr table"
unit = "PWR"
path = "pwr.md"
[source.columns]
pin = "Pins"
signal = "Signal"
direction = ["main", "add-on"]
"""


def make(tmp_path, ctrl=CTRL_CSV, system=SYSTEM_MD, pwr=PWR_MD, extra=""):
    (tmp_path / "system.md").write_text(system, encoding="utf-8")
    (tmp_path / "ctrl.csv").write_text(ctrl, encoding="utf-8")
    (tmp_path / "pwr.md").write_text(pwr, encoding="utf-8")
    cfg = tmp_path / "icd_check.toml"
    cfg.write_text(CONFIG + extra, encoding="utf-8")
    return cfg


def run(cfg, *args):
    return subprocess.run([sys.executable, "-I", str(TOOLS / "icd_check.py"), str(cfg), *args],
                          capture_output=True, text=True, encoding="utf-8")


def findings(cfg):
    import tomllib
    return ic.run_checks(tomllib.loads(cfg.read_text(encoding="utf-8")), cfg.parent)[0]


def checks_on(fs, pin):
    return {(f["check"], f["severity"]) for f in fs if f["pin"] == pin}


# ---------------------------------------------------------------- parsing

def test_pin_expansion():
    assert ic.expand_pins("H2.25/26") == (["H2.25", "H2.26"], None)
    assert ic.expand_pins("H2.1–4") == (["H2.1", "H2.2", "H2.3", "H2.4"], None)
    assert ic.expand_pins("H2.29, 30, 32") == (["H2.29", "H2.30", "H2.32"], None)
    assert ic.expand_pins("H1.26–H1.28, H1.30") == (["H1.26", "H1.27", "H1.28", "H1.30"], None)
    assert ic.expand_pins("H1.22, H1.23") == (["H1.22", "H1.23"], None)
    assert ic.expand_pins("H2.1 / H2.2") == (["H2.1", "H2.2"], None)
    assert ic.expand_pins("5", "J7") == (["J7.5"], None)
    assert ic.expand_pins("see note")[1] == "see note"


def test_direction_parsing():
    d = ic.dir_classes
    assert d("O (MB), I (EXP, EP)") == {"out", "in"}
    assert d("in, open drain") == {"in"}
    assert d("out, open drain") == {"od"}
    assert d("out, tri-state") == {"ts"}
    assert d("O tri-state (EXP)") == {"ts"}
    assert d("I + 100 kΩ pull-up") == {"in"}
    assert d("in, 2 × buffer, 10 kΩ pull-down each") == {"in"}
    assert d("in, bused open drain") == {"in"}
    assert d("OD (supervisor and SoC)") == {"od"}
    assert d("P (MB, class G)") == {"pwr"}
    assert d("L (always-on)") == {"load"}
    assert d("- (not fitted)") == {"none"}
    assert d("through") == {"none"}
    assert d("Bidir (MB)") == {"io"}


def test_signal_split_and_names():
    n = ic.Names({"check": {"strip_suffixes": ["_STK"]}, "aliases": {"+5V": ["+5V_BUS"]}})
    assert n.split("CAN_A_H / CAN_A_L", 2) == ["CAN_A_H", "CAN_A_L"]
    assert n.split("PPS_OUT1_P / _N", 2) == ["PPS_OUT1_P", "PPS_OUT1_N"]
    assert n.split("ARM_A, ARM_B", 2) == ["ARM_A", "ARM_B"]
    assert n.split("CAN A, CAN B", 4) == [None] * 4      # two names for four pins: ambiguous
    assert n.split("internal lines", 3) == [None] * 3    # a description, not a net
    assert n.split("INH4_N (the recorder)", 1) == ["INH4_N"]
    assert n.split("reserved (wide input)", 1) == ["UNUSED"]
    assert n.split("UVLO_OK_STK", 1) == ["UVLO_OK"]
    assert n.split("+5V_BUS", 1) == ["+5V"]
    assert n.is_safety("EP_FIRE_EN") and n.is_safety("KEY2") and n.is_safety("INH0_N")
    assert n.is_safety("ARM_A") and n.is_safety("INH_SEP1") and n.is_safety("PYRO3_EN")
    assert not n.is_safety("UHF_TXD") and not n.is_safety("ALARM_LED") and not n.is_safety("SPARE")


def test_section_scoping_skips_other_tables(tmp_path):
    cfg = make(tmp_path)
    fs = findings(cfg)
    assert not [f for f in fs if f["pin"] == "J1.99"]   # the table outside §3.1 is not read


# ---------------------------------------------------------------- checks

def test_clean_tables_pass(tmp_path):
    cfg = make(tmp_path)
    r = run(cfg)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "0 error(s)" in r.stdout


def test_uart_on_fire_enable_pin_is_caught(tmp_path):
    """A unit puts a radio UART on the header default radio pins, which the system ICD gives to a fire enable."""
    ctrl = CTRL_CSV.replace("J1,3,,,,not connected on this unit", "J1,3,RADIO_TXD,out,3.3 V CMOS,radio UART TX")
    ctrl = ctrl.replace("J1,4,,,,not connected on this unit", "J1,4,RADIO_RXD,in,3.3 V CMOS,radio UART RX")
    cfg = make(tmp_path, ctrl=ctrl)
    fs = findings(cfg)
    on3 = checks_on(fs, "J1.3")
    assert ("name", "error") in on3
    assert ("safety", "error") in on3
    assert ("driver", "error") in on3          # the UART idles high against the fire-enable driver
    assert ("foreign", "error") in on3
    on4 = checks_on(fs, "J1.4")
    assert ("safety", "error") in on4 and ("foreign", "error") in on4
    assert ("driver", "error") not in on4      # an input does not fight the driver
    r = run(cfg, "--md", str(tmp_path / "report.md"))
    assert r.returncode == 1
    md = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "THR_FIRE_EN" in md and "RADIO_TXD" in md and "ctrl.csv:4" in md


def test_alias_and_suffix_do_not_count_as_renames(tmp_path):
    fs = findings(make(tmp_path))
    assert ("name", "error") not in checks_on(fs, "J1.7")   # +5V_IN alias, +5V_MAIN_STK suffix
    cfg = make(tmp_path, ctrl=CTRL_CSV.replace("+5V_IN", "+5V_OTHER"))
    assert ("name", "error") in checks_on(findings(cfg), "J1.7")


def test_two_push_pull_drivers(tmp_path):
    ctrl = CTRL_CSV.replace("J1,2,SENS_DATA,in", "J1,2,SENS_DATA,out")
    fs = findings(make(tmp_path, ctrl=ctrl))
    on2 = checks_on(fs, "J1.2")
    assert ("driver", "error") in on2          # out against a tri-state driver
    assert ("direction", "error") in on2       # and the system ICD says CTRL receives


def test_open_drain_bus_with_several_drivers_is_fine(tmp_path):
    fs = findings(make(tmp_path))
    assert not checks_on(fs, "J1.6")
    assert not checks_on(fs, "J1.5")           # 'out' with an open-drain level counts as open drain


def test_safety_pin_reused_for_data_by_name_only(tmp_path):
    """Two safety lines on one pin are also an error, not only safety against data."""
    system = SYSTEM_MD.replace("| J1.10 | USER2 | spare | - | - | - |", "| J1.10 | USER2 | DEPLOY_ARM | O | - | I |")
    ctrl = CTRL_CSV.replace("J1,10,,,,", "J1,10,KEY2,out,3.3 V CMOS,")
    fs = findings(make(tmp_path, system=system, ctrl=ctrl))
    assert ("safety", "error") in checks_on(fs, "J1.10")


def test_unit_using_reserved_pin_warns(tmp_path):
    ctrl = CTRL_CSV.replace("J1,9,,,,", "J1,9,LED,out,3.3 V CMOS,status LED")
    fs = findings(make(tmp_path, ctrl=ctrl))
    assert ("foreign", "warning") in checks_on(fs, "J1.9")


def test_listener_on_another_units_pin_warns(tmp_path):
    ctrl = CTRL_CSV.replace("J1,4,,,,not connected on this unit", "J1,4,THR_REARM,in,3.3 V CMOS,monitor")
    fs = findings(make(tmp_path, ctrl=ctrl))
    assert checks_on(fs, "J1.4") == {("foreign", "warning")}


def test_level_mismatch(tmp_path):
    ctrl = CTRL_CSV.replace("J1,1,MOTOR_EN,out,3.3 V CMOS", "J1,1,MOTOR_EN,out,5 V CMOS")
    assert ("level", "error") in checks_on(findings(make(tmp_path, ctrl=ctrl)), "J1.1")
    ctrl = CTRL_CSV.replace("J1,1,MOTOR_EN,out,3.3 V CMOS", "J1,1,MOTOR_EN,out,LVDS")
    assert ("level", "warning") in checks_on(findings(make(tmp_path, ctrl=ctrl)), "J1.1")


def test_missing_and_unknown_pins(tmp_path):
    ctrl = CTRL_CSV.replace("J1,1,MOTOR_EN,out,3.3 V CMOS,pull-down = off\n", "") + "J1,40,EXTRA,out,3.3 V CMOS,\n"
    fs = findings(make(tmp_path, ctrl=ctrl))
    assert ("missing", "warning") in checks_on(fs, "J1.1")
    assert ("unknown", "warning") in checks_on(fs, "J1.40")


def test_waiver_needs_reason_and_downgrades(tmp_path):
    ctrl = CTRL_CSV.replace("J1,9,,,,", "J1,9,LED,out,3.3 V CMOS,")
    waiver = '\n[[waiver]]\npin = "J1.9"\ncheck = "foreign"\nreason = "ICD change agreed"\nref = "CR-7"\n'
    fs = findings(make(tmp_path, ctrl=ctrl, extra=waiver))
    assert ("foreign", "waived") in checks_on(fs, "J1.9")
    bad = make(tmp_path, ctrl=ctrl, extra='\n[[waiver]]\npin = "J1.9"\ncheck = "foreign"\n')
    assert run(bad).returncode != 0


def test_missing_section_is_a_config_error(tmp_path):
    cfg = make(tmp_path, system=SYSTEM_MD.replace("### 3.1 Pin table", "### 3.1 Pins"))
    r = run(cfg)
    assert r.returncode == 2 and "not found" in r.stderr
