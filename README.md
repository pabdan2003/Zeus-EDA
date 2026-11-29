<p align="center">
  <img src="docs/img/moon-eda-banner.png" alt="Moon EDA — Electronic Design Automation. Schematics, simulation, and PCB layout." width="100%">
  <br>
  <a href="https://github.com/pabdan2003/Moon-EDA/releases/tag/v0.1.0"><img src="https://img.shields.io/badge/pre--release-v0.1.0-8174bd?style=flat-square&labelColor=211c38" alt="Pre-release v0.1.0"></a>
  <a href="https://github.com/pabdan2003/Moon-EDA/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/pabdan2003/Moon-EDA/ci.yml?branch=main&style=flat-square&label=tests&labelColor=211c38&color=8174bd" alt="Test status"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-d6c8ff?style=flat-square&labelColor=211c38" alt="MIT License"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.10%2B-d6c8ff?style=flat-square&logo=python&logoColor=d6c8ff&labelColor=211c38" alt="Python 3.10+"></a>
</p>

# Moon EDA

Moon is an open-source **EDA (electronic design automation)** application for drawing schematics, simulating analog, digital, and mixed-signal circuits, and laying out PCBs.

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#features">Features</a> ·
  <a href="#downloads">Downloads</a> ·
  <a href="docs/README.es.md">Documentación en español</a>
</p>

The schematic editor integrates a multimeter, two-channel oscilloscope, and function generator. Moon uses Python and PyQt6, with a custom modified nodal analysis (MNA) engine for DC, AC, and transient simulation.

![Main interface](docs/img/screenshot-main.png)

---

## Features

### Simulation engine

- **DC analysis** — linear and nonlinear (Newton–Raphson), with source stepping for circuits containing diodes, LEDs, BJTs, MOSFETs, and op-amps.
- **AC analysis** — frequency sweeps with cached LU factorization at each frequency point.
- **Transient analysis** — adaptive time steps with LTE error control for linear and nonlinear analog circuits.
- **Digital engine** — event-driven binary simulation with propagation delays.
- **Mixed signal** — internal bridges couple shared analog and digital nodes during co-simulation.

### Components available from the editor

| Category | Components |
|---|---|
| Passive | Resistor, potentiometer, capacitor, inductor, generic impedance |
| Sources | DC voltage, AC voltage, current, function generator |
| Semiconductors | Diode, LED (color-specific Vf), NPN/PNP BJT, N/P MOSFET, ideal op-amp, dual TL082 |
| Converters | Ideal transformer, diode bridge rectifier |
| Digital | AND, OR, NOT, NAND, NOR, XOR, DFF, JKFF, TFF, SRFF, binary counter, 2:1 MUX, NE555, logic state and clock |
| Mixed signal | Automatic internal CMOS-level bridges; ADC/DAC are not canvas components |

The engine API additionally exposes digital models such as XNOR, buffers,
registers, memories and standalone A/D bridge classes. They are not all wired
into the schematic editor.

### Virtual instruments

- **Multimeter** — DC/AC voltage, current and resistance readings between two schematic pins.
- **Oscilloscope** — two differential channels with configurable time base and vertical scale; it can also read the optional serial hardware stream.
- **Function generator** — sine, square and triangle waveforms with amplitude, frequency and offset controls.

### PCB layout

Generate a board from the schematic, assign footprints, route tracks and vias,
and check clearances and unconnected nets with DRC.

### Additional tools

- **Digital circuit analyzer** — truth tables, SOP/POS minimization and automatic construction of a gate circuit.
- **Resistor calculator** — color code ↔ value conversion and E12/E24/E96 series.
- **Power triangle** — P, Q, S, and power factor for AC analysis.
- **SPICE interchange** — import and export R, C, L, independent sources and
  diodes in `.cir`, `.net` or `.sp` files. Imported node names are preserved;
  subcircuits, models and expressions are intentionally left untouched.
- **Themes** — support for customizable JSON themes. See [`themes/README.md`](themes/README.md) to create your own.

---

## 📦 Installation

**Source build requirements.** Python 3.10 or later and Cargo with Rust 1.85 or later on Windows, Linux, or macOS.

```bash
git clone https://github.com/pabdan2003/Moon-EDA.git
cd Moon-EDA
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux/macOS
source .venv/bin/activate
pip install -r requirements.txt
python scripts/build_native.py
python main.py
```

### Touchscreen in Kubuntu

Turn on **View → Touch Mode** for a bottom toolbar with larger controls and a
collapsible inspector. Moon remembers the preference.

- Tap to select, place components, or mark wire and track points. In **Select**
  mode, drag to move an item and double-tap it for its usual action.
- Pinch to zoom and drag with two fingers to pan. Use **Pan** and **Zoom − / +**
  if the system delivers touch as mouse input.
- Choose **Select** to cancel an in-progress wire or track. On the PCB, tap a
  pad and a track point, then choose **Edit → Place Via** to continue on the
  opposite layer.
- Open **Inspector** to see properties, layers, or simulation results.

### macOS application

To create the distributable macOS application, install the optional build
tool and run:

```bash
python -m pip install ".[build]"
sh scripts/build_macos.sh
```

This produces `dist/Moon.app` and `dist/Moon-<version>-macOS.dmg`. The DMG
includes an **Applications** shortcut. Drag
**Moon.app** onto it to install. For each new release, build it with an
increased `version` in `pyproject.toml`; replacing the existing app in
Applications updates it in place, without duplicating the application. User
preferences and custom themes remain in `~/.moon`.

When the Xcode asset compiler is available, the build includes the layered
macOS icon in `assets/MoonAppIcon.icon`. Builds with Command Line Tools alone
use the static icon. Pass `--app-only` to build the app without creating a DMG.

Before distributing outside a small trusted group, sign and notarize the app
with an Apple Developer certificate; otherwise macOS will show a security
warning on first launch.

### Windows installer (testing)

On Windows x64, install [Inno Setup](https://jrsoftware.org/isinfo.php) and the
optional build tool, then run PowerShell:

```powershell
py -m pip install ".[build]"
.\scripts\build_windows.ps1
```

This produces `dist\Moon-<version>-Windows-x64-Setup.exe` with Start menu and
optional desktop shortcuts.

## Downloads

[Pre-release v0.1.0](https://github.com/pabdan2003/Moon-EDA/releases/tag/v0.1.0) includes builds for the platforms below.
The published binaries still use the former **Kirho** name.

| Platform | Architecture | Download |
| --- | --- | --- |
| macOS | Apple Silicon | [Disk image (.dmg)](https://github.com/pabdan2003/Moon-EDA/releases/download/v0.1.0/Kirho-0.1.0-macOS.dmg) |
| Windows | x64 | [Installer (.exe)](https://github.com/pabdan2003/Moon-EDA/releases/download/v0.1.0/Kirho-0.1.0-Windows-x64-Setup.exe) · [Portable (.zip)](https://github.com/pabdan2003/Moon-EDA/releases/download/v0.1.0/Kirho-0.1.0-Windows-x64-portable.zip) |
| Linux (Debian / Ubuntu / Kubuntu) | amd64 | [Debian package (.deb)](https://github.com/pabdan2003/Moon-EDA/releases/download/v0.1.0/Kirho-0.1.0-Linux-amd64.deb) |
| Linux (Debian / Ubuntu / Kubuntu) | arm64 | [Debian package (.deb)](https://github.com/pabdan2003/Moon-EDA/releases/download/v0.1.0/Kirho-0.1.0-Linux-arm64.deb) |

On macOS, open the disk image and drag the included app to **Applications**.

---

## Quick start

1. Start Moon with `python main.py`.
2. Choose a category and component, then click the canvas to place it.
3. Connect pins by clicking one pin and then another.
4. Double-click a component to edit its value.
5. Click **▶ SIMULATE**; Moon automatically detects DC, AC, digital, or mixed-signal mode.

## 🧪 Examples

Open any project in [`examples/`](examples/) with **File → Open**. They are
small, working circuits intended both for learning the editor and checking
that a release still behaves correctly.

| Area | Projects |
| --- | --- |
| Analog | LED DC, LED dimmer, BJT fixed bias, active filters, transformer, power factor |
| Digital | Logic gates, binary counter, MUX with clock, 555 astable |
| Editor and instruments | DC multimeter, sheets with net labels, reusable subcircuit |

| LED DC simulation | BJT DC operating point |
| --- | --- |
| ![LED DC simulation](docs/img/examples/led-dc-simulation.png) | ![BJT DC operating point](docs/img/examples/bjt-bias-dc.png) |

| Digital logic | Low-pass Bode plot |
| --- | --- |
| ![Digital logic simulation](docs/img/examples/digital-logic-simulation.png) | ![Low-pass Bode plot](docs/img/examples/bode-low-pass.png) |

### Power factor correction

<p align="center">
  <img src="docs/img/examples/power-factor.png" width="820" alt="Power factor correction">
</p>

### Minimal example (engine from Python)

```python
from moon.engine import Resistor, VoltageSource, MNASolver

solver = MNASolver()
circuit = [
    VoltageSource("V1", "in", "0", 10.0),
    Resistor("R1", "in", "out", 1000.0),
    Resistor("R2", "out", "0", 1000.0),
]
result = solver.solve_dc(circuit)
print(result["voltages"]["out"])  # 5.0 V
```

---

## 🗂️ Project structure

```
Moon-EDA/
├── main.py                  # Entrypoint (opens the main window)
├── moon/                  # Main package
│   ├── circuit_analyzer.py  # Simulation-mode classification and mixed-boundary detection
│   ├── spice.py             # Basic SPICE import/export
│   ├── theme_manager.py     # Theme loading and persistence
│   ├── engine/
│   │   ├── mna.py           # MNA solver (DC, AC, transient)
│   │   ├── components.py    # Analog component models
│   │   ├── digital_engine.py# Event-driven digital simulator
│   │   ├── bridges.py       # Analog ↔ digital converters
│   │   └── mixed_signal.py  # Mixed-signal simulation coordinator
│   └── ui/
│       ├── scene.py         # QGraphics scene and netlist construction
│       ├── items/           # ComponentItem, WireItem
│       ├── dialogs/         # Instruments and configuration dialogs
│       └── style.py         # Theme, fonts, and visual constants
├── themes/                  # JSON themes (data)
├── examples/                 # Ready-to-open .csin circuits
├── firmware/                # Protocol and firmware examples for a physical probe
├── docs/external-libraries.md # Optional backend installation
└── tests/                   # pytest suite (engine, editor, SPICE, and project I/O)
```

---

## ✅ Testing

```bash
pip install -r requirements-dev.txt
python scripts/build_native.py
pytest -v
```

Pushes to `main` and pull requests run the suite on Python 3.10, 3.11 and 3.12 through GitHub Actions (see `.github/workflows/ci.yml`).

---

## 🛣️ Roadmap

See the [changelog](CHANGELOG.md) for changes in the working version.

- [x] Migrate tests to `pytest` + GitHub Actions CI.
- [x] Bode plots (magnitude and phase) for the existing AC analysis.
- [ ] FFT in the oscilloscope.
- [x] Basic SPICE netlist import/export (R, C, L, V, I, D).
- [x] Reusable subcircuits (selection encapsulation).
- [x] Undo changes using snapshots.
- [x] Redo, duplicate, alignment/distribution, grid snap, and manual wire corners.
- [ ] Optional migration from snapshots to `QUndoStack`.
- [ ] Persistent probes on the schematic.

To save a reusable block, select its components and click **＋ Create Subckt**.
Nets shared with components outside the selection become bidirectional pins.
Include connected input/output Net Labels to name pins and set their directions.
Ground stays global. With no selection, the action packages the whole sheet
using its Net Labels. Place the saved block from **⊞ Subcircuits**.

---

## 🤝 Contributing

Contributions are welcome. Before opening a pull request:

1. Read [`docs/architecture.md`](docs/architecture.md) to understand the separation between engines and global conventions (signs, units, node names).
2. Run the existing tests and add the ones relevant to your change.
3. For engine changes, include a validation case against a known analytical solution.
4. For visual changes, attach before-and-after screenshots.

Quick package maps:

- [`moon/engine/README.md`](moon/engine/README.md) — purpose of each engine file.
- [`moon/ui/README.md`](moon/ui/README.md) — purpose of each UI file.
- [`themes/README.md`](themes/README.md) — JSON theme format and how to create one.
- [`firmware/README.md`](firmware/README.md) — binary protocol for the physical oscilloscope probe.

---

## 📄 License

Distributed under the [MIT License](LICENSE).
