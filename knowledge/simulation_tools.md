# Simulation tools that run from the command line (open source or free)

A toolchain proven on a private design (2026-11) on Windows, without admin rights or GUIs. A design records the
exact versions, URLs and sha256 in its own `sim/TOOLS.md`. Download each file into its own new empty folder, and
read untrusted files with `python -I`.

| need | tool | licence | notes |
|---|---|---|---|
| circuit simulation (SI, regulator loops, power transients) | **ngspice**: KiCad bundles `ngspice.dll`; drive it from Python with a small ctypes binding | open source | XSPICE `s_xfer` is not in KiCad's build: write compensator zeros as B-sources with current sensing. Vendor PSpice models need `set ngbehavior=ps` in a `.spiceinit`, plus a small load-time translator for `IF()`, `VSWITCH`, `TABLE` and `TC=` |
| vendor transient models | TI PSpice models (product pages) | free | some are encrypted and will not run in ngspice (on one board, an eFuse model); many LDO and supervisor models are plain text but behavioural (no control loop), so check what a model models before trusting a result |
| board thermal, modal and vibration | **Elmer FEM** (the official "nogui-nompi" Windows zip) with **Gmsh** (pip) | open source | a layered 3-D board model on a 0.5 mm grid runs in about a minute per case. Copper fill per cell comes from plotted Gerbers. In-plane conductivity of a partly filled copper layer is about 390 · f / (2 − f) W/m·K |
| modal (alternative) | CalculiX | open source | the project publishes source only; Windows binaries are third-party builds, so prefer Elmer's eigen solver |
| full-wave EM (via transitions, plane resonance, cross-checks) | **openEMS** + CSXCAD, with Antmicro's **gerber2ems** (board files to a simulation; it also needs **gerbv**) | open source | the Python wheels are built for newer Python versions; a portable interpreter from `uv` works, but remove any registry key it adds. gerber2ems packaging can miss `guidelines.yml`: copy it from the same source archive |
| S-parameters | **scikit-rf** | open source | |
| SerDes channels with equalisation | **PyBERT**, published on PyPI as `PipBERT` | open source | the PyPI name `PyBERT` is an unrelated package: install `PipBERT`. Runs headless (`pybert sim cfg.yaml`) with `QT_QPA_PLATFORM=offscreen`. Use a short venv path on Windows (260-character limit) |
| power-supply loops (vendor) | MPLAB Mindi (Microchip, SIMetrix/SIMPLIS); LTspice (Analog Devices) | free, not open | GUI tools. Use them when the vendor's model exists only in their format |

## Habits

- **Validate every model against its own datasheet first:** a start-up time, a threshold, a transient figure.
  Only then trust it on the board.
- **Calibrate when a parameter is unpublished.** For example, fit an averaged regulator model to the datasheet's
  load-step figure, and state that the result is calibrated, not measured.
- **Keep regenerable waveforms out of the repo**: scripts, decks, results summaries and plots in, raw waves out.
- **Report each analysis with "Result:" lines**, so stage gates can read them.
