"""DC equivalents of the five board profiles. All elements use the Rust MNA solver."""
from collections import Counter
from dataclasses import dataclass

from nodalab.engine import VoltageSource, Resistor
from nodalab.engine.components import Diode, FixedRegulator

AVR = {'avr-328p-standard', 'avr-328p-compact', 'avr-2560-extended', 'avr-32u4-usb'}
PICO = 'rp2040-40-pin'


@dataclass
class Supply:
    name: str
    pins: dict
    pico: bool
    usb: bool

    @property
    def rail(self):
        return self.pins['3V3' if self.pico else '5V']

    def elements(self):
        pins, tag = self.pins, self.name
        result = []

        def r(key, a, b, ohms):
            if a != b:
                result.append(Resistor(tag+key, a, b, ohms))

        def reg(key, source, target, volts, dropout):
            if source != '0' and source != target:
                result.append(FixedRegulator(tag+key, source, '0', target,
                                             output=volts, dropout=dropout, quiescent=0.0))

        if self.usb:
            result.append(VoltageSource(tag+'usb', tag+'usb', '0', 5.0))
            r('cable', tag+'usb', pins['VBUS'] if self.pico else self.rail, .15)
        r('bleed', self.rail, '0', 1e6)
        if self.pico:
            sys, bus = pins['VSYS'], pins['VBUS']
            r('bus', bus, '0', 1e6)
            r('sys', sys, '0', 10000)
            if bus != sys and bus != '0':
                result.append(Diode(tag+'schottky', bus, sys, Is=1e-7, n=1.2,
                                    Vd_init=.3, series_resistance=.15))
            r('enable', sys, pins['3V3_EN'], 100000)
            r('run', self.rail, pins['RUN'], 50000)
            r('vref', self.rail, pins['ADC_VREF'], 200)
        else:
            r('vin', pins['VIN'], '0', 1e6)
            if not self.usb:
                reg('ldo5', pins['VIN'], self.rail, 5., 1.1)
            reg('ldo33', self.rail, pins['3V3'], 3.3, .3)
            r('reset', self.rail, pins['RESET'], 10000)
        return result

    def enabled(self, volts):
        return (1.8 <= volts.get(self.pins['VSYS'], 0.) <= 5.5
                and volts.get(self.pins['3V3_EN'], 0.) > 1.)

    def status(self, volts):
        v = volts.get(self.rail, 0.)
        if not ((3.0 <= v <= 3.6) if self.pico else (4.5 <= v <= 5.5)):
            return 'Power off / supply out of range'
        if volts.get(self.pins['RUN' if self.pico else 'RESET'], 0.) < .5*v:
            return 'Reset'
        return 'Ready'


def supplies(items, nets):
    count = Counter(nets.values())
    sources = {getattr(c, field, '') for c in items if c.comp_type == 'V'
               for field in ('node1', 'node2')}
    result = {}
    for i, item in enumerate(items):
        definition = getattr(item, 'external_definition', None) or {}
        profile = definition.get('id')
        pico = profile == PICO
        if not pico and profile not in AVR:
            continue
        pins = {p['name']: nets.get(f'{item.name}__p{n}')
                for n, p in enumerate(item._external_board_pins(), 1)}
        required = ('VBUS', 'VSYS', '3V3_EN', 'RUN', 'ADC_VREF', '3V3') if pico else (
            'RESET', 'VIN', '5V', '3V3')
        if not all(pins.get(k) for k in required):
            continue
        inputs = ('VBUS', 'VSYS') if pico else ('VIN',)
        wired = any(count[pins[k]] > 1 or pins[k] in sources or pins[k] == '0' for k in inputs)
        rail = pins['3V3' if pico else '5V']
        driven = rail in sources or any(nets.get(f'{c.name}__p{n}') == rail
                                        for c in items if c.comp_type == 'V' for n in (1, 2))
        mode = definition.get('supply_mode', 'auto')
        usb = mode == 'usb' or (mode == 'auto' and not wired and not driven)
        result[item] = Supply(f'__nodalab_board_{i}_', pins, pico, usb)
    return result


def solve(solver, components, boards, outputs):
    """Resolve enables before connecting output drivers. Reset always releases GPIO."""
    base = components + [part for board in boards.values() for part in board.elements()]
    result = solver.solve_dc(base)
    if not result.get('success'):
        return result
    # DC buck/boost equivalent. No switching ripple or converter loss model.
    converters = []
    for board in boards.values():
        if board.pico and board.enabled(result['voltages']):
            tag = board.name + 'smps'
            converters.extend([VoltageSource(tag, tag, '0', 3.3),
                               Resistor(tag+'R', tag, board.rail, .08)])
    if converters:
        base.extend(converters)
        result = solver.solve_dc(base)
    if not result.get('success'):
        return result
    active = {item for item, board in boards.items() if board.status(result['voltages']) == 'Ready'}
    for _ in range(len(boards)+1):
        parts = list(base)
        for i, (item, node, ratio) in enumerate(outputs):
            if item not in active:
                continue
            source = boards[item].rail
            if ratio == 0:
                source = '0'
            elif ratio != 1:
                voltage = result['voltages'][source] * ratio
                source = f'__nodalab_mcu_driver_{i}'
                parts.append(VoltageSource(f'__mcu_pwm_{i}', source, '0', voltage))
            if source != node:
                parts.append(Resistor(f'__mcu_pin_{i}', source, node, 1.0))
        if outputs:
            result = solver.solve_dc(parts)
        if not result.get('success'):
            return result
        failed = {item for item in active if boards[item].status(result['voltages']) != 'Ready'}
        if not failed:
            break
        active -= failed
    for item, board in boards.items():
        v = result['voltages']
        state = board.status(v)
        item.board_status = 'Output overload' if state == 'Ready' and item not in active else state
        item.board_voltage = v.get(board.rail, 0.)
    return result
