"""
Modelos de componentes para el motor MNA.

Estas clases describen los componentes y exponen sus parámetros a la UI.
El núcleo Rust ensambla sus ecuaciones MNA.

Convenciones globales del motor
-------------------------------
Nodos
    Los nodos son strings arbitrarios. El nodo "0" (cero) es siempre
    masa (GND, 0 V de referencia). Cualquier otro literal sirve como
    nombre de nodo ("in", "out", "n1", "A", "Vcc", etc.).

Unidades
    Todas las magnitudes están en SI sin prefijos: V, A, Ω, F, H, s, Hz.
    El parseo de "1k", "10u", "2.2n" lo hace la UI antes de instanciar.

Convención de signos
    · VoltageSource(n_pos, n_neg, V) y VoltageSourceAC: V positivo
      significa V(n_pos) − V(n_neg) = +V.
    · CurrentSource(n_pos, n_neg, I): convención SPICE — I positivo
      bombea corriente internamente desde n_pos hacia n_neg, así que
      EXTERNAMENTE la corriente sale por n_neg y entra por n_pos. Ver
      docstring de la clase para el ejemplo numérico.
    · Diodo / LED: ánodo a n_a, cátodo a n_k. Conducción cuando
      V(n_a) − V(n_k) > Vf.
    · BJT y MOSFET: la clase normaliza internamente para que las
      ecuaciones de NMOS/NPN sigan siendo válidas en PMOS/PNP por
      multiplicación de signo. Los `operating_point` devuelven los
      voltajes con el signo "físico" del usuario, no el interno.

Las fuentes de voltaje, inductores, operacionales y transformadores fijan
`needs_branch()` cuando MNA requiere una incógnita adicional.
"""
from dataclasses import dataclass, field
import numpy as np
from scipy.special import expit, wrightomega


# ──────────────────────────────────────────────
# Clase base
# ──────────────────────────────────────────────
class Component:
    """Interfaz base para todos los componentes."""
    _id_counter = 0

    def __init__(self, name: str):
        self.name = name
        Component._id_counter += 1
        self.id = Component._id_counter


    def needs_branch(self) -> bool:
        """True si el componente requiere variable de rama (ej: fuente de voltaje)."""
        return False


# ──────────────────────────────────────────────
# Resistencia
# ──────────────────────────────────────────────
class Resistor(Component):
    """
    R entre nodos n1 y n2.
    Estampa conductancia G = 1/R en la submatriz nodal.
    """
    def __init__(self, name: str, n1: str, n2: str, resistance: float):
        super().__init__(name)
        self.n1 = n1
        self.n2 = n2
        self.R = resistance


class Switch(Component):
    """Interruptor ideal resistivo; abierto=1 GΩ, cerrado=1 mΩ."""
    def __init__(self, name, n1, n2, closed=False):
        super().__init__(name); self.n1, self.n2, self.closed = n1, n2, closed


class SPDT(Component):
    """Conmutador: COM se une a NC (position=0) o NO (position=1)."""
    def __init__(self, name, com, nc, no, position=False):
        super().__init__(name); self.name, self.com, self.nc, self.no, self.position = name, com, nc, no, position


class SPDT3(Component):
    """Conmutador de tres posiciones: ON 1, OFF y ON 2."""
    def __init__(self, name, com, on1, on2, position=0):
        super().__init__(name)
        self.name, self.com, self.on1, self.on2 = name, com, on1, on2
        self.position = max(-1, min(1, int(position)))


class DPDT(Component):
    """Conmutador de dos polos y dos posiciones; ambos polos conmutan juntos."""
    def __init__(self, name, com_a, a1, a2, com_b, b1, b2, position=False):
        super().__init__(name)
        self.name = name
        self.com_a, self.a1, self.a2 = com_a, a1, a2
        self.com_b, self.b1, self.b2 = com_b, b1, b2
        self.position = bool(position)


class Relay(Component):
    """Relé con bobina resistiva y contacto NO con histéresis."""
    def __init__(self, name, coil_p, coil_n, com, no, coil_r=100.0,
                 threshold=3.0, release_threshold=None):
        super().__init__(name)
        self.name = name
        self.coil_p, self.coil_n, self.com, self.no = coil_p, coil_n, com, no
        self.coil_r = coil_r
        self.threshold = threshold
        self.release_threshold = (
            threshold * 0.6 if release_threshold is None else release_threshold)
        self.active = False


# ──────────────────────────────────────────────
# Fuente de voltaje independiente
# ──────────────────────────────────────────────
class VoltageSource(Component):
    """
    Fuente de voltaje ideal entre n_pos y n_neg.
    Requiere variable de rama (corriente de la fuente).
    Estampa en las filas/columnas extra de la matriz MNA.
    """
    def __init__(self, name: str, n_pos: str, n_neg: str, voltage: float, *, ac_voltage=None):
        super().__init__(name)
        self.n_pos = n_pos
        self.n_neg = n_neg
        self.V = voltage
        self.ac_voltage = voltage if ac_voltage is None else ac_voltage

    def needs_branch(self) -> bool:
        return True


# ──────────────────────────────────────────────
# Fuente de corriente independiente
# ──────────────────────────────────────────────
class CurrentSource(Component):
    """
    Fuente de corriente independiente — convención SPICE.

    Para CurrentSource(n_pos, n_neg, I) con I positivo:
        · La fuente bombea I amperios INTERNAMENTE desde n_pos hacia n_neg.
        · Externamente (a través del circuito) la corriente vuelve de n_neg
          a n_pos. Es decir: en el lado externo, la corriente SALE por n_neg
          y ENTRA por n_pos.

    Consecuencia práctica en KCL:
        · En n_pos la fuente CONSUME I amperios   → I[n_pos] -= I_val
        · En n_neg la fuente INYECTA I amperios   → I[n_neg] += I_val

    Esto importa al interpretar resultados. Ejemplo: una fuente Is=2A entre
    "A" y "0" con dos resistores de 4Ω en paralelo entre A y "0" (Req=2Ω)
    da V_A = -4V, no +4V. La corriente atraviesa los resistores de "0" a
    "A" en sentido externo, y por la ley de Ohm V_A = V_0 - I·Req = -4V.
    Para obtener V_A = +4V hay que invertir los nodos: CurrentSource("Is", "0", "A", 2.0).

    Es la misma convención que usa SPICE para la directiva "Iname n+ n-".
    """
    def __init__(self, name: str, n_pos: str, n_neg: str, current: float, *, ac_current=None):
        super().__init__(name)
        self.n_pos = n_pos
        self.n_neg = n_neg
        self.I_val = current
        self.ac_current = current if ac_current is None else ac_current


# ──────────────────────────────────────────────
# Capacitor (para AC y transitorio)
# ──────────────────────────────────────────────
class Capacitor(Component):
    """
    C entre n1 y n2.
    En AC: admitancia Y = jωC
    En transitorio: se maneja con integración numérica (ver solver)
    """
    def __init__(self, name: str, n1: str, n2: str, capacitance: float):
        super().__init__(name)
        self.n1 = n1
        self.n2 = n2
        self.C = capacitance


class Timer555Analog(Component):
    """Modelo conductual transitorio del NE555 para astable y monoestable.

    OUT se modela con una salida de 50 Ω y DISCH con un interruptor a GND.
    Los comparadores internos conmutan a 1/3 y 2/3 de VCC (o CTRL y CTRL/2).
    """
    def __init__(self, name, gnd, trig, out, reset, ctrl, thresh, disch, vcc):
        super().__init__(name)
        self.gnd, self.trig, self.out, self.reset = gnd, trig, out, reset
        self.ctrl, self.thresh, self.disch, self.vcc = ctrl, thresh, disch, vcc
        self.q = 0


# ──────────────────────────────────────────────
# Inductor (para AC y transitorio)
# ──────────────────────────────────────────────
class Inductor(Component):
    """
    L entre n1 y n2.
    En AC: impedancia Z = jωL → admitancia Y = 1/(jωL)
    En DC: cortocircuito (fuente de voltaje V=0)
    """
    def __init__(self, name: str, n1: str, n2: str, inductance: float):
        super().__init__(name)
        self.n1 = n1
        self.n2 = n2
        self.L = inductance

    def needs_branch(self) -> bool:
        # En DC actúa como cortocircuito → necesita variable de rama
        return True


        # V = 0 → I[k] += 0 (no hace falta)


# ──────────────────────────────────────────────
# Impedancia genérica (para AC y DC)
# ──────────────────────────────────────────────
class Impedance(Component):
    """
    Impedancia genérica Z = R + jX entre n1 y n2.
    En AC: estampa admitancia Y = 1/Z (compleja).
    En DC: estampa solo la parte real como conductancia.
    """
    def __init__(self, name: str, n1: str, n2: str, Z: complex):
        super().__init__(name)
        self.n1 = n1
        self.n2 = n2
        self.Z = Z


# ──────────────────────────────────────────────
# Fuente de voltaje AC independiente

class VoltageSourceAC(Component):
    """
    Fuente de voltaje periódica.

    Por defecto es senoidal: v(t) = offset + Vpeak * sin(2π·f·t + φ).
    Si waveform='square' o 'triangle' la forma de onda cambia
    (esto se usa para modelar un generador de funciones tipo Multisim).

    Parámetros:
        n_pos, n_neg : nodos
        amplitude    : valor ingresado por el usuario (peak o RMS según `mode`)
        frequency    : frecuencia en Hz
        phase_deg    : fase en grados (default 0)
        mode         : 'peak' o 'rms'. Si 'rms', amplitude es Vrms → Vpeak = Vrms·√2
        waveform     : 'sin' | 'square' | 'triangle'  (default 'sin')
        offset       : tensión DC sumada a la onda (V), default 0.0
        duty         : ciclo de trabajo en [0,1] (solo aplica a 'square'), default 0.5
    """
    _ALLOWED_WAVEFORMS = ('sin', 'square', 'triangle')

    def __init__(self, name: str, n_pos: str, n_neg: str,
                 amplitude: float, frequency: float,
                 phase_deg: float = 0.0, mode: str = 'rms',
                 waveform: str = 'sin', offset: float = 0.0,
                 duty: float = 0.5):
        super().__init__(name)
        self.n_pos      = n_pos
        self.n_neg      = n_neg
        self.amplitude  = amplitude
        self.frequency  = frequency
        self.phase_deg  = phase_deg
        self.mode       = mode   # 'rms' o 'peak'
        if waveform not in self._ALLOWED_WAVEFORMS:
            waveform = 'sin'
        self.waveform   = waveform
        self.offset     = float(offset)
        self.duty       = max(0.0, min(1.0, float(duty)))

    @property
    def Vpeak(self) -> float:
        """Amplitud de pico."""
        if self.mode == 'rms':
            return self.amplitude * (2 ** 0.5)
        return self.amplitude

    @property
    def Vrms(self) -> float:
        """Valor RMS."""
        if self.mode == 'rms':
            return self.amplitude
        return self.amplitude / (2 ** 0.5)

    @property
    def phasor(self) -> complex:
        """Fasor en notación compleja: Vrms * e^(jφ)."""
        import cmath
        return self.Vrms * cmath.exp(1j * self.phase_deg * cmath.pi / 180)

    def needs_branch(self) -> bool:
        return True

    def _dc_average(self) -> float:
        """Valor medio temporal de la onda (lo que ve un análisis DC)."""
        if self.waveform == 'square':
            # v promedio = offset + Vpeak·(2·duty − 1)
            return self.offset + self.Vpeak * (2.0 * self.duty - 1.0)
        # sin y triangle son simétricas → promedio = offset
        return self.offset

    def waveform_at(self, t: float) -> float:
        """Valor instantáneo v(t) según la forma de onda configurada."""
        import math
        # Fase normalizada θ en [0, 2π)
        theta = 2.0 * math.pi * self.frequency * t + math.radians(self.phase_deg)
        if self.waveform == 'square':
            # Posición dentro del período en [0,1)
            frac = (theta / (2.0 * math.pi)) % 1.0
            v_norm = 1.0 if frac < self.duty else -1.0
            return self.offset + self.Vpeak * v_norm
        if self.waveform == 'triangle':
            # Triangular simétrica: |2·frac − 1| va de 0 a 1; escalado a [-1, +1]
            frac = (theta / (2.0 * math.pi)) % 1.0
            v_norm = 1.0 - 4.0 * abs(frac - 0.5)   # +1 en frac=0.5, −1 en frac=0,1
            return self.offset + self.Vpeak * v_norm
        # sin (default)
        return self.offset + self.Vpeak * math.sin(theta)


class Diode(Component):
    """
    Diodo con modelo de Shockley: I = Is·(exp(Vd / (n·Vt)) − 1)

    Parámetros:
        n_a:    nodo ánodo
        n_k:    nodo cátodo
        Is:     corriente de saturación (A)
                  · Diodo Si genérico  → 1e-14
                  · LED rojo ~1.8 V   → ~1e-18
                  · LED azul/blanco ~3 V → ~1e-26
        n:      factor de idealidad
                  · Diodo Si  ≈ 1.0
                  · LED       ≈ 2.0–3.0
        Vt:     voltaje térmico (default 25.85 mV a 300 K)
        Vd_init: estimado inicial del Vd en el punto de operación.
                 Importa para que Newton-Raphson arranque cerca del Vf real
                 (e.g. ~0.6 V para Si, ~1.8 V para LED rojo, ~3 V para LED blanco).
        Vd_max:  cota superior usada al evaluar la exponencial — protege
                 contra overflow numérico cuando NR lanza un Vd disparatado
                 antes de converger.  Para Si basta 1 V; los LEDs llegan a
                 ~3.5 V por lo que se sube a 5 V por defecto.
    """
    def __init__(self, name: str, n_a: str, n_k: str,
                 Is: float = 1e-14, n: float = 1.0, Vt: float = 0.02585,
                 Vd_init: float = 0.6, Vd_max: float = 5.0, *,
                 series_resistance: float = 0.0, reverse_knee: float = 0.0,
                 reverse_resistance: float = 0.0):
        super().__init__(name)
        self.n_a    = n_a
        self.n_k    = n_k
        self.Is     = Is
        self.n      = n
        self.Vt     = Vt
        self.Vd_max = Vd_max
        self.series_resistance = series_resistance
        self.reverse_knee = reverse_knee
        self.reverse_resistance = reverse_resistance
        self._Vd    = Vd_init

    def _clamp_vd(self, Vd: float) -> float:
        """Limita Vd para evitar overflow en exp()."""
        if Vd > self.Vd_max:
            return self.Vd_max
        # En reverso muy negativo, exp() → 0; lo limitamos para evitar nan.
        if Vd < -50.0:
            return -50.0
        return Vd

    def _response(self, voltage: float) -> tuple[float, float]:
        """Corriente y conductancia dinámica en los terminales."""
        thermal = self.n * self.Vt
        series = self.series_resistance
        if series:
            # Solve V = Vjunction + I·Rs without adding a hidden circuit node.
            scale = self.Is * series / thermal
            omega = wrightomega(np.log(scale) + scale + voltage / thermal)
            current = thermal / series * omega - self.Is
            conductance = omega / (series * (1 + omega))
        else:
            exponential = np.exp(self._clamp_vd(voltage) / thermal)
            current = self.Is * (exponential - 1)
            conductance = self.Is * exponential / thermal

        if self.reverse_resistance:
            # A smooth knee keeps the nominal breakdown slope usable in Newton-Raphson.
            reverse = (-voltage - self.reverse_knee) / self.Vt
            current -= self.Vt * np.logaddexp(0, reverse) / self.reverse_resistance
            conductance += expit(reverse) / self.reverse_resistance
        return current, max(conductance, 1e-12)

    # ── SPICE-style diode limiting ────────────────────────────────────────


    @property
    def operating_point(self):
        return {'Vd': self._Vd, 'Id': self._response(self._Vd)[0]}


# ──────────────────────────────────────────────
# Transistor BJT (NPN y PNP) — modelo Ebers-Moll simplificado
# ──────────────────────────────────────────────
class BJT(Component):
    """
    Transistor BJT con modelo Ebers-Moll de transporte (nivel 1).

    Terminales: n_c (colector), n_b (base), n_e (emisor)
    type_: 'NPN' o 'PNP'

    Parámetros:
        Is:   corriente de saturación (default 1e-15 A)
        Bf:   ganancia de corriente directa hFE (default 100)
        Br:   ganancia de corriente inversa (default 1)
        Vt:   voltaje térmico (default 25.85 mV)
    """
    def __init__(self, name: str, n_c: str, n_b: str, n_e: str,
                 type_: str = 'NPN',
                 Is: float = 1e-15, Bf: float = 100.0,
                 Br: float = 1.0, Vt: float = 0.02585, *, Nf=1.0, Nr=1.0, Vaf=0.0, Kf=0.0, Af=1.0,
                 Cje=0.0, Cjc=0.0, Vje=.75, Vjc=.75, Mje=.33, Mjc=.33, Fc=.5, Tf=0.0):
        super().__init__(name)
        self.n_c   = n_c
        self.n_b   = n_b
        self.n_e   = n_e
        self.type_ = type_.upper()
        self.Is    = Is
        self.Bf    = Bf
        self.Nf, self.Nr, self.Vaf = Nf, Nr, Vaf
        self.Kf, self.Af = Kf, Af
        self.Cje, self.Cjc, self.Vje, self.Vjc = Cje, Cjc, Vje, Vjc
        self.Mje, self.Mjc, self.Fc, self.Tf = Mje, Mjc, Fc, Tf
        self.Br    = Br
        self.Vt    = Vt
        self.af    = Bf / (Bf + 1.0)   # ganancia de corriente en base común (directa)
        self.ar    = Br / (Br + 1.0)   # ganancia de corriente en base común (inversa)
        # Estimados iniciales para NPN activo directo
        self._Vbe = 0.65
        self._Vbc = -5.0

    def _sign(self):
        """+1 para NPN, -1 para PNP (invierte polaridades)."""
        return 1.0 if self.type_ == 'NPN' else -1.0


    @property
    def operating_point(self):
        s    = self._sign()
        Vbe_c = min(self._Vbe, 0.85)
        Vbc_c = min(self._Vbc, 0.85)
        Ibe   = (self.Is / self.Bf) * (np.exp(Vbe_c / (self.Vt * self.Nf)) - 1.0)
        Ibc   = (self.Is / self.Br) * (np.exp(Vbc_c / (self.Vt * self.Nr)) - 1.0)
        Ic_ctrl = self.Is * (np.exp(Vbe_c / (self.Vt * self.Nf)) - np.exp(Vbc_c / (self.Vt * self.Nr)))
        early = max(0.0, 1 - self._Vbc / self.Vaf) if self.Vaf else 1.0
        Ic = s * (early * Ic_ctrl - Ibc)
        Ib = s * (Ibe + Ibc)
        Ie = -(Ic + Ib)
        Vce = s * (self._Vbe - self._Vbc)  # Vce = Vbe - Vbc para NPN
        region = ('corte' if self._Vbe < 0.5
                  else 'saturacion' if self._Vbc > 0.1
                  else 'activo')
        return {'Vbe': s * self._Vbe, 'Vce': Vce,
                'Ic':  Ic, 'Ib': Ib, 'Ie': Ie,
                'region': region}


# ──────────────────────────────────────────────
# MOSFET (NMOS y PMOS) — modelo nivel 1 (cuadrático)
# ──────────────────────────────────────────────
class MOSFET(Component):
    """
    MOSFET de enriquecimiento nivel 1 y subconjunto de nivel 3 con cuerpo unido a la fuente.

    Terminales: n_d (drain), n_g (gate), n_s (source)
    type_: 'NMOS' o 'PMOS'

    Parámetros:
        Vth:  voltaje de umbral (default 1.0 V para NMOS, -1.0 para PMOS)
        Kn:   parámetro de transconductancia W/L*μCox (default 1e-3 A/V²)
        lam:  modulación de canal λ (default 0 = sin modulación)
    """
    def __init__(self, name: str, n_d: str, n_g: str, n_s: str,
                 type_: str = 'NMOS',
                 Vth: float = None, Kn: float = 1e-3, lam: float = 0.0, *,
                 Kf=0.0, Af=1.0, length=100e-6, tox=100e-9, width=100e-6,
                 Cgso=0.0, Cgdo=0.0, Cgbo=0.0, Cbd=0.0, Pb=.8, Mj=.5, Fc=.5, level=1, theta=0.0, vmax=0.0, u0=600.0):
        super().__init__(name)
        self.n_d   = n_d
        self.n_g   = n_g
        self.n_s   = n_s
        self.type_ = type_.upper()
        self.Kn    = Kn
        self.lam   = lam
        self.Kf, self.Af, self.length, self.tox = Kf, Af, length, tox
        self.width, self.Cgso, self.Cgdo, self.Cgbo = width, Cgso, Cgdo, Cgbo
        self.Cbd, self.Pb, self.Mj, self.Fc = Cbd, Pb, Mj, Fc
        self.level, self.theta, self.vmax, self.u0 = level, theta, vmax, u0
        self._sign = 1.0 if self.type_ == 'NMOS' else -1.0
        if Vth is None:
            self.Vth = 1.0 if self.type_ == 'NMOS' else -1.0
        else:
            self.Vth = Vth
        self._Vgs = 0.0
        self._Vds = 0.0

    def _native_parameters(self):
        return (self._sign, self._sign * self.Vth, self.Kn, self.lam,
                self.level, self.theta, self.length * self.vmax / (self.u0 * 1e-4))

    def _ids_and_gm_gds(self, Vgs: float, Vds: float):
        from .native_ac import mosfet_point

        return mosfet_point(self._native_parameters(), Vgs, Vds)

    @property
    def operating_point(self):
        Vov = self._Vgs - min(0.0, self._Vds) - self._sign * self.Vth
        Ids, gm, gds = self._ids_and_gm_gds(self._Vgs, self._Vds)
        forward_gds = gds + gm if self._Vds < 0.0 else gds
        linear = forward_gds > 0.0 if self.level == 3 else abs(self._Vds) < Vov
        region = 'corte' if Vov <= 0 else ('triodo' if linear else 'saturacion')
        return {'Vgs': self._sign * self._Vgs, 'Vds': self._sign * self._Vds,
                'Ids': self._sign * Ids, 'region': region}


# ──────────────────────────────────────────────
# Op-Amp ideal (modelo macromodelo lineal)
# ──────────────────────────────────────────────
class FixedRegulator(Component):
    """Three-terminal regulator with typical dropout and nominal output."""

    def __init__(self, name, vcc, gnd, n_out, *, output, dropout, quiescent):
        super().__init__(name)
        self.vcc, self.gnd, self.n_out = vcc, gnd, n_out
        self.output, self.dropout, self.quiescent = output, dropout, quiescent

    def needs_branch(self):
        return True


class PoweredAnalogOutput(Component):
    """A nominal op-amp or analog temperature sensor with explicit supply rails."""

    def __init__(self, name, n_out, vcc, gnd, *, n_p='0', n_n='0', gain=0.0,
                 offset=0.0, minimum_supply=0.0, low_headroom=0.0, high_headroom=0.0):
        super().__init__(name)
        self.n_out, self.vcc, self.gnd = n_out, vcc, gnd
        self.n_p, self.n_n = n_p, n_n
        self.gain, self.offset = gain, offset
        self.minimum_supply = minimum_supply
        self.low_headroom, self.high_headroom = low_headroom, high_headroom


class OpAmp(Component):
    """
    Op-Amp ideal con ganancia de lazo abierto finita.

    Terminales: n_out (salida), n_p (entrada +), n_n (entrada -)
    Opcionalmente: n_vp / n_vn para rieles de alimentación (default: sin límite)

    Modelo: Vout = A * (Vp - Vn), implementado como fuente de voltaje
    controlada por voltaje (VCVS) usando variables de rama MNA.

    Parámetros:
        A:      ganancia de lazo abierto (default 1e5)
        Rin:    resistencia de entrada diferencial (default 1e12 Ω → casi ideal)
        Rout:   resistencia de salida (default 75 Ω)
    """
    def __init__(self, name: str, n_out: str, n_p: str, n_n: str,
                 n_ref: str = '0',
                 A: float = 1e5, Rin: float = 1e12, Rout: float = 75.0):
        super().__init__(name)
        self.n_out = n_out
        self.n_p   = n_p
        self.n_n   = n_n
        self.n_ref = n_ref
        self.A     = A
        self.Rin   = Rin
        self.Rout  = Rout

    def needs_branch(self) -> bool:
        # Necesita variable de rama para la VCVS interna
        return True


    @property
    def operating_point(self):
        return {'A': self.A, 'Rin': self.Rin, 'Rout': self.Rout}


# ──────────────────────────────────────────────
# Potenciómetro (resistencia variable)
# ──────────────────────────────────────────────
class Potentiometer(Component):
    """
    Potenciómetro modelado como reóstato (2 terminales) con resistencia
    variable R_eff = R_total * wiper, donde wiper ∈ [0, 1].

    En DC y AC se comporta exactamente como un Resistor con R = R_eff,
    pero permite cambiar su valor "en tiempo real" durante la simulación
    sin re-ensamblar el circuito (basta con actualizar self.wiper y volver
    a resolver).

    Atributos:
        n1, n2:   nodos
        R_total:  resistencia total entre extremos (Ω)
        wiper:    fracción del recorrido [0, 1] — 0 = corto, 1 = R_total
        R_min:    resistencia mínima (Ω) para evitar div/0 cuando wiper→0
    """
    def __init__(self, name: str, n1: str, n2: str,
                 R_total: float = 10_000.0,
                 wiper: float = 0.5,
                 R_min: float = 1e-3):
        super().__init__(name)
        self.n1      = n1
        self.n2      = n2
        self.R_total = float(R_total)
        self.wiper   = max(0.0, min(1.0, float(wiper)))
        self.R_min   = float(R_min)

    @property
    def R(self) -> float:
        """Resistencia efectiva actual."""
        return max(self.R_min, self.R_total * self.wiper)


# ──────────────────────────────────────────────
# Transformador ideal con resistencia de bobinado en DC
# ──────────────────────────────────────────────
class Transformer(Component):
    """
    Transformador ideal de dos devanados acoplados magnéticamente.

    Terminales:
        n_p1, n_p2   →  primario    (lado de entrada,  N1 vueltas)
        n_s1, n_s2   →  secundario  (lado de salida,   N2 vueltas)

    Parámetros:
        ratio:        n = N1/N2   (turns ratio)
                      → V_p / V_s = n   y   I_s / I_p = -n  (ideal)
        I_max:        corriente máxima primaria nominal (A)  — sólo informativa
        R_winding:    resistencia óhmica de cada devanado (Ω)
                      → en DC el transformador deja pasar la corriente con
                        baja resistencia en cada bobinado, pero NO la acopla
                        entre primario y secundario (un xfmr ideal no transmite DC).

    Modelo MNA:
        - DC:  cada devanado es un Resistor de R_winding entre sus 2 terminales,
               sin acoplamiento entre primario y secundario.  La rama auxiliar
               se "ancla" a 0 con G[k,k]=1 para mantener el sistema bien planteado.
        - AC:  con UNA rama auxiliar I_p (corriente primaria) basta.  La
               relación I_s = -n·I_p se impone estampando ±n en las columnas
               del nodo secundario (column k), de modo que la KCL en los
               nodos del secundario inyecta automáticamente la corriente
               -n·I_p sin necesitar otra incógnita.  La constitutiva
               V_p − n·V_s = 0 va en la fila k.
    """
    def __init__(self, name: str,
                 n_p1: str, n_p2: str,
                 n_s1: str, n_s2: str,
                 ratio: float = 1.0,
                 I_max: float = 1.0,
                 R_winding: float = 1e-3):
        super().__init__(name)
        self.n_p1      = n_p1
        self.n_p2      = n_p2
        self.n_s1      = n_s1
        self.n_s2      = n_s2
        self.ratio     = float(ratio)
        self.I_max     = float(I_max)
        self.R_winding = float(R_winding)

    def needs_branch(self) -> bool:
        # En AC necesita variable de rama (I_p).  En DC también se le asigna
        # una pero queda anclada a 0; ver `stamp` más abajo.
        return True

    # ── DC: cada devanado se comporta como una resistencia baja ──────────
            # I[branch_idx] ya es 0 → x[branch_idx] = 0

    # ── AC: ecuaciones de transformador ideal ────────────────────────────
        # I[k] = 0 (no excitación)

    # ── Transitorio: mismas ecuaciones del transformador ideal ──────────
