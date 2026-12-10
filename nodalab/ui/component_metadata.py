from __future__ import annotations

from typing import Dict, Optional, Tuple

from nodalab.analog_parts import ANALOG_PARTS, FIXED_REGULATORS, OP_AMPS, VOLTAGE_SENSORS


DEFAULT_NODE_LABELS = ('Node +', 'Node −', None)

KEYPAD_BUTTON_LABELS = (
    '1', '2', '3', 'A',
    '4', '5', '6', 'B',
    '7', '8', '9', 'C',
    '*', '0', '#', 'D',
)

COMPONENT_NODE_LABELS: Dict[str, Tuple[str, str, Optional[str]]] = {
    'R':       ('Node 1',       'Node 2',            None),
    'POT':     ('Node 1',       'Node 2 (wiper)',    None),
    'SPST':    ('Terminal 1',   'Terminal 2',         None),
    'SPDT':    ('Common (COM)', 'Normally closed (NC)', 'Normally open (NO)'),
    'SPDT3':   ('Common (COM)', 'ON 1',                'ON 2'),
    'C':       ('Node 1',       'Node 2',            None),
    'C_ELECTROLYTIC': ('Positive terminal (+)', 'Negative terminal (−)', None),
    'L':       ('Node 1',       'Node 2',            None),
    'Z':       ('Node 1',       'Node 2',            None),
    'V':       ('Node + (anode)',  'Node − (cathode)', None),
    'I':       ('Node + (output)', 'Node − (input)', None),
    'D':       ('Anode (A)',    'Cathode (K)',        None),
    'LED':     ('Anode (A)',    'Cathode (K)',        None),
    'LAMP':    ('Node +',       'Node −',             None),
    'BJT_NPN': ('Collector (C)', 'Emitter (E)',       'Base (B)'),
    'BJT_PNP': ('Collector (C)', 'Emitter (E)',       'Base (B)'),
    'NMOS':    ('Drain (D)',    'Source (S)',        'Gate (G)'),
    'PMOS':    ('Drain (D)',    'Source (S)',        'Gate (G)'),
    'OPAMP':   ('Output (OUT)', 'Input − (V−)',      'Input + (V+)'),
    # Instrumentos
    'FGEN':    ('Output + (V+)', 'Output − (V−)',    None),
    'MULTIMETER': ('Probe + (red)', 'Probe − (black)', None),
    'COMPARATOR': ('Output (Y)', 'Input 1 (A)', 'Input 2 (B)'),
    'ADC_BRIDGE': ('Node 1', 'Node 2', None),
    'DAC_BRIDGE': ('Node 1', 'Node 2', None),
    'PWM':        ('Node 1', 'Node 2', None),
}

FIVE_PIN_NODE_LABELS: Dict[str, Tuple[str, str, str, str, str]] = {
    # TL082 dual op-amp: OUT, IN−, IN+, V+, V−
    'TL082': ('Output (OUT)', 'Input − (IN−)', 'Input + (IN+)',
              'Supply V+', 'Supply V−'),
    'XFMR_CT': ('Primary + (P1)', 'Primary − (P2)',
                'Secondary + (S1)', 'Secondary − (S2)', 'Center tap (CT)'),
}

SIX_PIN_NODE_LABELS: Dict[str, Tuple[str, str, str, str, str, str]] = {
    'DPDT': ('Common A', 'A 1', 'A 2',
             'Common B', 'B 1', 'B 2'),
}

FOUR_PIN_NODE_LABELS: Dict[str, Tuple[str, str, str, str]] = {
    'RELAY':  ('Coil +', 'Coil −', 'Common (COM)', 'Normally open (NO)'),
    'XFMR':   ('Primary + (P1)', 'Primary − (P2)',
               'Secondary + (S1)', 'Secondary − (S2)'),
    'BRIDGE': ('AC1 (input ~)', 'AC2 (input ~)',
               'DC + (output +)', 'DC − (output −)'),
    # Osciloscopio: 2 canales diferenciales
    'OSC':    ('Channel A +', 'Channel A −',
               'Channel B +', 'Channel B −'),
}

VALUE_LABELS = {
    'R': 'Resistance (Ω)',
    'V': 'Voltage (V)',
    'I': 'Current (A)',
    'C': 'Capacitance (F)',
    'L': 'Inductance (H)',
    'POT': 'R total (Ω)',
    'D': 'Is — Saturation current (A)',
    'LED': 'Value (unused — Vf by color)',
    'LAMP': 'Turn-on voltage (V)',
    'SPDT3': 'Position (ON 1 / OFF / ON 2)',
    'BJT_NPN': 'hFE — Ganancia β',
    'BJT_PNP': 'hFE — Ganancia β',
    'NMOS': 'Kn — Transconductancia (A/V²)',
    'PMOS': 'Kp — Transconductancia (A/V²)',
    'OPAMP': 'A — Ganancia lazo abierto (V/V)',
    'TL082': 'A — Ganancia lazo abierto (V/V)',
    'C_ELECTROLYTIC': 'Capacitance (F)',
    'BRIDGE': 'V_f por diodo (V) — informativo',
    'FGEN': 'Amplitud (V)',
}

for part_id, part in ANALOG_PARTS.items():
    if part.symbol in COMPONENT_NODE_LABELS:
        COMPONENT_NODE_LABELS[part_id] = COMPONENT_NODE_LABELS[part.symbol]
    if part.symbol in VALUE_LABELS:
        VALUE_LABELS[part_id] = VALUE_LABELS[part.symbol]
for part_id in OP_AMPS:
    FIVE_PIN_NODE_LABELS[part_id] = FIVE_PIN_NODE_LABELS['TL082']
for part_id in VOLTAGE_SENSORS:
    COMPONENT_NODE_LABELS[part_id] = ('Output (OUT)', 'Ground (GND)', 'Supply V+')
for part_id in FIXED_REGULATORS:
    COMPONENT_NODE_LABELS[part_id] = ('Input (IN)', 'Ground (GND)', 'Output (OUT)')


DIGITAL_GATE_TYPES = {'AND', 'OR', 'NOT', 'NAND', 'NOR', 'XOR'}
DIGITAL_FLIPFLOP_TYPES = {'DFF', 'JKFF', 'TFF', 'SRFF'}
DIGITAL_BRIDGE_TYPES = {'ADC_BRIDGE', 'DAC_BRIDGE', 'COMPARATOR'}
DIGITAL_COUNT_TYPES = {'COUNTER', 'MUX2'}
