"""Lower NODALAB's built-in components to ordered Rust matrix stamps."""
import ctypes as ct
from functools import lru_cache
import math

import numpy as np

from . import components as model
from .native_library import engine_symbol

DC, RAMP, NEWTON, AC, TRAP, BE, PREPARE, COMMIT = range(8)
_STATIC = (model.Resistor, model.Switch, model.SPDT, model.SPDT3, model.DPDT,
           model.Impedance, model.OpAmp, model.Potentiometer, model.Transformer)
_DYNAMIC = (model.VoltageSource, model.CurrentSource, model.Capacitor, model.Inductor,
            model.VoltageSourceAC, model.Relay, model.Timer555Analog, model.BJT,
            model.MOSFET, model.Diode, model.PoweredAnalogOutput, model.FixedRegulator)


@lru_cache(maxsize=1)
def load_netlist_kernel():
    assemble = engine_symbol('nodalab_assemble_netlist_v2')
    assemble.argtypes = [ct.c_size_t, ct.c_size_t, ct.c_uint8, ct.c_double,
                         ct.c_double, *([ct.c_void_p] * 6)]
    assemble.restype = None
    return assemble


class NativeNetlist:
    def __init__(self, kernel, components, nodes, branches, size, caps, inds, initial_solution):
        self.kernel = kernel
        self.size = size
        self.branches = branches
        self.resistor_commands = {}
        self.zero = np.zeros(size)
        self._state_work = np.empty(0)
        self._sync = []
        commands, parameters, states, noise = [], [], [], []
        pin = lambda name: nodes.get(name, -1)

        def command(opcode, pins, values, k=-1, owner=None, fields=None, state=(0, 0), spectrum=(0, 1, 1)):
            commands.append((opcode, *pins, *([-1] * (8 - len(pins))), k))
            parameters.append((*values, *((0.0,) * (8 - len(values)))))
            states.append(state)
            noise.append(spectrum)
            if owner is not None:
                self._sync.append((len(states) - 1, owner, fields))

        def parasitic(name, first, second, values, junction=False):
            if first == second or (not values[0] and (not junction or not values[5])):
                return
            a, b = pin(first), pin(second)
            if min(values[0], values[5] if junction else 0) < 0 or (junction and
                    (values[1] <= 0 or not 0 <= values[2] <= 1 or not 0 <= values[3] < 1 or values[6] <= 0)):
                raise ValueError(f'Invalid parasitic capacitance for {name[0]}')
            if caps is not None and initial_solution is not None and name not in caps:
                left = initial_solution[a] if a >= 0 else 0.0
                right = initial_solution[b] if b >= 0 else 0.0
                caps[name] = (left - right, 0.0)
            state = caps.get(name, (0, 0)) if caps is not None else (0, 0)
            command(19 if junction else 3, (a, b), values, owner=caps, fields=name, state=state)

        def switch(a, b, closed):
            command(14, (pin(a), pin(b)), (int(closed),))

        for c in components:
            kind = type(c)
            k = branches.get(c.name, -1)
            if kind is model.Resistor:
                if c.R == 0:
                    raise ZeroDivisionError
                self.resistor_commands[c.name] = len(commands)
                command(12, (pin(c.n1), pin(c.n2)), (c.R,))
            elif kind is model.Potentiometer:
                if max(c.R_min, c.R_total * c.wiper) == 0:
                    raise ZeroDivisionError
                command(13, (pin(c.n1), pin(c.n2)), (c.R_total, c.wiper, c.R_min))
            elif kind is model.Switch:
                switch(c.n1, c.n2, bool(c.closed))
            elif kind is model.SPDT:
                switch(c.com, c.nc, not c.position)
                switch(c.com, c.no, bool(c.position))
            elif kind is model.SPDT3:
                switch(c.com, c.on1, c.position < 0)
                switch(c.com, c.on2, c.position > 0)
            elif kind is model.DPDT:
                for common, off, on in ((c.com_a, c.a1, c.a2), (c.com_b, c.b1, c.b2)):
                    switch(common, off, not c.position)
                    switch(common, on, c.position)
            elif kind is model.Impedance:
                command(15, (pin(c.n1), pin(c.n2)), (c.Z.real, c.Z.imag))
            elif kind is model.OpAmp:
                command(16, tuple(map(pin, (c.n_out, c.n_p, c.n_n, c.n_ref))),
                        (c.A, c.Rin, c.Rout), k)
            elif kind is model.Transformer:
                if c.R_winding == 0:
                    raise ZeroDivisionError
                command(17, tuple(map(pin, (c.n_p1, c.n_p2, c.n_s1, c.n_s2))),
                        (c.ratio, c.R_winding), k)
            elif kind in (model.VoltageSource, model.CurrentSource):
                voltage = kind is model.VoltageSource
                command(1 if voltage else 2, (pin(c.n_pos), pin(c.n_neg)),
                        (c.V, c.ac_voltage) if voltage else (c.I_val, c.ac_current), k if voltage else -1)
            elif kind in (model.Capacitor, model.Inductor):
                capacitor = kind is model.Capacitor
                memory = caps if capacitor else inds
                if not capacitor and c.L == 0:
                    raise ZeroDivisionError
                command(3 if capacitor else 4, (pin(c.n1), pin(c.n2)),
                        (c.C if capacitor else c.L,), k,
                        memory, c.name, memory.get(c.name, (0, 0)) if memory is not None else (0, 0))
            elif kind is model.VoltageSourceAC:
                waveform = {'sin': 0, 'square': 1, 'triangle': 2}[c.waveform]
                command(5, (pin(c.n_pos), pin(c.n_neg)),
                        (c.amplitude, c.frequency, c.phase_deg, c.offset, c.duty,
                         waveform, int(c.mode == 'rms')), k)
            elif kind is model.Relay:
                command(6, tuple(map(pin, (c.coil_p, c.coil_n, c.com, c.no))),
                        (c.coil_r, c.threshold, c.release_threshold),
                        owner=c, fields=('active',), state=(int(c.active), 0))
            elif kind is model.Timer555Analog:
                command(7, tuple(map(pin, (c.gnd, c.trig, c.out, c.reset, c.ctrl, c.thresh, c.disch, c.vcc))),
                        (), owner=c, fields=('q',), state=(c.q, 0))
            elif kind is model.BJT:
                if c.Is < 0 or min(c.Bf, c.Br, c.Vt, c.Nf, c.Nr) <= 0 or c.Vaf < 0:
                    raise ValueError('Invalid BJT model parameters')
                command(8, tuple(map(pin, (c.n_c, c.n_b, c.n_e))),
                        (c._sign(), c.Is, c.Bf, c.Br, c.Vt, c.Nf, c.Nr, c.Vaf),
                        owner=c, fields=('_Vbe', '_Vbc'), state=(c._Vbe, c._Vbc), spectrum=(c.Kf, c.Af, 1.0))
                parasitic((c.name, 'be'), c.n_b, c.n_e,
                          (c.Cje, c.Vje, c.Mje, c.Fc, c._sign(), c.Tf * c.Is, c.Vt * c.Nf), junction=True)
                parasitic((c.name, 'bc'), c.n_b, c.n_c,
                          (c.Cjc, c.Vjc, c.Mjc, c.Fc, c._sign(), 0.0, c.Vt * c.Nr), junction=True)
            elif kind is model.MOSFET:
                if c.level not in (1, 3) or c.u0 <= 0 or c.theta < 0 or c.vmax < 0 or c.length <= 0:
                    raise ValueError('Invalid MOSFET channel model parameters')
                command(9, tuple(map(pin, (c.n_d, c.n_g, c.n_s))),
                        c._native_parameters(), owner=c,
                        fields=('_Vgs', '_Vds'), state=(c._Vgs, c._Vds),
                        spectrum=(c.Kf, c.Af, c.length**2 * (3.9 * 8.8541878128e-12 / c.tox)))
                parasitic((c.name, 'gs'), c.n_g, c.n_s, (c.Cgso * c.width + c.Cgbo * c.length,))
                parasitic((c.name, 'gd'), c.n_g, c.n_d, (c.Cgdo * c.width,))
                parasitic((c.name, 'bd'), c.n_s, c.n_d,
                          (c.Cbd, c.Pb, c.Mj, c.Fc, c._sign, 0.0, .02585), junction=True)
            elif kind is model.Diode:
                thermal = c.n * c.Vt
                critical = thermal * math.log(thermal / (math.sqrt(2) * max(c.Is, 1e-30)))
                command(10, tuple(map(pin, (c.n_a, c.n_k))),
                        (c.Is, thermal, c.Vt, c.Vd_max, c.series_resistance,
                         c.reverse_knee, c.reverse_resistance, critical),
                        owner=c, fields=('_Vd',), state=(c._Vd, 0))
            elif kind is model.PoweredAnalogOutput:
                command(11, tuple(map(pin, (c.n_out, c.gnd, c.vcc, c.n_p, c.n_n))),
                        (c.gain, c.offset, c.minimum_supply, c.low_headroom, c.high_headroom))
            elif kind is model.FixedRegulator:
                command(18, tuple(map(pin, (c.vcc, c.gnd, c.n_out))),
                        (c.output, c.dropout, c.quiescent), k)

        self.commands = np.asarray(commands, dtype=np.intp).reshape(-1, 10)
        self.parameters = np.asarray(parameters, dtype=np.float64).reshape(-1, 8)
        self.state = np.asarray(states, dtype=np.float64).reshape(-1, 2)
        self.noise = np.asarray(noise, dtype=np.float64).reshape(-1, 3)
        self._buffers = (self.commands.ctypes.data, self.parameters.ctypes.data, self.state.ctypes.data)
        if not np.all(np.isfinite(self.parameters)) or not np.all(np.isfinite(self.state)):
            raise ValueError('A native component has nonfinite parameters')

    def assemble(self, mode, value=0.0, dt=1.0, solution=None):
        dtype = complex if mode == AC else float
        matrix = np.zeros((self.size, self.size), dtype=dtype)
        rhs = np.zeros(self.size, dtype=dtype)
        self._call(mode, value, dt, solution, matrix, rhs)
        return matrix, rhs

    def _call(self, mode, value, dt, solution, matrix, rhs):
        solution = self.zero if solution is None else np.ascontiguousarray(solution, dtype=float)
        self.kernel(len(self.commands), self.size, mode, value, dt, *self._buffers, solution.ctypes.data,
                    matrix.ctypes.data, rhs.ctypes.data)

    def prepare(self, solution):
        self._call(PREPARE, 0.0, 1.0, solution, self.zero, self._state_work)

    def accept(self, solution, dt):
        self._call(COMMIT, 0.0, dt, solution, self.zero, self._state_work)

    def sync(self):
        for i, owner, fields in self._sync:
            a, b = self.state[i]
            if isinstance(owner, dict):
                owner[fields] = (float(a), float(b))
            elif fields == ('active',):
                owner.active = bool(a)
            elif fields == ('q',):
                owner.q = int(a)
            else:
                for field, value in zip(fields, (a, b)):
                    setattr(owner, field, float(value))


def prepare_netlist(components, nodes, branches, size, mode, caps=None, inds=None, initial_solution=None):
    custom_methods = {'stamp', 'stamp_ac', 'stamp_transient', 'stamp_linear',
                      'prepare_transient_step', 'needs_branch', 'waveform_at',
                      '_response', '_vd_limit', '_ids_and_gm_gds', '_sign'}
    # MOSFET stores its polarity as data, unlike BJT._sign().
    for component in components:
        overrides = custom_methods.intersection(vars(component))
        if type(component) is model.MOSFET:
            overrides.discard('_sign')
        if type(component) not in _STATIC + _DYNAMIC or overrides:
            raise ValueError(f"Unsupported analog model: {component.name} "
                             f"({type(component).__name__}).")
    kernel = load_netlist_kernel()
    if mode == AC:
        ac_branches = [c for c in components if c.needs_branch() and type(c) is not model.Inductor]
        branches = {c.name: len(nodes) + i for i, c in enumerate(ac_branches)}
        size = len(nodes) + len(ac_branches)
    return NativeNetlist(kernel, components, nodes, branches, size, caps, inds, initial_solution)
