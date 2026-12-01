"""tools/freeroute.py environment options (review KAKI-425): booleans parsed properly (bool("0") is True), extra
Freerouting arguments split into words, and the via-in-pad DSN edit. pcbnew is stubbed: no KiCad needed."""
import importlib.util
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def fr(monkeypatch):
    monkeypatch.setitem(sys.modules, "pcbnew", types.ModuleType("pcbnew"))
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location("freeroute_under_test", ROOT / "tools" / "freeroute.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("value,expected", [("", False), ("0", False), ("false", False), ("No", False), ("off", False),
                                            ("1", True), ("true", True), ("YES", True), ("on", True)])
def test_env_flag(fr, monkeypatch, value, expected):
    monkeypatch.setenv("BDGEN_FREEROUTING_VIA_IN_PAD", value)
    assert fr.env_flag("BDGEN_FREEROUTING_VIA_IN_PAD") is expected


def test_env_flag_refuses_nonsense(fr, monkeypatch):
    monkeypatch.setenv("BDGEN_FREEROUTING_VIA_IN_PAD", "maybe")
    with pytest.raises(SystemExit):
        fr.env_flag("BDGEN_FREEROUTING_VIA_IN_PAD")


def test_extra_args(fr, monkeypatch):
    monkeypatch.setenv("BDGEN_FREEROUTING_ARGS", "  --router.fanout.enabled=false   --gui.enabled=false ")
    assert fr.extra_args() == ["--router.fanout.enabled=false", "--gui.enabled=false"]
    monkeypatch.delenv("BDGEN_FREEROUTING_ARGS")
    assert fr.extra_args() == []


def test_via_in_pad_sets_attach_and_control(fr, tmp_path):
    dsn = tmp_path / "b.dsn"
    dsn.write_text('(pcb b\n  (structure\n    (via "Via[0-5]_600:300_um")\n  )\n  (library\n'
                   '    (padstack "Via[0-5]_600:300_um"\n      (shape (circle F.Cu 600))\n      (attach off)\n    )\n'
                   '  )\n)\n', encoding="utf-8")
    assert fr.via_in_pad(str(dsn)) == 1
    text = dsn.read_text(encoding="utf-8")
    assert "(attach on)" in text and "(attach off)" not in text
    assert "(control (via_at_smd on))" in text
