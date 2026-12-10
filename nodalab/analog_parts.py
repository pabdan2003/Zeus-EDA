"""Catalog presets for named analog components."""
from dataclasses import dataclass
from math import exp


@dataclass(frozen=True)
class AnalogPart:
    symbol: str
    reference: str
    value: float
    unit: str


@dataclass(frozen=True)
class DiodePreset:
    saturation_current: float
    ideality: float
    series_resistance: float
    # Vz, test current, and dynamic resistance at the test current.
    breakdown: tuple[float, float, float] | None = None

    @property
    def reverse_knee(self) -> float:
        if self.breakdown is None:
            return 0.0
        voltage, current, resistance = self.breakdown
        return voltage - current * resistance


# Nominal forward fits at room temperature. Source data in docs/component-library.md.
DIODE_MODELS = {
    '1N4148': DiodePreset(2.5e-9, 1.8, 0.65),
    '1N4007': DiodePreset(1.5e-9, 1.9, 0.10),
    'BAT54': DiodePreset(2e-7, 1.1, 2.2),
    'SS14': DiodePreset(1e-5, 1.15, 0.12),
    '1N4728A': DiodePreset(1e-9, 1.8, 0.2, (3.3, 0.076, 10.0)),
    '1N4733A': DiodePreset(1e-9, 1.8, 0.2, (5.1, 0.049, 7.0)),
    '1N4736A': DiodePreset(1e-9, 1.8, 0.2, (6.8, 0.037, 3.5)),
    '1N4742A': DiodePreset(1e-9, 1.8, 0.2, (12.0, 0.021, 9.0)),
}

# NTCLE100E3 nominal resistance at 25 °C and B(25/85) in kelvin.
NTC_MODELS = {
    'NTCLE100E3103JB0': (10_000.0, 3977.0),
    'NTCLE100E3104JB0': (100_000.0, 4190.0),
}

# Minimum supply span and nominal lower / upper output headroom.
OP_AMPS = {
    'LM741': (20.0, 2.0, 2.0),
    'TL081': (4.5, 1.5, 1.5),
    'LM321': (3.0, 0.02, 1.5),
}
# Minimum supply, output at 0 °C, slope in V/°C, and modeled temperature limits.
VOLTAGE_SENSORS = {
    'LM35': (4.0, 0.0, 0.010, 0.0, 150.0),
    'TMP36': (2.7, 0.5, 0.010, -40.0, 125.0),
    'TMP37': (2.7, 0.0, 0.020, 5.0, 100.0),
}
RTD_RESISTANCES = {'PT100': 100.0, 'PT1000': 1000.0}
# Nominal output, typical dropout and quiescent current (V, V, A).
FIXED_REGULATORS = {
    '7805': (5.0, 2.0, 0.006),
    '7812': (12.0, 2.0, 0.006),
    '7912': (-12.0, 1.1, 0.003),
}
TRANSFORMERS = ('XFMR', 'XFMR_CT')
CAPACITOR_TYPES = ('C', 'C_ELECTROLYTIC', 'C_CERAMIC')
TEMPERATURE_RANGES = {
    **dict.fromkeys(RTD_RESISTANCES, (-200.0, 850.0)),
    **dict.fromkeys(NTC_MODELS, (-40.0, 125.0)),
    **{kind: params[-2:] for kind, params in VOLTAGE_SENSORS.items()},
}
ANALOG_PARTS = {
    **{kind: AnalogPart('REGULATOR', 'U', spec[0], 'V')
       for kind, spec in FIXED_REGULATORS.items()},
    'C_ELECTROLYTIC': AnalogPart('C_ELECTROLYTIC', 'C', 2200e-6, 'F'),
    'C_CERAMIC': AnalogPart('C', 'C', 100e-9, 'F'),
    'XFMR_CT': AnalogPart('XFMR_CT', 'T', 120.0, 'V'),
    'LM741': AnalogPart('TL082', 'U', 2e5, 'V/V'),
    'TL081': AnalogPart('TL082', 'U', 2e5, 'V/V'),
    'LM321': AnalogPart('TL082', 'U', 1e5, 'V/V'),
    '2N3904': AnalogPart('BJT_NPN', 'Q', 150.0, 'hFE'),
    'MMBT3904': AnalogPart('BJT_NPN', 'Q', 150.0, 'hFE'),
    '2N3906': AnalogPart('BJT_PNP', 'Q', 120.0, 'hFE'),
    'MMBT3906': AnalogPart('BJT_PNP', 'Q', 120.0, 'hFE'),
    'BC547B': AnalogPart('BJT_NPN', 'Q', 290.0, 'hFE'),
    'BC557B': AnalogPart('BJT_PNP', 'Q', 290.0, 'hFE'),
    'BC847B': AnalogPart('BJT_NPN', 'Q', 290.0, 'hFE'),
    'BC857B': AnalogPart('BJT_PNP', 'Q', 290.0, 'hFE'),
    **{kind: AnalogPart('D', 'D', model.saturation_current, 'A')
       for kind, model in DIODE_MODELS.items()},
    **dict.fromkeys(NTC_MODELS, AnalogPart('R', 'RT', 25.0, '°C')),
    '2N7002': AnalogPart('NMOS', 'Q', 0.04, 'A/V²'),
    **dict.fromkeys(RTD_RESISTANCES, AnalogPart('R', 'RT', 25.0, '°C')),
    **dict.fromkeys(VOLTAGE_SENSORS, AnalogPart('TEMP_SENSOR', 'U', 25.0, '°C')),
}


def ntc_resistance(kind: str, temperature: float) -> float:
    nominal, beta = NTC_MODELS[kind]
    cold, hot = TEMPERATURE_RANGES[kind]
    kelvin = 273.15 + max(cold, min(hot, temperature))
    return nominal * exp(beta * (1 / kelvin - 1 / 298.15))


def symbol_type(component_type: str) -> str:
    part = ANALOG_PARTS.get(component_type)
    return part.symbol if part else component_type
