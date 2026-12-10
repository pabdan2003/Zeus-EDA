"""Catalog presets for named analog components."""
from dataclasses import dataclass


@dataclass(frozen=True)
class AnalogPart:
    symbol: str
    reference: str
    value: float
    unit: str


# Minimum supply span and nominal lower / upper output headroom.
OP_AMPS = {
    'LM741': (20.0, 2.0, 2.0),
    'TL081': (4.5, 1.5, 1.5),
    'LM321': (3.0, 0.02, 1.5),
}
# Minimum supply, output at 0 °C, and modeled temperature limits.
VOLTAGE_SENSORS = {
    'LM35': (4.0, 0.0, 0.0, 150.0),
    'TMP36': (2.7, 0.5, -40.0, 125.0),
}
TEMPERATURE_RANGES = {
    'PT100': (-200.0, 850.0),
    **{kind: params[2:] for kind, params in VOLTAGE_SENSORS.items()},
}
ANALOG_PARTS = {
    'LM741': AnalogPart('TL082', 'U', 2e5, 'V/V'),
    'TL081': AnalogPart('TL082', 'U', 2e5, 'V/V'),
    'LM321': AnalogPart('TL082', 'U', 1e5, 'V/V'),
    '2N3904': AnalogPart('BJT_NPN', 'Q', 150.0, 'hFE'),
    'MMBT3904': AnalogPart('BJT_NPN', 'Q', 150.0, 'hFE'),
    '2N3906': AnalogPart('BJT_PNP', 'Q', 120.0, 'hFE'),
    'MMBT3906': AnalogPart('BJT_PNP', 'Q', 120.0, 'hFE'),
    '2N7002': AnalogPart('NMOS', 'Q', 0.04, 'A/V²'),
    'PT100': AnalogPart('R', 'RT', 25.0, '°C'),
    'LM35': AnalogPart('TEMP_SENSOR', 'U', 25.0, '°C'),
    'TMP36': AnalogPart('TEMP_SENSOR', 'U', 25.0, '°C'),
}


def symbol_type(component_type: str) -> str:
    part = ANALOG_PARTS.get(component_type)
    return part.symbol if part else component_type
