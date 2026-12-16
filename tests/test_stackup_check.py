"""tools/stackup_check.py and Stackup.check(): mirror symmetry of copper weight and dielectrics."""
import importlib.util
from pathlib import Path

from bdgen.stackup import Layer, Stackup

spec = importlib.util.spec_from_file_location(
    "stackup_check", Path(__file__).resolve().parents[1] / "tools" / "stackup_check.py")
sc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sc)


def board(cu, di):
    names = ["F.Cu"] + ["In%d.Cu" % i for i in range(1, len(cu) - 1)] + ["B.Cu"]
    s = '(kicad_pcb (general (thickness 1.6)) (setup (stackup (layer "F.Mask" (type "Top (Solder) Mask") (thickness 0.01))'
    for i, n in enumerate(names):
        s += '(layer "%s" (type "copper") (thickness %s))' % (n, cu[i])
        if i < len(di):
            s += '(layer "dielectric %d" (type "%s") (thickness %s) (epsilon_r 4.2))' % (i + 1, di[i][1], di[i][0])
    return s + ')) (gr_text "x" (thickness 0.15)))'


DI = [(0.09, "prepreg"), (0.1, "core"), (0.2, "prepreg"), (0.1, "core"), (0.09, "prepreg")]


def test_symmetric_passes():
    assert sc.findings(*sc.read(board([.035, .035, .015, .015, .035, .035], DI))) == []


def test_centre_pair_copper_mismatch():
    assert sc.findings(*sc.read(board([.035, .035, .035, .015, .035, .035], DI))) == [
        "copper L3 35 um against L4 15 um"]


def test_dielectric_thickness_and_type():
    di = DI[:3] + [(0.15, "core"), (0.09, "core")]
    f = sc.findings(*sc.read(board([.035, .035, .015, .015, .035, .035], di)))
    assert f == ["dielectric L1-L2 and L5-L6: prepreg against core",
                 "dielectric L2-L3 and L4-L5: 0.100 mm against 0.150 mm"]


def test_no_stackup(tmp_path):
    assert sc.read("(kicad_pcb)") is None
    p = tmp_path / "b.kicad_pcb"
    p.write_text("(kicad_pcb)", encoding="utf-8")
    assert sc.main(["x", str(p)]) == 2


def test_design_model_reports_it():
    def stack(c3, c4):
        cu = [35, 35, c3, c4, 35, 35]
        return Stackup("t", [Layer("L%d" % (i + 1), "plane", copper_um=c, pour=("GND",),
                                   dielectric_mm=(DI + [(0, "")])[i][0]) for i, c in enumerate(cu)])
    assert not [x for x in stack(35, 35).check() if "symmetric" in x]
    assert [x for x in stack(35, 15).check() if "L3" in x and "L4" in x and "symmetric" in x]
