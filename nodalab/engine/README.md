# `nodalab.engine` — Quick map

Analog engine, digital engine, and mixed-signal coordinator. For the complete
architectural overview, see
[`docs/architecture.md`](../../docs/architecture.md).

| File | Contents | When to read it |
|---|---|---|
| `components.py` | Physical models: R, V, I, C, L, diode, BJT, MOSFET, op-amp, TL082, transformer, bridge rectifier, potentiometer, and impedance. These classes describe the components and their parameters. | Add an analog component or understand global conventions (module docstring). |
| `mna.py` | `MNASolver` — the analog core. It connects DC, AC and transient analysis to the Rust library. | Modify the solver, debug convergence, or understand numerical techniques (`gmin`, diode limiting, circuit fingerprint). |
| `digital_engine.py` | `DigitalSimulator` with gates, flip-flops, registers, counters, MUX/DEMUX, ROM, RAM, and buses. Python descriptors for the Rust event engine. | Add a digital component or modify propagation rules. |
| `bridges.py` | Analog ↔ digital adapters: `ADC`, `DAC`, `ComparatorBridge`, `PWMBridge`, `SampleAndHold`, and `MixedSignalBus`. | Connect new mixed domains or change quantization. |
| `mixed_signal.py` | `MixedSignalInterface` — orchestrates MNA, digital simulation, and bridges over time windows. `TimingAnalyzer` performs post-simulation setup/hold analysis. | Co-simulate mixed circuits or analyze timing. |
| `hw_stream.py` | Decoder for the external firmware binary protocol (physical oscilloscope probe). | Work with real hardware — see `firmware/README.md`. |

## Native analog engine

`MNASolver` passes an indexed netlist to the Rust library. Rust assembles the
MNA system for all 20 built-in analog component models in DC, AC, and transient
analysis. It performs DC source stepping and Newton iteration, AC sweeps,
transient integration and suspension, and dense or sparse LU factorization.
The AC factor cache and the per-thread sparse symbolic cache reuse work between
solves. Python maps floating-point results back to named nodes and components.
It also supplies the existing UI and mixed-signal integration.

The library is required for analog analysis. External component providers
can use the built-in model classes to describe their circuits.

Use Cargo with Rust 1.85 or later. Cargo uses the dependency versions in
`native/Cargo.lock`.

```sh
python scripts/build_native.py
python scripts/benchmarks/nonlinear.py --ticks 80
```

## Native digital engine

`DigitalSimulator` registers components with indexed nets in the shared Rust
library. Rust owns the queue, component state and signal histories.
`run(until)` returns Python event objects for callers that need them.
`advance(until)` returns the number of transitions, leaving waveform data
in Rust until it is requested. The editor uses `settle(inputs)` on the same
simulator to apply input changes together, preserve flip-flop and counter state
between ticks, and propagate outputs without retaining waveform history.

The engine preserves NODALAB's current binary semantics, including the shared
value for X and LOW and the existing tri-state behavior. Simultaneous events
follow the previous queue order. Clocks honor the optional `until` limit.

```sh
python scripts/benchmarks/digital.py
python scripts/benchmarks/digital.py --capture
python scripts/benchmarks/digital.py --case sequential --width 512 --edges 1000
```

## Native mixed-signal bridges

ADC quantization and encoding, DAC conversion, comparators, PWM averaging,
and sample-and-hold use the same Rust routines for direct calls and mixed
simulation. Single-pass simulation batches each bridge's samples and reads
only its connected pins from the digital histories. For iterative simulation,
Rust advances the exchange timeline and Python exchanges voltages, events,
and source values with the two engines at each window.

## Public entry point

`nodalab/engine/__init__.py` re-exports everything used outside the package. If
you add a public class, export it there as well.

## Golden rules

1. **Every new model must include a closed-form test case.** Without a
   reference (for example, `V_out = V_in · R2/(R1+R2)`), engine regressions
   cannot be detected.
2. **Changing a convention (signs, units, or node names) breaks the public
   API.** Document it in the module docstring AND in
   `docs/architecture.md`.
3. **Before adding a new parameter to an existing component**, make sure the
   UI (`nodalab/ui/component_metadata.py` + dialog) can request it. A parameter
   that nobody can configure is dead code.
