import json
from pathlib import Path
import pytest
from nodalab.engine import MNASolver, Resistor, VoltageSource
from nodalab.ui import board_power

ROOT = Path(__file__).resolve().parents[1] / 'backends'
BOARDS = json.loads(next(ROOT.glob('*avr*/src/*backend/data/boards.json')).read_text())
BOARDS[board_power.PICO] = json.loads(next(ROOT.glob('*rp2040*/src/*backend/data/board.json')).read_text())


class Board:
    name = 'B'
    comp_type = 'MCU'

    def _external_board_pins(self):
        return self.external_definition['pins']


@pytest.mark.parametrize('profile', BOARDS)
def test_dc_supply(profile):
    b = Board()
    b.external_definition = BOARDS[profile].copy()
    pico = profile == board_power.PICO
    nets = {f'B__p{i}': p['name'] for i, p in enumerate(b._external_board_pins(), 1)}
    pin = 'VSYS' if pico else 'VIN'
    reset = 'RUN' if pico else 'RESET'
    target = 3.3 if pico else 5.
    solver = MNASolver()

    def measure(state, *inputs):
        boards = board_power.supplies([b], nets)
        parts = [Resistor('load', 'out', '0', 1000)]
        for node, value in inputs:
            parts.append(VoltageSource('V'+node, node, '0', value))
        result = board_power.solve(solver, parts, boards, [(b, 'out', 1)])
        assert result['success'] and b.board_status.startswith(state)
        assert result['voltages']['out'] == pytest.approx(target if state == 'Ready' else 0., abs=.02)

    measure('Ready')
    measure('Reset', (reset, 0))
    nets['supply'] = pin
    measure('Power off', (pin, 0))
    supply = pin, 3 if pico else 9
    measure('Ready', supply)
    measure('Reset', supply, (reset, 0))
    if pico:
        measure('Power off', supply, ('3V3_EN', 0))
    else:
        measure('Power off', (pin, 3))
    del nets['supply']
    b.external_definition['supply_mode'] = 'external'
    measure('Power off')
