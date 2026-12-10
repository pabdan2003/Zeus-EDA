"""
API de NODALAB para el motor digital de eventos discretos en Rust.

Modelo: cada compuerta/flip-flop tiene un retardo de propagación (t_pd).
La simulación avanza en orden cronológico de eventos, nunca construye
matrices — es ortogonal al motor MNA.

Tipos de señal: 0 (LOW), 1 (HIGH), X (indefinido), Z (alta impedancia)
Representados con el enum LogicLevel para tipado seguro.

Componentes disponibles:
    Puertas:       AND, OR, NOT, NAND, NOR, XOR, XNOR, BUF, TRI (tristate)
    Flip-flops:    DFF (D con CLK y reset), SRFF, JKFF, TFF
    Registros:     ShiftRegister (SISO / SIPO / PISO / PIPO)
    Contadores:    BinaryCounter (síncrono, n bits)
    Multiplexores: MUX2, MUX4, MUX8, DEMUX2
    Temporizador:  Timer555 (modelo funcional de los comparadores y biestable)
    Memorias:      ROM (tabla verdad), RAM (lectura/escritura)
    Buses:         Bus (agrupación de señales)

Interfaz principal:
    sim = DigitalSimulator()
    sim.add(AND("U1", inputs=["A","B"], output="Y"))
    sim.set_input("A", 1, at=0)
    sim.set_input("B", 0, at=5e-9)
    events = sim.run(until=50e-9)
    waveform = sim.waveform("Y")
"""

from __future__ import annotations

from collections.abc import Mapping
from ctypes import byref
from dataclasses import dataclass, field
from enum import IntEnum
import math
from operator import index
from threading import RLock
from typing import Any, List
from weakref import finalize, ref

from .native_digital import BYTE, CLOCK, MISSING, SIZE, U32, UNSET, digital_api


# ──────────────────────────────────────────────────────────────────────────────
# Tipo de señal lógica
# ──────────────────────────────────────────────────────────────────────────────

class LogicLevel(IntEnum):
    Z = -2   # Alta impedancia (tristate flotante)
    X =  0   # Indefinido / conflicto
    L =  0   # LOW  (alias, mismo entero que X — distinguibles solo por contexto)
    H =  1   # HIGH

# Mapeo rápido int → LogicLevel (entradas externas)
def to_logic(val) -> int:
    """Convierte 0/1/True/False/LogicLevel a int de señal (0 ó 1).
    Devuelve 0 si indefinido."""
    if val is None:
        return 0
    if isinstance(val, bool):
        return int(val)
    return int(bool(val))


# ──────────────────────────────────────────────────────────────────────────────
# Evento de simulación
# ──────────────────────────────────────────────────────────────────────────────

@dataclass(order=True, slots=True)
class Event:
    time:   float          # segundos
    net:    str  = field(compare=False)   # nombre de la señal que cambia
    value:  int  = field(compare=False)   # nuevo valor (0 ó 1)
    source: str  = field(compare=False, default='')  # componente origen


# ──────────────────────────────────────────────────────────────────────────────
# Simulador de eventos discretos
# ──────────────────────────────────────────────────────────────────────────────

class _History(Mapping):
    def __init__(self, simulator):
        self._simulator = simulator

    def __getitem__(self, net):
        with self._simulator._lock:
            trace = self._simulator._trace(net)
        if not trace:
            raise KeyError(net)
        return trace

    def __iter__(self):
        return iter(self._simulator._seen_names())

    def __len__(self):
        with self._simulator._lock:
            size = SIZE()
            self._simulator._api.seen(self._simulator._handle, byref(size))
            return size.value


class DigitalSimulator:
    """API de lógica discreta de NODALAB.

    Rust posee los eventos y estados. `history` permite consultar las trazas
    y `nets` devuelve una copia de los niveles actuales.
    """

    def __init__(self):
        self._api = digital_api()
        self._handle = self._api.new()
        self._finalizer = finalize(self, self._api.free, self._handle)
        self._lock = RLock()
        self._names = []
        self._ids = {}
        self._live_tick = False
        self.components = []

    def _net(self, name):
        if name is None:
            return MISSING
        if name not in self._ids:
            if len(self._names) >= CLOCK:
                raise OverflowError('Too many digital signals')
            self._ids[name] = len(self._names)
            self._names.append(name)
        return self._ids[name]

    @property
    def history(self):
        return _History(self)

    def _seen_names(self):
        with self._lock:
            length = SIZE()
            ids = self._api.seen(self._handle, byref(length))
            return [self._names[ids[i]] for i in range(length.value)]

    @property
    def nets(self):
        with self._lock:
            return self._levels_for(self._names if self._live_tick else self._seen_names())

    def _levels_for(self, names):
        with self._lock:
            levels = {}
            for name in names:
                value = self._api.level(self._handle, self._ids.get(name, MISSING))
                if value != UNSET:
                    levels[name] = value
            return levels

    def add(self, comp):
        """Registra un componente incorporado en el motor Rust."""
        if not math.isfinite(comp.t_pd) or comp.t_pd < 0:
            raise ValueError('Digital propagation delay must be finite and nonnegative')
        kind, config, pins, outputs, data = _descriptor(comp)
        with self._lock:
            if len(self.components) >= CLOCK:
                raise OverflowError('Too many digital components')
            if not 0 <= config < CLOCK:
                raise ValueError('Digital component width is outside the supported range')
            inputs = [name for name in comp.inputs if name is not None]
            arrays = [(U32 * len(nets))(*(self._net(net) for net in nets))
                      for nets in (pins, outputs, inputs)]
            payload = (BYTE * len(data))(*data)
            identifier = self._api.add(
                self._handle, kind, config, comp.t_pd,
                arrays[0], len(pins), arrays[1], len(outputs),
                arrays[2], len(inputs), payload, len(payload))
            if identifier == MISSING:
                raise ValueError(f'Invalid wiring for digital model: {type(comp).__name__}')
            comp._sim = ref(self)
            comp._component_id = identifier
            self.components.append(comp)
        return self

    def set_input(self, net, value, at=0.0):
        if net is None or not math.isfinite(at):
            raise ValueError('A digital input needs a signal and a finite time')
        with self._lock:
            self._api.schedule(self._handle, self._net(net), at, int(bool(value)))
        return self

    def set_clock(self, net, period, duty=0.5, until=None):
        if net is None or not math.isfinite(period) or period <= 0:
            raise ValueError('A digital clock needs a signal and a positive finite period')
        if not 0 <= duty <= 1 or (until is not None and not math.isfinite(until)):
            raise ValueError('Invalid digital clock duty or stop time')
        with self._lock:
            self._api.clock(self._handle, self._net(net), period, duty,
                            math.inf if until is None else until)
        return self

    def _run(self, until, capture):
        if not math.isfinite(until):
            raise ValueError('Digital simulation needs a finite stop time')
        return self._api.run(self._handle, until, capture)

    def advance(self, until):
        """Avanza y devuelve el número de cambios, con trazas retenidas en Rust."""
        with self._lock:
            return self._run(until, False)

    def settle(self, inputs):
        """Apply one editor tick atomically, keeping states without recording traces."""
        with self._lock:
            ids = (U32 * len(inputs))(*(self._net(net) for net in inputs))
            levels = (BYTE * len(inputs))(*(int(bool(value)) for value in inputs.values()))
            self._live_tick = True
            budget = max(100_000, len(self.components) * 32)
            if not self._api.settle(self._handle, ids, levels, len(inputs), budget):
                raise RuntimeError('Digital circuit did not settle within the event budget')

    def run(self, until):
        """Avanza y devuelve los eventos procesados como objetos Event."""
        with self._lock:
            count = self._run(until, True)
            events = self._api.events(self._handle)
            result = []
            try:
                for i in range(count):
                    event = events[i]
                    source = event.source
                    name = ('stimulus' if source == MISSING else 'clock' if source == CLOCK
                            else self.components[source].name)
                    result.append(Event(event.time, self._names[event.net], event.value, name))
                return result
            finally:
                self._api.release_events(self._handle)

    def _trace(self, net):
        size = SIZE()
        result = self._api.trace(self._handle, self._ids.get(net, MISSING), byref(size))
        return [(sample.time, sample.value) for sample in (result[i] for i in range(size.value))]

    def waveform(self, net, t_start=0.0, t_stop=None):
        with self._lock:
            trace = self._trace(net)
            if not trace or trace[0][0] > 0:
                trace.insert(0, (t_start, self.final_value(net)))
            return trace if t_stop is None else [(t, value) for t, value in trace if t <= t_stop]

    def final_value(self, net):
        with self._lock:
            value = self._api.level(self._handle, self._ids.get(net, MISSING))
            return 0 if value == UNSET else value

    def value_at(self, net, t):
        with self._lock:
            return self._api.at(self._handle, self._ids.get(net, MISSING), t)

    @property
    def events_count(self):
        with self._lock:
            return self._api.count(self._handle)

    def latch_state(self, component):
        with self._lock:
            return self._api.latch(self._handle, component._component_id)

    def _counter_value(self, component):
        with self._lock:
            length = SIZE()
            bits = self._api.counter(self._handle, component, byref(length))
            return sum(bits[i] << i for i in range(length.value))

    def reset(self, preserve_events=False):
        with self._lock:
            self._api.reset(self._handle, bool(preserve_events))
            self._live_tick = False


class DigitalComponent:
    """Descriptor de un modelo incorporado en el motor Rust."""

    def __init__(self, name: str, inputs: List[str], outputs: List[str],
                 t_pd: float = 1e-9):
        self.name    = name
        self.inputs  = inputs
        self.outputs = outputs
        self.t_pd    = t_pd    # retardo de propagación en segundos
        self._sim = None


# ──────────────────────────────────────────────────────────────────────────────
# Puertas lógicas
# ──────────────────────────────────────────────────────────────────────────────

class Gate(DigitalComponent):
    """Puerta lógica genérica de N entradas → 1 salida."""

    _OPCODES = dict(zip(('AND', 'OR', 'NAND', 'NOR', 'XOR', 'XNOR', 'BUF', 'NOT'), range(8)))

    def __init__(self, name: str, gate_type: str,
                 inputs: List[str], output: str,
                 t_pd: float = 1e-9,
                 input_invert: List[bool] | None = None):
        super().__init__(name, inputs, [output], t_pd)
        gt = gate_type.upper()
        if gt not in self._OPCODES:
            raise ValueError(f"Tipo de puerta desconocido: {gate_type}")
        self.gate_type = gt
        self.output    = output
        # Máscara opcional de negación por entrada (alineada con `inputs`).
        # True ⇒ esa entrada se invierte antes de aplicar la función.
        self._input_invert = list(input_invert) if input_invert else []


# Alias de conveniencia
def AND(name, inputs, output, t_pd=1e-9):
    return Gate(name, 'AND',  inputs, output, t_pd)
def OR(name, inputs, output, t_pd=1e-9):
    return Gate(name, 'OR',   inputs, output, t_pd)
def NOT(name, inp, output, t_pd=1e-9):
    return Gate(name, 'NOT',  [inp],  output, t_pd)
def NAND(name, inputs, output, t_pd=1e-9):
    return Gate(name, 'NAND', inputs, output, t_pd)
def NOR(name, inputs, output, t_pd=1e-9):
    return Gate(name, 'NOR',  inputs, output, t_pd)
def XOR(name, inputs, output, t_pd=1e-9):
    return Gate(name, 'XOR',  inputs, output, t_pd)
def XNOR(name, inputs, output, t_pd=1e-9):
    return Gate(name, 'XNOR', inputs, output, t_pd)
def BUF(name, inp, output, t_pd=1e-9):
    return Gate(name, 'BUF',  [inp],  output, t_pd)


class Timer555(DigitalComponent):
    """NE555 digital: TRIG bajo fija OUT; THRESH alto lo borra.

    El orden de argumentos conserva el pinout DIP-8 real: 1 GND, 2 TRIG,
    3 OUT, 4 RESET, 5 CTRL, 6 THRESH, 7 DISCH, 8 VCC. CTRL, GND y VCC se
    incluyen como terminales eléctricos; el modelo lógico usa los dos
    comparadores internos y el biestable SR.
    """

    def __init__(self, name: str, gnd: str, trigger: str, output: str,
                 reset: str, control: str, threshold: str, discharge: str,
                 vcc: str, t_pd: float = 1e-9):
        super().__init__(name, [gnd, trigger, reset, control, threshold, vcc],
                         [output, discharge], t_pd)
        self.gnd, self.trigger, self.output = gnd, trigger, output
        self.reset_net, self.control, self.threshold = reset, control, threshold
        self.discharge, self.vcc = discharge, vcc


    @property
    def q(self):
        simulator = self._sim() if self._sim is not None else None
        if simulator is None:
            return 0
        with simulator._lock:
            return simulator._api.latch(simulator._handle, self._component_id)


class TristateBuffer(DigitalComponent):
    """Buffer tristate: si enable=1 → output=input; si enable=0 → Z (se modela como 0)."""

    def __init__(self, name: str, inp: str, enable: str, output: str,
                 active_high: bool = True, t_pd: float = 1e-9):
        super().__init__(name, [inp, enable], [output], t_pd)
        self.inp        = inp
        self.enable     = enable
        self.output     = output
        self.active_high = active_high


# ──────────────────────────────────────────────────────────────────────────────
# Flip-flops
# ──────────────────────────────────────────────────────────────────────────────

class DFF(DigitalComponent):
    """
    Flip-flop D disparado por flanco de subida de CLK.
    Entradas opcionales: reset (síncrono, active-high), set (síncrono, active-high).
    Salidas: Q, Qn (complemento).
    """

    def __init__(self, name: str, d: str, clk: str, q: str,
                 qn: str = None, reset: str = None, set_: str = None,
                 t_pd: float = 2e-9, *, async_controls: bool = False):
        inputs = [d, clk]
        if reset: inputs.append(reset)
        if set_:  inputs.append(set_)
        outputs = [q] + ([qn] if qn else [])
        super().__init__(name, inputs, outputs, t_pd)
        self.d     = d
        self.clk   = clk
        self.q     = q
        self.qn    = qn
        self.reset = reset
        self.set_  = set_
        self.async_controls = async_controls


class SRFF(DigitalComponent):
    """
    Flip-flop SR (Set-Reset) asíncrono.
    S=1, R=0 → Q=1 | S=0, R=1 → Q=0 | S=R=1 → estado no permitido (Q=X→0)
    """

    def __init__(self, name: str, s: str, r: str, q: str, qn: str = None,
                 t_pd: float = 2e-9):
        super().__init__(name, [s, r], [q] + ([qn] if qn else []), t_pd)
        self.s  = s;  self.r  = r
        self.q  = q;  self.qn = qn


class JKFF(DigitalComponent):
    """Flip-flop JK disparado por flanco de subida.
    SET y RESET asíncronos opcionales, activos en alto.
    """

    def __init__(self, name: str, j: str, k: str, clk: str,
                 q: str, qn: str = None,
                 reset: str = None, set_: str = None,
                 t_pd: float = 2e-9):
        inputs = [j, k, clk]
        if reset: inputs.append(reset)
        if set_:  inputs.append(set_)
        super().__init__(name, inputs, [q] + ([qn] if qn else []), t_pd)
        self.j  = j;  self.k  = k;  self.clk = clk
        self.q  = q;  self.qn = qn
        self.reset = reset; self.set_ = set_


class TFF(DigitalComponent):
    """Flip-flop T (Toggle): en cada flanco de CLK si T=1 → invierte Q.
    SET y RESET asíncronos opcionales, activos en alto.
    """

    def __init__(self, name: str, t_in: str, clk: str,
                 q: str, qn: str = None,
                 reset: str = None, set_: str = None,
                 t_pd: float = 2e-9):
        inputs = [t_in, clk]
        if reset: inputs.append(reset)
        if set_:  inputs.append(set_)
        super().__init__(name, inputs, [q] + ([qn] if qn else []), t_pd)
        self.t_in = t_in; self.clk = clk
        self.q    = q;    self.qn  = qn
        self.reset = reset; self.set_ = set_


# ──────────────────────────────────────────────────────────────────────────────
# Registro de desplazamiento
# ──────────────────────────────────────────────────────────────────────────────

class ShiftRegister(DigitalComponent):
    """
    Registro de desplazamiento de N bits.

    Modos:
        SISO: serial in, serial out   (din → ... → dout)
        SIPO: serial in, parallel out (din → Q[0..n-1])
        PISO: parallel in, serial out (load → D[0..n-1] → dout)
        PIPO: parallel in, parallel out

    Parámetros:
        n:        número de bits
        din:      nombre de señal de entrada serial
        clk:      nombre de señal de reloj
        q_prefix: prefijo de salidas paralelas (ej: 'Q' → Q0, Q1, ...)
        dout:     nombre de salida serial (último bit)
        load:     nombre de señal de carga paralela (para PISO/PIPO)
        d_prefix: prefijo de entradas paralelas (para PISO/PIPO)
        direction:'left' o 'right'
    """

    def __init__(self, name: str, n: int, din: str, clk: str,
                 q_prefix: str = 'Q', dout: str = None,
                 load: str = None, d_prefix: str = 'D',
                 direction: str = 'left', t_pd: float = 2e-9):
        self.n         = n
        self.din       = din
        self.clk_net   = clk
        self.q_prefix  = q_prefix
        self.dout_net  = dout or f'{q_prefix}{n-1}'
        self.load      = load
        self.d_prefix  = d_prefix
        self.direction = direction

        q_nets  = [f'{q_prefix}{i}' for i in range(n)]
        d_nets  = [f'{d_prefix}{i}' for i in range(n)] if load else []
        inputs  = [din, clk] + ([load] if load else []) + d_nets
        outputs = q_nets + ([dout] if dout and dout not in q_nets else [])
        super().__init__(name, inputs, outputs, t_pd)


# ──────────────────────────────────────────────────────────────────────────────
# Contador binario
# ──────────────────────────────────────────────────────────────────────────────

class BinaryCounter(DigitalComponent):
    """
    Contador binario síncrono de N bits.

    Señales:
        clk:   reloj (flanco de subida)
        en:    enable (opcional, default siempre activo)
        reset: reset síncrono (opcional)
        q_prefix: prefijo de salidas (Q0 = LSB)
        carry: salida de acarreo (overflow)
    """

    def __init__(self, name: str, n: int, clk: str,
                 en: str = None, reset: str = None,
                 q_prefix: str = 'Q', carry: str = None,
                 q_outputs: List[str] = None,
                 t_pd: float = 2e-9):
        self.n         = n
        self.clk_net   = clk
        self.en_net    = en
        self.reset_net = reset
        self.q_prefix  = q_prefix
        self.carry_net = carry

        inputs  = [clk] + ([en] if en else []) + ([reset] if reset else [])
        self.q_outputs = q_outputs or [f'{q_prefix}{i}' for i in range(n)]
        outputs = self.q_outputs + ([carry] if carry else [])
        super().__init__(name, inputs, outputs, t_pd)


    @property
    def count(self):
        simulator = self._sim() if self._sim is not None else None
        return 0 if simulator is None else simulator._counter_value(self._component_id)


# ──────────────────────────────────────────────────────────────────────────────
# Multiplexores y Demultiplexores
# ──────────────────────────────────────────────────────────────────────────────

class MUX(DigitalComponent):
    """
    Multiplexor de N entradas con ceil(log2(N)) bits de selección.
    inputs:  [in0, in1, ..., in_{N-1}]
    sel:     [sel0 (LSB), sel1, ...]  lista de señales de selección
    output:  nombre de señal de salida
    """

    def __init__(self, name: str, inputs: List[str], sel: List[str],
                 output: str, t_pd: float = 1e-9):
        super().__init__(name, inputs + sel, [output], t_pd)
        self.data_inputs = inputs
        self.sel         = sel
        self.output      = output


class DEMUX(DigitalComponent):
    """
    Demultiplexor: 1 entrada → 2^N salidas.
    Canaliza `input` hacia la salida indexada por `sel`.
    """

    def __init__(self, name: str, inp: str, sel: List[str],
                 out_prefix: str = 'Y', t_pd: float = 1e-9):
        n       = len(sel)
        outputs = [f'{out_prefix}{i}' for i in range(1 << n)]
        super().__init__(name, [inp] + sel, outputs, t_pd)
        self.inp        = inp
        self.sel        = sel
        self.out_prefix = out_prefix
        self.n_out      = 1 << n


# ──────────────────────────────────────────────────────────────────────────────
# ROM / RAM
# ──────────────────────────────────────────────────────────────────────────────

class ROM(DigitalComponent):
    """
    ROM combinacional: addr_bits entradas de dirección, data_bits de datos.
    `table` es un dict {dirección_int: valor_int} o lista de valores.
    """

    def __init__(self, name: str, addr: List[str], data_prefix: str,
                 table: Any, data_bits: int = 8, t_pd: float = 3e-9):
        data_nets = [f'{data_prefix}{i}' for i in range(data_bits)]
        super().__init__(name, addr, data_nets, t_pd)
        self.addr       = addr
        self.data_prefix = data_prefix
        self.data_bits  = data_bits
        if isinstance(table, (list, tuple)):
            self._table = {i: v for i, v in enumerate(table)}
        else:
            self._table = dict(table)


class RAM(DigitalComponent):
    """
    RAM de lectura/escritura.
    wr=1 → escritura (en flanco de CLK), wr=0 → lectura combinacional.
    """

    def __init__(self, name: str, addr: List[str], data_in: List[str],
                 data_out_prefix: str, clk: str, wr: str,
                 data_bits: int = 8, t_pd: float = 5e-9):
        self.addr          = addr
        self.data_in_nets  = data_in
        self.data_out_pref = data_out_prefix
        self.clk_net       = clk
        self.wr_net        = wr
        self.data_bits     = data_bits

        data_out = [f'{data_out_prefix}{i}' for i in range(data_bits)]
        super().__init__(name, addr + data_in + [clk, wr], data_out, t_pd)


# ──────────────────────────────────────────────────────────────────────────────
# Bus (agrupación de señales)
# ──────────────────────────────────────────────────────────────────────────────

def _descriptor(comp):
    kind = type(comp)
    pins, outputs, config, data = comp.inputs, comp.outputs, 0, ()
    if kind is Gate:
        if comp.gate_type in ('BUF', 'NOT') and not pins:
            raise ValueError(f'{comp.gate_type} needs an input')
        return comp._OPCODES[comp.gate_type], 0, pins, outputs, [int(bool(x)) for x in comp._input_invert]
    if kind is Timer555:
        opcode = 8
    elif kind is TristateBuffer:
        opcode, config = 9, int(bool(comp.active_high))
    elif kind is DFF:
        opcode, config = 10, int(comp.async_controls)
        pins = [comp.d, comp.clk, comp.reset or None, comp.set_ or None]
    elif kind is SRFF:
        opcode = 11
    elif kind is JKFF:
        opcode, pins = 12, [comp.j, comp.k, comp.clk, comp.reset or None, comp.set_ or None]
    elif kind is TFF:
        opcode, pins = 13, [comp.t_in, comp.clk, comp.reset or None, comp.set_ or None]
    elif kind is ShiftRegister:
        if comp.n < 0:
            raise ValueError('A shift register needs a nonnegative width')
        opcode, config = 14, int(comp.direction != 'left')
        pins = [comp.din, comp.clk_net, comp.load or None] + [
            f'{comp.d_prefix}{i}' for i in range(comp.n) if comp.load or None]
        outputs = outputs[:comp.n]
    elif kind is BinaryCounter:
        opcode, config = 15, comp.n
        pins = [comp.clk_net, comp.en_net or None, comp.reset_net or None]
        outputs = comp.q_outputs[:comp.n] + [None] * max(0, comp.n - len(comp.q_outputs))
        if comp.carry_net:
            outputs.append(comp.carry_net)
    elif kind is MUX:
        opcode, config = 16, len(comp.data_inputs)
        if not config:
            raise ValueError('A MUX needs a data input')
    elif kind is DEMUX:
        opcode = 17
    elif kind is ROM:
        opcode = 18
        data = bytearray()
        for address, word in comp._table.items():
            try:
                address = index(address)
            except TypeError:
                continue
            if address < 0 or address.bit_length() > len(pins):
                continue
            data.extend((address >> i) & 1 for i in range(len(pins)))
            data.extend((word >> i) & 1 for i in range(len(outputs)))
    elif kind is RAM:
        opcode, config = 19, len(comp.addr)
    else:
        raise ValueError(f'Unsupported digital model: {kind.__name__}')
    return opcode, config, pins, outputs, data


class Bus:
    """
    Agrupación lógica de señales. No es un componente de simulación;
    es una utilidad para leer/escribir valores enteros en un grupo de nets.
    """

    def __init__(self, name: str, nets: List[str]):
        self.name = name
        self.nets = nets  # nets[0] = LSB

    def read(self, sim: DigitalSimulator) -> int:
        """Lee el valor entero del bus del estado actual del simulador."""
        return sum(sim.final_value(n) << i for i, n in enumerate(self.nets))

    def read_at(self, sim: DigitalSimulator, t: float) -> int:
        return sum(sim.value_at(n, t) << i for i, n in enumerate(self.nets))

    def write(self, sim: DigitalSimulator, value: int, at: float = 0.0):
        """Programa un evento en cada bit del bus."""
        for i, net in enumerate(self.nets):
            sim.set_input(net, (value >> i) & 1, at=at)

    @property
    def width(self) -> int:
        return len(self.nets)
