"""Logic-level compatibility.

Whether two chips can talk is not a question of "both are 3.3 V parts". It is a
question of whether the driver's guaranteed VOH clears the receiver's VIH, and
its VOL sits under the receiver's VIL, at the *worst-case* supply corner.

That distinction matters. The AD9747's data inputs are TTL-threshold -- VIH
2.0 V, VIL 0.8 V, fixed, not ratiometric to its DVDD33 supply. So "the DAC needs
3.3 V" is the wrong way to state the constraint. The right way is: a PolarFire
LVCMOS25 output guarantees only VDDI - 0.4 V, which at the 2.375 V minimum rail
is 1.975 V, and 1.975 V does not clear 2.0 V. It fails by 25 mV at the corner.

Tables below are from the PolarFire SoC datasheet DS00004248, "Single-Ended I/O
Standards" DC characteristics.
"""
from __future__ import annotations

from bdgen.model import IOStandard


#: io standard -> (vddi_min, vddi_nom, vddi_max, vol_max, voh_min)
#: expressed as absolutes where the datasheet gives absolutes, and as
#: callables of VDDI where it gives a ratio or an offset.
DRIVE = {
    IOStandard.LVCMOS33: (3.15, 3.30, 3.45, 0.40, lambda v: v - 0.40),
    IOStandard.LVCMOS25: (2.375, 2.50, 2.625, 0.40, lambda v: v - 0.40),
    IOStandard.LVCMOS18: (1.71, 1.80, 1.89, 0.45, lambda v: v - 0.45),
    IOStandard.LVCMOS15: (1.425, 1.50, 1.575, lambda v: 0.25 * v,
                          lambda v: 0.75 * v),
    IOStandard.LVCMOS12: (1.14, 1.20, 1.26, lambda v: 0.25 * v,
                          lambda v: 0.75 * v),
}

#: io standard -> (vil_max, vih_min) as seen by a PolarFire *input*
THRESHOLD = {
    IOStandard.LVCMOS33: (0.80, 2.00),
    IOStandard.LVCMOS25: (0.70, 1.70),
    IOStandard.LVCMOS18: (lambda v: 0.35 * v, lambda v: 0.65 * v),
    IOStandard.LVCMOS15: (lambda v: 0.35 * v, lambda v: 0.65 * v),
    IOStandard.LVCMOS12: (lambda v: 0.35 * v, lambda v: 0.65 * v),
}

#: io standard -> maximum voltage an input may legally see
INPUT_MAX = {
    IOStandard.LVCMOS33: 3.45,
    IOStandard.LVCMOS25: 2.625,
    IOStandard.LVCMOS18: 1.89,
    IOStandard.LVCMOS15: 1.575,
    IOStandard.LVCMOS12: 1.26,
}


def _v(x, vddi):
    return x(vddi) if callable(x) else x


def drive_levels(std: IOStandard, corner: str = "min") -> tuple:
    """``(vol_max, voh_min, vddi)`` for an I/O standard at a supply corner."""
    spec = DRIVE.get(std)
    if spec is None:
        return None, None, None
    vmin, vnom, vmax, vol, voh = spec
    vddi = {"min": vmin, "nom": vnom, "max": vmax}[corner]
    return _v(vol, vddi), _v(voh, vddi), vddi


def input_thresholds(std: IOStandard, corner: str = "nom") -> tuple:
    """``(vil_max, vih_min)`` for a PolarFire input at an I/O standard."""
    spec = THRESHOLD.get(std)
    if spec is None:
        return None, None
    vmin, vnom, vmax = DRIVE[std][:3]
    vddi = {"min": vmin, "nom": vnom, "max": vmax}[corner]
    return _v(spec[0], vddi), _v(spec[1], vddi)


def margin(std: IOStandard, vih_min: float, vil_max: float,
           corner: str = "min") -> dict:
    """Worst-case noise margin driving a receiver with the given thresholds.

    Positive margins mean the link is guaranteed by the datasheets; negative
    means it is not, however well it may happen to work on the bench.
    """
    vol, voh, vddi = drive_levels(std, corner)
    if voh is None:
        return {"known": False, "io_standard": std.value}
    return {
        "known": True,
        "io_standard": std.value,
        "corner": corner,
        "vddi": round(vddi, 4),
        "driver_voh_min": round(voh, 4),
        "driver_vol_max": round(vol, 4),
        "receiver_vih_min": vih_min,
        "receiver_vil_max": vil_max,
        "high_margin_v": round(voh - vih_min, 4),
        "low_margin_v": round(vil_max - vol, 4),
        "ok": (voh >= vih_min) and (vol <= vil_max),
    }


def overvoltage(std: IOStandard, applied: float) -> bool:
    """True when a driver would exceed what this input may legally see."""
    limit = INPUT_MAX.get(std)
    return limit is not None and applied > limit
