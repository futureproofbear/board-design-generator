"""Run SPICE simulators headless and read their results.

LTspice (Analog Devices, Windows and macOS) runs in batch mode with ``-b``; ``-ascii`` makes the .raw file
text, which needs no binary format knowledge, but binary .raw files are read too. ngspice runs with ``-b``
when an ngspice executable is on the path (KiCad ships only the shared library).

Traps this module handles (knowledge/power_simulation.md):
- A SPICE netlist's first line is its title. A netlist that starts with ``.include`` silently loses it.
  ``write_netlist`` always writes a title line.
- LTspice writes its .log as UTF-16 on some versions and UTF-8 on others; ``read_log`` takes either.
- A first-run LTspice dialog (usage-data consent) blocks batch mode with no output; ``run_ltspice`` times
  out with a message that names it instead of hanging.
"""
from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import time

import numpy as np

from bdgen.sim.waveforms import Waveforms


class SimulatorNotFound(RuntimeError):
    pass


class SimulationError(RuntimeError):
    pass


_LTSPICE_CANDIDATES = [
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "ADI", "LTspice", "LTspice.exe"),
    r"C:\Program Files\ADI\LTspice\LTspice.exe",
    r"C:\Program Files\LTC\LTspiceXVII\XVIIx64.exe",
    "/Applications/LTspice.app/Contents/MacOS/LTspice",
]


def find_ltspice() -> str:
    env = os.environ.get("LTSPICE")
    if env and os.path.isfile(env):
        return env
    for c in _LTSPICE_CANDIDATES:
        if c and os.path.isfile(c):
            return c
    found = shutil.which("LTspice") or shutil.which("ltspice")
    if found:
        return found
    raise SimulatorNotFound("LTspice not found: install it (Windows: winget install AnalogDevices.LTspice) or "
                            "set LTSPICE to the executable")


def ltspice_lib_dir() -> str:
    """The per-user LTspice model library (lib/sub holds .sub/.lib model files)."""
    if sys.platform == "win32":
        return os.path.join(os.environ.get("LOCALAPPDATA", ""), "LTspice", "lib")
    return os.path.expanduser("~/Library/Application Support/LTspice/lib")


def write_netlist(path: str, title: str, body: str) -> str:
    """Write a netlist with a title line first (SPICE ignores line 1 as the title) and a final .end."""
    text = "* " + title.strip().replace("\n", " ") + "\n" + body.rstrip() + "\n"
    if not text.rstrip().lower().endswith(".end"):
        text += ".end\n"
    with open(path, "w", encoding="ascii", errors="strict", newline="\n") as fh:
        fh.write(text)
    return path


def read_log(path: str) -> str:
    data = open(path, "rb").read()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff") or (len(data) > 1 and data[1:2] == b"\x00"):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8", errors="replace")


def _digest(path: str) -> str:
    import hashlib
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def run_ltspice(cir: str, timeout: float = 3600.0, ascii: bool = True, read: bool = True,
                reuse: bool = False) -> dict:
    """Run ``cir`` in LTspice batch mode. Returns {raw, log, waveforms, elapsed, reused}; raises
    SimulationError with the tail of the log when the run fails or writes no data. ``read=False``: a
    measurement-only run (.meas in .op or .ac): no waveforms are read and no data file is required.
    ``reuse=True``: if the netlist is byte-identical to the one that produced the existing results (recorded in
    ``<cir>.sha256``), read those instead of running again (models changed on disk are not detected)."""
    cir = os.path.abspath(cir)
    base = os.path.splitext(cir)[0]
    stamp = base + ".sha256"
    if reuse and read and os.path.exists(stamp) and os.path.exists(base + ".raw") \
            and open(stamp).read().strip() == _digest(cir):
        log = read_log(base + ".log") if os.path.exists(base + ".log") else ""
        return {"raw": base + ".raw", "log": log, "waveforms": read_raw(base + ".raw"), "elapsed": 0.0,
                "reused": True}
    exe = find_ltspice()
    if os.path.exists(stamp):
        os.remove(stamp)
    for ext in (".raw", ".log"):
        if os.path.exists(base + ext):
            os.remove(base + ext)
    args = [exe, "-b"] + (["-ascii"] if ascii else []) + [cir]
    t0 = time.time()
    try:
        p = subprocess.run(args, timeout=timeout, capture_output=True)
    except subprocess.TimeoutExpired:
        raise SimulationError("LTspice did not finish in %.0f s. If it is a first run, open LTspice once and answer "
                              "its dialogs (or set CaptureAnalytics in LTspice.ini): batch mode waits on them."
                              % timeout)
    elapsed = time.time() - t0
    log = read_log(base + ".log") if os.path.exists(base + ".log") else ""
    raw = base + ".raw"
    if p.returncode or (read and (not os.path.exists(raw) or os.path.getsize(raw) < 200)):
        raise SimulationError("LTspice run of %s failed (exit %s):\n%s" % (cir, p.returncode, log[-3000:]))
    with open(stamp, "w") as fh:
        fh.write(_digest(cir))
    return {"raw": raw, "log": log, "waveforms": read_raw(raw) if read else None, "elapsed": elapsed,
            "reused": False}


def find_ngspice() -> str:
    exe = os.environ.get("NGSPICE") or shutil.which("ngspice") or shutil.which("ngspice_con")
    if not exe:
        raise SimulatorNotFound("ngspice executable not found (KiCad ships only the library): install ngspice "
                                "or set NGSPICE")
    return exe


def run_ngspice(cir: str, timeout: float = 3600.0) -> dict:
    """Run ``cir`` in ngspice batch mode, writing ``<cir>.raw``. Encrypted vendor models do not run here."""
    exe = find_ngspice()
    cir = os.path.abspath(cir)
    base = os.path.splitext(cir)[0]
    t0 = time.time()
    p = subprocess.run([exe, "-b", "-r", base + ".raw", "-o", base + ".log", cir], timeout=timeout,
                       capture_output=True)
    log = read_log(base + ".log") if os.path.exists(base + ".log") else p.stdout.decode(errors="replace")
    if p.returncode or not os.path.exists(base + ".raw"):
        raise SimulationError("ngspice run of %s failed:\n%s" % (cir, log[-3000:]))
    return {"raw": base + ".raw", "log": log, "waveforms": read_raw(base + ".raw"), "elapsed": time.time() - t0}


def read_raw(path: str) -> Waveforms:
    """Read a SPICE .raw file (LTspice or ngspice; ASCII or binary; real data) into Waveforms."""
    data = open(path, "rb").read()
    utf16 = len(data) > 1 and data[1:2] == b"\x00"
    enc = "utf-16-le" if utf16 else "latin-1"
    marker_b = "Binary:\n".encode(enc)
    marker_a = "Values:\n".encode(enc)
    ib, ia = data.find(marker_b), data.find(marker_a)
    if ib < 0 and ia < 0:
        marker_b, marker_a = "Binary:\r\n".encode(enc), "Values:\r\n".encode(enc)
        ib, ia = data.find(marker_b), data.find(marker_a)
    binary = ib >= 0 and (ia < 0 or ib < ia)
    head_end = ib if binary else ia
    header = data[:head_end].decode(enc, errors="replace").replace("\r", "")
    lines = header.split("\n")
    flags, npoints, names = "", 0, []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("Flags:"):
            flags = ln.split(":", 1)[1].strip().lower()
        elif ln.startswith("No. Points:"):
            npoints = int(ln.split(":", 1)[1])
        elif ln.startswith("Variables:"):
            i += 1
            while i < len(lines) and lines[i].strip() and not lines[i].endswith(":"):
                parts = lines[i].split()
                names.append(parts[1])
                i += 1
            continue
        i += 1
    if "complex" in flags:
        raise SimulationError("complex (AC) .raw data is not supported yet: %s" % path)
    n = len(names)
    if binary:
        body = data[ib + len(marker_b):]
        double_all = "double" in flags
        if double_all:
            arr = np.frombuffer(body[: npoints * n * 8], dtype="<f8").reshape(npoints, n)
        else:
            rec = struct.Struct("<d" + "f" * (n - 1))
            arr = np.array([rec.unpack_from(body, k * rec.size) for k in range(npoints)])
        # LTspice compresses time with a sign flag on some points
        arr = arr.copy()
        arr[:, 0] = np.abs(arr[:, 0])
    else:
        text = data[ia + len(marker_a):].decode(enc, errors="replace").split()
        vals, k = [], 0
        while k < len(text):
            # each point: index, then n values
            row = text[k + 1:k + 1 + n]
            if len(row) < n:
                break
            vals.append([float(v.split(",")[0]) for v in row])
            k += n + 1
        arr = np.array(vals)
    return Waveforms({nm: arr[:, j] for j, nm in enumerate(names)})
