"""Waveforms read from a simulation, with the measurements power-electronics checks need."""
from __future__ import annotations

import numpy as np

# numpy 2.0 renamed trapz to trapezoid; take whichever this numpy has
_trapezoid = getattr(np, "trapezoid", None) or np.trapz


class Waveforms(dict):
    """{trace name: numpy array}; the independent variable is 'time' (transient) or the first trace.

    Trace names are matched case-insensitively (LTspice writes V(sa) for a node written SA)."""

    def _key(self, name: str) -> str:
        if name in self:
            return name
        low = {k.lower(): k for k in self}
        if name.lower() in low:
            return low[name.lower()]
        raise KeyError("no trace %r (have %s)" % (name, ", ".join(sorted(self)[:12])))

    def trace(self, name: str) -> np.ndarray:
        return dict.__getitem__(self, self._key(name))

    @property
    def t(self) -> np.ndarray:
        return self.trace("time")

    @property
    def t_end(self) -> float:
        return float(self.t[-1])

    def window(self, name: str, t0: float, t1: float) -> np.ndarray:
        t = self.t
        return self.trace(name)[(t >= t0) & (t <= t1)]

    def mean(self, name: str, t0: float, t1: float) -> float:
        """Time-weighted mean over [t0, t1] (variable time steps make a plain mean wrong)."""
        t, y = self.t, self.trace(name)
        m = (t >= t0) & (t <= t1)
        if m.sum() < 2:
            return float(np.interp((t0 + t1) / 2, t, y))
        return float(_trapezoid(y[m], t[m]) / (t[m][-1] - t[m][0]))

    def last(self, name: str, span: float) -> float:
        """Time-weighted mean over the final ``span`` seconds."""
        return self.mean(name, self.t_end - span, self.t_end)

    def peak(self, name: str, t0: float = 0.0, t1: float = None) -> float:
        w = self.window(name, t0, self.t_end if t1 is None else t1)
        return float(np.max(np.abs(w)))

    def settle_time(self, name: str, target: float, tol: float, after: float = 0.0, until: float = None,
                    smooth: float = 0.0) -> float:
        """Time in [after, until] at which ``name`` enters target +- tol and stays there to ``until`` (None if it
        never does). Bound ``until`` before the next disturbance. ``smooth`` (s): moving-average window that
        removes switching ripple first (edge samples are held, not zero-padded)."""
        t, y = self.t, self.trace(name)
        if smooth > 0:
            tu = np.arange(t[0], t[-1], smooth / 20)
            yu = np.interp(tu, t, y)
            k = max(1, int(round(smooth / (tu[1] - tu[0]))))
            yp = np.pad(yu, (k // 2, k - 1 - k // 2), mode="edge")
            y = np.convolve(yp, np.ones(k) / k, mode="valid")
            t = tu
        # the smoothing window must not reach past ``until`` into the next disturbance
        end = self.t_end if until is None else until - (smooth if smooth > 0 else 0.0)
        m = (t >= after) & (t <= end)
        t, y = t[m], y[m]
        out = np.abs(y - target) > tol
        if not out.any():
            return float(after)
        last_out = np.nonzero(out)[0][-1]
        if last_out == len(t) - 1:
            return None
        return float(t[last_out + 1])
