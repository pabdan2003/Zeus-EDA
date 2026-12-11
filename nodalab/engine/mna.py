"""
Motor de simulación: Modified Nodal Analysis (MNA).

Resuelve el sistema:
    G · x = I

donde:
    G  = matriz de conductancias + variables de rama
    x  = [V_nodos | I_ramas]
    I  = vector de excitaciones

Optimizaciones implementadas:
    1. Factorización LU densa y dispersa en Rust
    2. Reutilización de factorización LU en barrido AC
    3. Timestep adaptativo en análisis transitorio

Referencia: Vlach & Singhal, "Computer Methods for Circuit Analysis and Design"
"""

import time
import numpy as np
from typing import Dict, List, Tuple, Optional

from .components import (
    Component, VoltageSource, VoltageSourceAC, CurrentSource, Timer555Analog,
    Capacitor, Inductor, Diode, BJT, MOSFET, OpAmp, Impedance, Relay, PoweredAnalogOutput,
    FixedRegulator,
)
from .components import Resistor as Resistor_cls
from .native_ac import run_ac_sweep, noise_sample, noise_band_rms
from .native_dc import run_dc, run_ramp
from .native_netlist import AC, BE, DC, NEWTON, RAMP, TRAP, prepare_netlist
from .native_sparse import (
    factor_complex_sparse, factor_real_dense, solve_real_dense, solve_real_sparse,
)
from .native_transient import run_transient


# ──────────────────────────────────────────────────────────────────────────────
# Utilidades sparse
# ──────────────────────────────────────────────────────────────────────────────

def _solve_linear(matrix, rhs):
    if rhs.size == 0:
        return np.empty_like(rhs)
    result = None
    if matrix.shape[0] >= 128:
        result = solve_real_sparse(matrix, rhs)
    if result is None:
        result = solve_real_dense(matrix, rhs)
    if result is None:
        raise np.linalg.LinAlgError('Singular system')
    return result


# gmin: conductancia mínima a tierra añadida en cada nodo para garantizar
# que la matriz NUNCA sea singular. Truco estándar de SPICE.
# 1e-9 S = 1 GΩ → invisible eléctricamente (corriente de 12 V / 1 GΩ = 12 nA)
# pero suficiente para que el condicionamiento numérico sea robusto incluso
# con stamps del diodo de gran magnitud (op-amp + LED).
_GMIN_DEFAULT = 1e-9


def _apply_gmin(matrix, node_map):
    indices = np.fromiter(node_map.values(), dtype=np.intp)
    matrix[indices, indices] += _GMIN_DEFAULT


_NONLINEAR_TYPES = (Diode, BJT, MOSFET, Timer555Analog, Relay, PoweredAnalogOutput,
                    FixedRegulator)


def _component_fingerprint(c) -> tuple:
    """
    Devuelve una huella estable que identifica unívocamente un componente
    incluyendo SUS PARÁMETROS NUMÉRICOS, no sólo su nombre/tipo.

    Esencial para que la caché de LU del solver AC se invalide cuando el
    usuario cambia un valor (p.ej. el wiper de un potenciómetro o la
    relación de un transformador en tiempo real durante la simulación).
    """
    parts = [c.name, type(c).__name__]
    # Recorrer los atributos numéricos / strings (los nodos cuentan también
    # porque cambiar un nodo cambia la topología).
    for k in sorted(vars(c).keys()):
        if k.startswith('_'):
            continue
        v = getattr(c, k)
        if isinstance(v, bool):
            parts.append((k, bool(v)))
        elif isinstance(v, (int, float)):
            parts.append((k, float(v)))
        elif isinstance(v, complex):
            parts.append((k, v.real, v.imag))
        elif isinstance(v, str):
            parts.append((k, v))
        # Otros tipos (numpy arrays, callables, etc.) se ignoran
    return tuple(parts)


def _circuit_fingerprint(components) -> tuple:
    """Huella del circuito completo para cachear factorizaciones."""
    return tuple(_component_fingerprint(c) for c in components)


# ──────────────────────────────────────────────────────────────────────────────
# Solver principal
# ──────────────────────────────────────────────────────────────────────────────

class MNASolver:
    """
    Solver MNA para análisis DC, AC y transitorio.

    Interfaz estable: si en el futuro el interior se reescribe en C++
    vía pybind11, el resto del proyecto no cambia nada.

    Optimizaciones internas:
        · Matrices sparse (scipy LIL para construcción, CSC para solve)
        · Factorización LU cacheada en solve_ac (un factor por frecuencia
          cuando la topología no cambia entre llamadas consecutivas)
        · Timestep adaptativo en solve_transient con control de error LTE
    """

    def __init__(self):
        self._last_result: Optional[Dict] = None
        # Cache LU para barrido AC: (fingerprint_circuito, omega) → Rust
        self._lu_cache: Dict[Tuple, object] = {}

    # ──────────────────────────────────────────────
    # API pública
    # ──────────────────────────────────────────────

    def solve_dc(self, components: List[Component], *,
                 update_relay_state: bool = True) -> Dict:
        """
        Análisis DC: resuelve tensiones nodales y corrientes de rama.
        Detecta automáticamente si el circuito tiene componentes no-lineales
        y usa Newton-Raphson en ese caso.
        """
        has_nonlinear = any(isinstance(c, _NONLINEAR_TYPES) for c in components)

        if has_nonlinear:
            return self.solve_dc_nonlinear(
                components, update_relay_state=update_relay_state)

        netlist = None
        try:
            node_map, branch_map, size = self._build_maps(components)
            netlist = prepare_netlist(components, node_map, branch_map, size, DC)
            matrix, rhs = netlist.assemble(DC)
            x = _solve_linear(matrix, rhs)
            return self._parse_result(x, node_map, branch_map, components)
        except Exception as e:
            return {'success': False, 'error': str(e),
                    'voltages': {}, 'branch_currents': {}}
        finally:
            if netlist is not None:
                netlist.sync()

    def solve_dc_nonlinear(self, components: List[Component],
                           max_iter: int = 200,
                           tol: float = 1e-6, *,
                           update_relay_state: bool = True) -> Dict:
        """
        Análisis DC con Newton-Raphson + damping adaptativo.

        Estrategia:
          1. Punto de partida con source stepping (rampa de voltaje)
          2. Newton-Raphson con damping adaptativo: si la norma crece,
             reducir el paso a la mitad hasta 8 veces antes de continuar
        """

        netlist = None
        try:
            node_map, branch_map, size = self._build_maps(components)
            n_nodes = len(node_map)
            netlist = prepare_netlist(components, node_map, branch_map, size, DC)

            def solve_step(mode, value, solution):
                matrix, rhs = netlist.assemble(mode, value, solution=solution)
                _apply_gmin(matrix, node_map)
                try:
                    return _solve_linear(matrix, rhs)
                except np.linalg.LinAlgError:
                    return None

            x = np.zeros(size)
            run_ramp(x, 10, lambda alpha, solution: solve_step(RAMP, alpha, solution))
            status, iterations = run_dc(
                x, n_nodes, max_iter, tol,
                lambda solution: solve_step(NEWTON, float(update_relay_state), solution))

            if status == 1:
                return {'success': False, 'error': 'Singular system in NR iteration',
                        'voltages': {}, 'branch_currents': {}}
            result = self._parse_result(x, node_map, branch_map, components)
            if status == 3:
                result['warning'] = (f'Newton-Raphson did not converge in {max_iter} '
                                     f'iterations. The result may be inaccurate.')
                return result
            result['iterations'] = iterations

            if netlist is not None:
                netlist.sync()
                netlist = None
            op_points = {}
            for c in components:
                if isinstance(c, _NONLINEAR_TYPES) and hasattr(c, 'operating_point'):
                    op_points[c.name] = c.operating_point
            if op_points:
                result['operating_points'] = op_points

            return result

        except Exception as e:
            return {'success': False, 'error': str(e),
                    'voltages': {}, 'branch_currents': {}}
        finally:
            if netlist is not None:
                netlist.sync()

    def _solve_ac_matrix(self, topology, omega, matrix, rhs, *, limit_cache=False):
        if rhs.size == 0:
            return np.empty_like(rhs)
        key = (topology, round(omega, 10))
        if key not in self._lu_cache:
            if limit_cache and len(self._lu_cache) >= 64:
                self._lu_cache.pop(next(iter(self._lu_cache)))
            factor = factor_complex_sparse(matrix)
            if factor is None:
                raise np.linalg.LinAlgError('Singular system')
            self._lu_cache[key] = factor
        try:
            return self._lu_cache[key].solve(rhs)
        except np.linalg.LinAlgError:
            del self._lu_cache[key]
            raise

    def _small_signal_bias(self, components, nodes):
        if not any(type(part) in {Diode, BJT, MOSFET} for part in components):
            return None
        point = self.solve_dc(components)
        if not point['success'] or point.get('warning'):
            raise ValueError(point.get('warning') or point['error'] or 'DC operating point failed.')
        return np.asarray([point['voltages'][node] for node in nodes], dtype=np.float64)

    def _ac_assembly(self, netlist, omega, bias):
        if bias is not None:
            solution = np.zeros(netlist.size)
            solution[:len(bias)] = bias
        else:
            solution = None
        return netlist.assemble(AC, omega, solution=solution)

    def solve_ac(self, components: List[Component],
                 freq_start: float, freq_stop: float,
                 points: int = 100,
                 scale: str = 'log') -> Dict:
        """
        Análisis AC: barre frecuencia y calcula fasores nodales.

        Optimización LU:
            Para circuitos lineales (sin fuentes dependientes de frecuencia
            salvo C/L) la ESTRUCTURA de G es idéntica en todos los puntos.
            Factorizamos una vez por punto de frecuencia y reutilizamos el
            factor LU de Rust si la topología no cambia entre llamadas.

        Args:
            freq_start, freq_stop: rango en Hz
            points: número de puntos
            scale: 'log' o 'linear'

        Returns:
            {
              'frequencies': np.ndarray,
              'voltages': {'nodo': np.ndarray de fasores, ...},
              'success': bool
            }
        """
        netlist = None
        try:
            if scale == 'log':
                freqs = np.logspace(np.log10(freq_start), np.log10(freq_stop), points)
            else:
                freqs = np.linspace(freq_start, freq_stop, points)

            node_map, branch_map, size = self._build_maps(components)
            netlist = prepare_netlist(components, node_map, branch_map, size, AC)
            bias = self._small_signal_bias(components, node_map)
            topology = _circuit_fingerprint(components)

            def solve_frequency(omega):
                matrix, rhs = self._ac_assembly(netlist, omega, bias)
                return self._solve_ac_matrix(topology, omega, matrix, rhs)

            samples = run_ac_sweep(freqs, netlist.size, solve_frequency)
            results = {node: samples[:, idx].copy() for node, idx in node_map.items()}

            return {'success': True, 'frequencies': freqs,
                    'voltages': results, 'error': None}
        except Exception as e:
            return {'success': False, 'error': str(e),
                    'frequencies': np.array([]), 'voltages': {}}
        finally:
            if netlist is not None:
                netlist.sync()


    def thermal_noise(self, components, frequencies, output, reference, input_source, kelvin,
                      *, source_resistor=None, noiseless_load=None):
        """One-sided small-signal voltage noise in V/√Hz, referred to output and input."""
        supported = {Resistor_cls, Capacitor, Inductor, VoltageSource, VoltageSourceAC,
                     CurrentSource, Diode, BJT, MOSFET}
        if any(type(part) not in supported for part in components):
            raise ValueError('Noise analysis supports linear RLC, diodes, BJT, MOSFET and ideal independent sources.')
        if not np.isfinite(kelvin) or kelvin <= 0:
            raise ValueError('Noise temperature must be positive and finite.')
        frequencies = np.asarray(frequencies, dtype=float)
        if (frequencies.ndim != 1 or frequencies.size == 0
                or not np.all(np.isfinite(frequencies) & (frequencies > 0))):
            raise ValueError('Noise frequencies must be positive and finite.')
        nodes, branches, size = self._build_maps(components)
        if any(node not in nodes and node not in {'0', 'gnd', 'GND', 'ground'}
               for node in (output, reference)):
            raise ValueError('Noise measurement nodes must be in the circuit.')
        source = next((part for part in components
                       if type(part) in {VoltageSource, VoltageSourceAC} and part.name == input_source), None)
        if source is None:
            raise ValueError('Select an independent voltage source for input-referred noise.')
        resistors = {part.name: part for part in components if type(part) is Resistor_cls}
        ground = {'0', 'gnd', 'GND', 'ground'}

        def terminals(a, b):
            return {'0' if node in ground else node for node in (a, b)}

        if source_resistor is not None:
            resistor = resistors.get(source_resistor)
            if (resistor is None or resistor.R <= 0
                    or len(terminals(source.n_pos, source.n_neg) & terminals(resistor.n1, resistor.n2)) != 1
                    or len(terminals(resistor.n1, resistor.n2)) != 2):
                raise ValueError('Choose a positive source resistor connected to one terminal of the input voltage source.')
        if noiseless_load is not None:
            load = resistors.get(noiseless_load)
            if (source_resistor is None or load is None or noiseless_load == source_resistor
                    or terminals(load.n1, load.n2) != terminals(output, reference)):
                raise ValueError('Choose an output load connected across the output and reference nodes.')
        netlist = prepare_netlist(components, nodes, branches, size, AC)
        measurement = (nodes.get(output, netlist.size), nodes.get(reference, netlist.size))
        if measurement[0] == measurement[1]:
            raise ValueError('Choose different output and reference nodes for noise analysis.')
        bias = np.zeros(netlist.size)
        voltage = self._small_signal_bias(components, nodes)
        if voltage is not None:
            bias[:len(nodes)] = voltage
        try:
            def solve(omega):
                matrix, _ = netlist.assemble(AC, omega, solution=bias)
                return noise_sample(matrix, netlist, bias, omega, measurement,
                                    netlist.branches[input_source], kelvin, source_resistor, noiseless_load)

            spectrum = run_ac_sweep(frequencies, 3, solve).real
            output, referred = spectrum[:, 0].copy(), spectrum[:, 1].copy()
            return {'output': output, 'input': referred,
                    'output_rms': noise_band_rms(frequencies, output),
                    'input_rms': noise_band_rms(frequencies, referred),
                    'noise_figure_db': spectrum[:, 2].copy() if source_resistor is not None else None}
        finally:
            netlist.sync()

    def solve_ac_single(self, components: List[Component],
                        frequency: float) -> Dict:
        """
        Análisis AC a una frecuencia fija. Calcula fasores nodales,
        corrientes de rama y potencias (real, reactiva, aparente) por
        componente y para el circuito total.

        Returns:
            {
              'success': bool,
              'frequency': float,
              'voltages':  {'nodo': complex (fasor Vrms), ...},
              'currents':  {'comp': complex (fasor Irms), ...},
              'powers':    {'comp': {'P': W, 'Q': VAR, 'S': VA, 'fp': float}, ...},
              'total':     {'P': W, 'Q': VAR, 'S': VA, 'fp': float, 'fp_type': str},
              'error': str | None
            }
        """
        netlist = None
        try:
            omega = 2 * np.pi * frequency
            node_map, branch_map, size = self._build_maps(components)
            n_nodes = len(node_map)

            ac_branch     = [c for c in components
                             if c.needs_branch() and not isinstance(c, Inductor)]
            ac_branch_idx = {c.name: n_nodes + i for i, c in enumerate(ac_branch)}

            netlist = prepare_netlist(components, node_map, branch_map, size, AC)
            bias = self._small_signal_bias(components, node_map)
            G, I_vec = self._ac_assembly(netlist, omega, bias)

            # Reutilizar LU si está en caché — la huella INCLUYE los valores
            # de los componentes, así que cambiar (p.ej.) el wiper de un
            # potenciómetro fuerza re-factorización.
            topo_key = _circuit_fingerprint(components)
            x = self._solve_ac_matrix(topo_key, omega, G, I_vec, limit_cache=True)

            voltages: Dict[str, complex] = {n: complex(x[i]) for n, i in node_map.items()}
            voltages['0'] = 0.0 + 0.0j

            branch_currents: Dict[str, complex] = {
                name: complex(x[idx]) for name, idx in ac_branch_idx.items()
                if idx < len(x)
            }

            # ── Potencias por componente ──────────────────────────────────
            powers: Dict[str, Dict] = {}

            def V_node(n: str) -> complex:
                return voltages.get(n, 0.0 + 0.0j)

            def _power_entry(S: complex) -> Dict:
                P  = S.real
                Q  = S.imag
                Sm = abs(S)
                fp = P / Sm if Sm > 1e-12 else 0.0
                return {'P': P, 'Q': Q, 'S': Sm, 'fp': fp}

            for c in components:
                n1 = getattr(c, 'n1',    getattr(c, 'n_pos', None))
                n2 = getattr(c, 'n2',    getattr(c, 'n_neg', None))
                if n1 is None or n2 is None:
                    continue

                V1    = V_node(n1)
                V2    = V_node(n2)
                Vcomp = V1 - V2

                if c.name in branch_currents:
                    Icomp = branch_currents[c.name]
                elif isinstance(c, Resistor_cls):
                    Icomp = Vcomp / c.R if c.R != 0 else 0.0
                elif isinstance(c, Capacitor):
                    Icomp = Vcomp * (1j * omega * c.C)
                elif isinstance(c, Inductor):
                    Y     = 1.0 / (1j * omega * c.L) if omega != 0 else 0.0
                    Icomp = Vcomp * Y
                elif isinstance(c, Impedance):
                    Icomp = Vcomp / c.Z if abs(c.Z) > 1e-12 else 0.0
                else:
                    continue

                S = Vcomp * Icomp.conjugate()
                powers[c.name] = _power_entry(S)

            # ── Potencia total ────────────────────────────────────────────
            P_total = Q_total = 0.0
            for c in components:
                if isinstance(c, VoltageSourceAC) and c.name in branch_currents:
                    V_src  = V_node(c.n_pos) - V_node(c.n_neg)
                    I_src  = branch_currents[c.name]
                    S_src  = V_src * I_src.conjugate()
                    P_total += S_src.real
                    Q_total += S_src.imag

            if abs(P_total) < 1e-12 and abs(Q_total) < 1e-12:
                for name, pw in powers.items():
                    P_total += pw['P']
                    Q_total += pw['Q']

            if P_total < 0:
                P_total = -P_total
                Q_total = -Q_total

            S_total = complex(P_total, Q_total)
            Sm      = abs(S_total)
            fp      = P_total / Sm if Sm > 1e-12 else 0.0
            fp_type = ('inductive'  if Q_total > 0
                       else 'capacitive' if Q_total < 0
                       else 'unity')

            total = {'P': P_total, 'Q': Q_total, 'S': Sm, 'fp': fp, 'fp_type': fp_type}

            return {
                'success':   True,
                'error':     None,
                'frequency': frequency,
                'voltages':  voltages,
                'currents':  branch_currents,
                'powers':    powers,
                'total':     total,
            }

        except np.linalg.LinAlgError as e:
            return {'success': False, 'error': f'Singular system: {e}',
                    'voltages': {}, 'currents': {}, 'powers': {}, 'total': {}}
        except Exception as e:
            return {'success': False, 'error': str(e),
                    'voltages': {}, 'currents': {}, 'powers': {}, 'total': {}}
        finally:
            if netlist is not None:
                netlist.sync()


    def correct_power_factor(self, total: Dict,
                              frequency: float,
                              fp_target: float = 1.0,
                              connection: str = 'parallel',
                              target_type: str = 'auto') -> Dict:
        """
        Calcula la reactancia correctora de FP.

        Dado el triángulo de potencia actual (P, Q, S, fp) y un fp objetivo,
        determina el valor de C o L a colocar en paralelo con la carga.

        Args:
            total:        diccionario con P, Q, S, fp (resultado de solve_ac).
            frequency:    frecuencia de la red en Hz.
            fp_target:    factor de potencia objetivo en (0, 1].
            connection:   'parallel' (única topología soportada por ahora).
            target_type:  signo deseado del Q resultante:
                'auto'        → conserva el dominio original (default).
                              Carga inductiva (Q>0) → compensa con capacitor
                              y deja resultado inductivo.
                              Carga capacitiva (Q<0) → compensa con inductor
                              y deja resultado capacitivo.
                'inductive'   → fuerza Q_new > 0 (resultado inductivo).
                              Permite cruzar de capacitivo a inductivo.
                'capacitive'  → fuerza Q_new < 0 (resultado capacitivo).
                              Permite cruzar de inductivo a capacitivo.

        Returns:
            {
              'type':         'capacitor' | 'inductor',
              'value':        valor en F o H (normalizado a Vrms=1 V),
              'Q_corr':       |ΔQ| compensado (VAR),
              'Q_new':        nuevo Q tras la corrección,
              'fp_new':       FP resultante,
              'fp_type_new':  'inductivo' | 'capacitivo' | 'unitario',
              'formula':      fórmula usada,
              'note':         observación de escala con Vrms,
              'target_type':  el target_type efectivo,
            }
        """
        import math
        P = total.get('P', 0.0)
        Q = total.get('Q', 0.0)

        if abs(P) < 1e-12:
            return {'error': 'Zero active power — PF cannot be corrected'}

        omega = 2 * math.pi * frequency
        if omega <= 0:
            return {'error': 'Invalid frequency for PF correction'}

        # ── Magnitud del Q objetivo a partir del fp objetivo ─────────────
        fp_clip    = max(0.01, min(abs(fp_target), 1.0))
        phi_target = math.acos(fp_clip)
        Q_mag      = abs(P) * math.tan(phi_target)   # ≥ 0

        # ── Signo del Q objetivo según el tipo deseado ───────────────────
        tt = (target_type or 'auto').lower()
        if tt == 'inductive':
            Q_target = +Q_mag                 # resultado inductivo (Q>0)
        elif tt == 'capacitive':
            Q_target = -Q_mag                 # resultado capacitivo (Q<0)
        else:
            # Auto: conserva el signo del Q actual
            if Q > 0:
                Q_target = +Q_mag
            elif Q < 0:
                Q_target = -Q_mag
            else:
                Q_target = 0.0
            tt = 'auto'

        # ── ΔQ: positivo → quitar Q (capacitor); negativo → añadir Q (inductor)
        delta_Q = Q - Q_target

        if abs(delta_Q) < 1e-12:
            return {'error': 'No correction is required — PF already matches the target'}

        if delta_Q > 0:
            # Sobra Q inductivo (o falta capacitivo) → CAPACITOR en paralelo
            # Q_C = -V²·ω·C  →  C = ΔQ / (V²·ω) con Vrms=1 V (normalizado)
            comp_type  = 'capacitor'
            formula    = 'C = ΔQ / (V² · ω)'
            value_norm = delta_Q / omega
            note = ('Multiply C by (1/Vrms²) using your actual line voltage. '
                    'E.g., for Vrms=120V → C_real = C_norm / 120²')
        else:
            # Hace falta más Q inductivo → INDUCTOR en paralelo
            # Q_L = V²/(ω·L)  →  L = V² / (|ΔQ|·ω)
            comp_type  = 'inductor'
            formula    = 'L = V² / (|ΔQ| · ω)'
            value_norm = 1.0 / (omega * abs(delta_Q))
            note = ('Multiply L by Vrms² using your actual line voltage. '
                    'E.g., for Vrms=120V → L_real = L_norm · 120²')

        Q_new       = Q_target
        S_new       = math.sqrt(P*P + Q_new*Q_new)
        fp_new      = abs(P) / S_new if S_new > 1e-12 else 1.0
        fp_type_new = ('inductive'  if Q_new >  1e-9
                       else 'capacitive' if Q_new < -1e-9
                       else 'unity')

        return {
            'type':         comp_type,
            'value':        value_norm,
            'Q_corr':       abs(delta_Q),
            'Q_new':        Q_new,
            'fp_new':       fp_new,
            'fp_type_new':  fp_type_new,
            'formula':      formula,
            'note':         note,
            'target_type':  tt,
        }

    # ──────────────────────────────────────────────
    # Transitorio con timestep adaptativo
    # ──────────────────────────────────────────────

    def solve_transient(self, components: List[Component],
                        t_stop: float, dt: float,
                        method: str = 'trapezoidal',
                        adaptive: bool = True,
                        tol_abs: float = 1e-6,
                        tol_rel: float = 1e-3,
                        dt_min: float = None,
                        dt_max: float = None,
                        t_start: float = 0.0,
                        nr_tol: float = 1e-5,
                        nr_max_iter: int = 25,
                        initial_state: Optional[Dict] = None,
                        max_steps: int = None,
                        max_runtime_s: float = None) -> Dict:
        """
        Análisis transitorio con:

        - Modelo compañero trapezoidal para C y L (sin atajo solo-nodal —
          el sistema se resuelve con corrientes de rama incluidas).
        - Fuentes con `stamp_transient(t)`: la VAC produce v(t) = Vpeak·sin(ωt+φ).
        - Newton-Raphson anidado por paso para Diodo/BJT/MOSFET (con damping
          y limitación de voltajes de juntura).
        - Timestep adaptativo opcional comparando trapezoidal vs Euler.

        Args:
            t_stop:        duración a simular (segundos, relativa a t_start)
            dt:            paso de tiempo inicial
            method:        'trapezoidal' o 'euler'
            adaptive:      ajustar dt según LTE estimado
            tol_abs/rel:   tolerancia LTE
            dt_min/max:    cotas de paso adaptativo
            t_start:       tiempo absoluto inicial (default 0)
            nr_tol:        tolerancia de Newton-Raphson para no-lineales
            nr_max_iter:   máximo iteraciones NR por paso
            initial_state: dict {'x', 'cap_states', 'ind_states', 't'} para
                           reanudar desde un final_state previo. Si se da,
                           se omite el cálculo del DC OP inicial. La
                           topología (componentes y nodos) DEBE ser idéntica
                           a la del estado guardado.
            max_steps:     máximo de pasos aceptados antes de devolver el
                           estado parcial (None = sin límite)
            max_runtime_s: presupuesto de CPU; devuelve estado parcial al
                           agotarse entre pasos (None = sin límite)

        Returns:
            {
              'time': np.ndarray,
              'voltages': {nodo: np.ndarray},
              'branch_currents': {nombre: np.ndarray},
              'success': bool, 'error': str|None,
              'steps': int, 'dt_stats': {...},
              'final_state': dict   # para reanudar
            }
        """
        has_nonlinear = any(isinstance(c, _NONLINEAR_TYPES) for c in components)
        netlist = None

        try:
            deadline = (time.perf_counter() + max(0.0, max_runtime_s)
                        if max_runtime_s is not None else None)
            if dt_min is None:
                dt_min = dt / 1000.0
            if dt_max is None:
                dt_max = dt * 10.0

            node_map, branch_map, size = self._build_maps(components)
            n_nodes = len(node_map)

            memory_components = [
                c for c in components if isinstance(c, (Capacitor, Inductor))
            ]

            # ── Estado inicial: o bien reanudar, o bien calcular DC OP ───
            if initial_state is not None:
                x = np.asarray(initial_state['x'], dtype=float).copy()
                if x.shape != (size,):
                    raise ValueError(
                        f"initial_state.x has shape {x.shape}, but the "
                        f"current system requires {size}. Topology changed.")
                cap_states: Dict[str, Tuple[float, float]] = dict(
                    initial_state.get('cap_states', {}))
                ind_states: Dict[str, Tuple[float, float]] = dict(
                    initial_state.get('ind_states', {}))
                # Asegurar entradas para componentes que no aparecen en estado
                for c in memory_components:
                    if isinstance(c, Capacitor) and c.name not in cap_states:
                        V_C0 = self._v_diff(c.n1, c.n2, x, node_map)
                        cap_states[c.name] = (V_C0, 0.0)
                    elif isinstance(c, Inductor) and c.name not in ind_states:
                        bidx = branch_map.get(c.name)
                        i_L0 = float(x[bidx]) if bidx is not None else 0.0
                        ind_states[c.name] = (i_L0, 0.0)
            else:
                x = self._initial_state_transient(
                    components, node_map, branch_map, size, t_start)

                # Estados de elementos con memoria (modelo compañero trapezoidal)
                #   capacitor: (V_C(t), i_C(t))
                #   inductor:  (i_L(t), V_L(t)) — V_L medido en dirección de i_k
                cap_states = {}
                ind_states = {}
                for c in memory_components:
                    if isinstance(c, Capacitor):
                        V_C0 = self._v_diff(c.n1, c.n2, x, node_map)
                        cap_states[c.name] = (V_C0, 0.0)
                    elif isinstance(c, Inductor):
                        bidx = branch_map.get(c.name)
                        i_L0 = float(x[bidx]) if bidx is not None else 0.0
                        ind_states[c.name] = (i_L0, 0.0)

            times_list   = [t_start]
            samples = [x.copy()]

            def traces():
                history = np.asarray(samples)
                return {
                    'time': np.array(times_list),
                    'voltages': {node: history[:, idx].copy() for node, idx in node_map.items()},
                    'branch_currents': {name: history[:, idx].copy() for name, idx in branch_map.items()},
                }

            dt_list: List[float] = []

            netlist = prepare_netlist(components, node_map, branch_map, size,
                                      TRAP, cap_states, ind_states, initial_solution=x)

            # Fixed-step linear circuits reuse a factor until dt changes.
            factor = None
            factor_dt = None
            cache_lu = not has_nonlinear and not adaptive

            def solve_step(t, step_dt, solution, integration):
                nonlocal factor, factor_dt
                mode = BE if integration == 'backward_euler' else TRAP
                matrix, rhs = netlist.assemble(mode, t, step_dt, solution)
                _apply_gmin(matrix, node_map)
                try:
                    if cache_lu and rhs.size:
                        if factor is None or factor_dt != step_dt:
                            factor = factor_real_dense(matrix)
                            factor_dt = step_dt
                        if factor is not None:
                            return factor.solve(rhs)
                    return _solve_linear(matrix, rhs)
                except np.linalg.LinAlgError:
                    return None

            def accept(t_new, step_dt, solution):
                netlist.accept(solution, step_dt)
                dt_list.append(step_dt)
                times_list.append(t_new)
                samples.append(solution.copy())

            pending = initial_state.get('pending_transient') if initial_state else None
            error, pending = run_transient(
                x, start=t_start, duration=t_stop, dt=dt, dt_min=dt_min, dt_max=dt_max,
                nodes=n_nodes, max_steps=max_steps, deadline=deadline, nonlinear=has_nonlinear,
                max_nr=nr_max_iter, nr_tol=nr_tol, estimate_lte=adaptive and method == 'trapezoidal',
                tol_abs=tol_abs, tol_rel=tol_rel, prepare=netlist.prepare, solve=solve_step,
                accept=accept, pending=pending)
            if error is not None:
                return {'success': False, 'error': error, **traces()}

            dt_arr   = np.array(dt_list) if dt_list else np.array([dt])
            dt_stats = {
                'min':  float(dt_arr.min()),
                'max':  float(dt_arr.max()),
                'mean': float(dt_arr.mean()),
            }

            if netlist is not None:
                netlist.sync()
                netlist = None
            final_state = {
                't': times_list[-1],
                'x': x.copy(),
                'cap_states': dict(cap_states),
                'ind_states': dict(ind_states),
            }
            if pending is not None:
                final_state['pending_transient'] = pending

            return {
                'success':  True,
                **traces(),
                'error':    None,
                'steps':    len(dt_list),
                'dt_stats': dt_stats,
                'final_state': final_state,
            }

        except Exception as e:
            return {'success': False, 'error': str(e),
                    'time': np.array([]), 'voltages': {},
                    'branch_currents': {}}
        finally:
            if netlist is not None:
                netlist.sync()

    # ──────────────────────────────────────────────
    # Auxiliares de transitorio
    # ──────────────────────────────────────────────

    def _v_diff(self, n1: str, n2: str, x: np.ndarray, node_map: dict) -> float:
        """V(n1) - V(n2) leyendo del vector solución (GND = 0)."""
        v1 = float(x[node_map[n1]]) if n1 in node_map else 0.0
        v2 = float(x[node_map[n2]]) if n2 in node_map else 0.0
        return v1 - v2

    def transient_voltage_seed(self, components, node, delta):
        node_map, branches, size = self._build_maps(components)
        x = self._initial_state_transient(components, node_map, branches, size, 0)
        x[node_map[node]] += delta
        return {"t": 0.0, "x": x}

    def _initial_state_transient(self, components, node_map, branch_map,
                                 size: int, t_start: float) -> np.ndarray:
        """
        Estado inicial: DC sustituyendo cada VAC por una fuente DC
        de valor v(t_start). Esto da un punto de partida físicamente
        razonable y evita el "encendido golpe" que destruye la
        convergencia de NR cuando arrancamos en t=0 con VAC=0.
        """
        from .components import VoltageSource as _VS
        dc_comps = []
        for c in components:
            if isinstance(c, VoltageSourceAC):
                v_t = c.waveform_at(t_start)
                vs = _VS(c.name, c.n_pos, c.n_neg, v_t)
                dc_comps.append(vs)
            else:
                dc_comps.append(c)

        dc = self.solve_dc(dc_comps, update_relay_state=False)
        x  = np.zeros(size)
        if dc.get('success'):
            for node, idx in node_map.items():
                x[idx] = float(dc.get('voltages', {}).get(node, 0.0))
            for cname, idx in branch_map.items():
                x[idx] = float(dc.get('branch_currents', {}).get(cname, 0.0))
        return x

    def _build_maps(self, components: List[Component]) -> Tuple[Dict, Dict, int]:
        """
        Construye:
          node_map:   {nombre_nodo: índice_fila}  (excluye GND=0)
          branch_map: {nombre_componente: índice_fila}  para fuentes de voltaje
        """
        nodes = set()
        all_node_attrs = [
            'n1', 'n2', 'n_pos', 'n_neg',
            'n_a', 'n_k',
            'n_p1', 'n_p2', 'n_s1', 'n_s2',
            'n_base', 'n_collector', 'n_emitter', 'n_b', 'n_c', 'n_e',
            'n_gate', 'n_drain', 'n_source', 'n_g', 'n_d', 'n_s',
            'n_p', 'n_n', 'n_out',
            'gnd', 'trig', 'out', 'reset', 'ctrl', 'thresh', 'disch', 'vcc',
            'com', 'on1', 'on2',
            'com_a', 'a1', 'a2', 'com_b', 'b1', 'b2',
            'coil_p', 'coil_n', 'no',
        ]
        for c in components:
            for attr in all_node_attrs:
                if hasattr(c, attr):
                    nodes.add(getattr(c, attr))

        gnd_names = {'0', 'gnd', 'GND', 'ground'}
        nodes -= gnd_names

        node_map = {n: i for i, n in enumerate(sorted(nodes))}
        n_nodes  = len(node_map)

        branch_components = [c for c in components if c.needs_branch()]
        branch_map = {c.name: n_nodes + i for i, c in enumerate(branch_components)}

        size = n_nodes + len(branch_components)
        return node_map, branch_map, size

    def _parse_result(self, x, node_map, branch_map, components) -> Dict:
        """Convierte el vector solución en un diccionario legible."""
        voltages = {node: float(x[idx]) for node, idx in node_map.items()}
        voltages['0'] = 0.0

        branch_currents = {}
        for comp_name, idx in branch_map.items():
            branch_currents[comp_name] = float(x[idx])

        return {
            'success': True,
            'error':   None,
            'voltages': voltages,
            'branch_currents': branch_currents,
            'raw': x,
        }
