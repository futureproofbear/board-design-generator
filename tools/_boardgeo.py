"""Helpers shared by the board-editing tools that need shapely inside KiCad's Python.

KiCad's bundled Python has pcbnew but not shapely, and it ignores PYTHONPATH. Install shapely for that Python's
version into a folder of your own and name it with --pylib DIR or the BDGEN_PYLIB environment variable:

    "<KiCad>/bin/python.exe" -m pip install --target C:/kpylib shapely

(If pip is missing in KiCad's Python, download the shapely and numpy wheels for its version and unzip them into
the folder.) use_pylib() puts that folder on sys.path before shapely is imported.
"""
import os
import sys


def use_pylib():
    d = None
    if "--pylib" in sys.argv:
        i = sys.argv.index("--pylib")
        d = sys.argv[i + 1]
        del sys.argv[i:i + 2]
    d = d or os.environ.get("BDGEN_PYLIB")
    if d:
        sys.path.insert(0, d)
    try:
        import shapely  # noqa: F401
    except ImportError:
        sys.exit("shapely is not importable in this Python: install it into a folder and pass --pylib DIR "
                 "(or set BDGEN_PYLIB); see tools/_boardgeo.py")


def signal_layers(b, spec=""):
    """Copper layers that carry tracks: the outer layers and every inner layer with at least one track, or the
    layers named in spec ("F.Cu,In2.Cu,B.Cu"). The others are planes: they clear round a new via when refilled, so
    their fills are not obstacles."""
    import pcbnew
    if spec:
        return [b.GetLayerID(n) for n in spec.split(",") if n]
    used = {t.GetLayer() for t in b.GetTracks() if t.Type() == pcbnew.PCB_TRACE_T}
    return [l for l in range(pcbnew.PCB_LAYER_ID_COUNT)
            if pcbnew.IsCopperLayer(l) and b.IsLayerEnabled(l) and (l in (pcbnew.F_Cu, pcbnew.B_Cu) or l in used)]


def poly(item, layer):
    """shapely polygon of a board item's copper on a layer (None if it has none there)"""
    import pcbnew
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    T, F = pcbnew.ToMM, pcbnew.FromMM
    ps = pcbnew.SHAPE_POLY_SET()
    item.TransformShapeToPolygon(ps, layer, 0, F(0.005), pcbnew.ERROR_INSIDE)
    out = []
    for i in range(ps.OutlineCount()):
        o = ps.Outline(i)
        pts = [(T(o.CPoint(j).x), T(o.CPoint(j).y)) for j in range(o.PointCount())]
        if len(pts) >= 3:
            out.append(Polygon(pts).buffer(0))
    return unary_union(out) if out else None


def save(b, src, out):
    """Save a board and copy the source board's .kicad_pro and .kicad_dru beside the output. pcbnew.SaveBoard
    writes the project file from the board as loaded; loaded without its .kicad_pro, that is KiCad's default
    rules, and every later DRC of the output then runs against rules nobody chose."""
    import os
    import shutil
    import pcbnew
    pcbnew.SaveBoard(out, b)
    for ext in (".kicad_pro", ".kicad_dru"):
        s, d = os.path.splitext(src)[0] + ext, os.path.splitext(out)[0] + ext
        if os.path.exists(s) and os.path.abspath(s) != os.path.abspath(d):
            shutil.copyfile(s, d)
