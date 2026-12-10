"""Connect schematic pins and indicators to the Rust digital simulator."""

from nodalab.circuit_analyzer import DEFAULT_STANDARD
from nodalab.engine.digital_engine import (
    BinaryCounter, DFF, DigitalSimulator, Gate, JKFF, MUX, SRFF, TFF, Timer555, _descriptor,
)
from nodalab.ui.items.component_item import ComponentItem


GATES = {'AND', 'OR', 'NOT', 'NAND', 'NOR', 'XOR'}
GROUND = {'', '0', 'gnd', 'GND'}


def digital_net(item, pin, pin_node, attr=None):
    manual = getattr(item, attr, '').strip() if attr else ''
    return manual or pin_node.get(f'{item.name}__p{pin}', '')


def digital_device(item, pin_node, *, editor_tick=False):
    """Describe a visible digital device for either simulation entry point."""
    kind = item.comp_type
    delay = getattr(item, 'dig_tpd_ns', 1.0) * 1e-9

    def pin(n, attr=None):
        return digital_net(item, n, pin_node, attr)

    def input_pin(n, attr=None):
        return pin(n, attr) or '0'

    def output_pin(n, attr=None):
        name = pin(n, attr)
        if name not in GROUND:
            return name
        # A disconnected output still has a level for the device's indicator.
        return (item.name, n) if editor_tick else None

    def timer_pin(n):
        manual = getattr(item, 'timer_nodes', ())
        return (manual[n - 1].strip() if len(manual) >= n else '') or pin(n)

    if kind in GATES:
        count = max(1, getattr(item, 'dig_inputs', 1))
        inputs = [input_pin(2, 'node2')]
        if count > 1:
            inputs.append(input_pin(3, 'node3'))
        extra = getattr(item, 'dig_input_nodes', ())
        inputs.extend((extra[i].strip() if i < len(extra) else '') or input_pin(i + 4)
                      for i in range(count - 2))
        return Gate(item.name, kind, inputs, output_pin(1, 'node1'), delay,
                    getattr(item, 'dig_input_neg', None))
    if kind in ComponentItem.FLIPFLOP_TYPES:
        q, qn = output_pin(1, 'node1'), output_pin(6)
        first, second = input_pin(2, 'node2'), input_pin(3, 'node3')
        if kind == 'SRFF':
            return SRFF(item.name, first, second, q, qn, delay)
        controls = {'qn': qn, 'reset': pin(5), 'set_': pin(4), 't_pd': delay}
        clock = pin(3, 'node3') or getattr(item, 'dig_clk', '') or '0'
        if kind == 'DFF':
            return DFF(item.name, first, clock, q, **controls, async_controls=editor_tick)
        if kind == 'JKFF':
            return JKFF(item.name, first, second, getattr(item, 'dig_clk', '') or '0', q, **controls)
        return TFF(item.name, first, clock, q, **controls)
    if kind == 'MUX2':
        return MUX(item.name, [input_pin(2, 'node2'), input_pin(3, 'node3')],
                   [input_pin(4, 'node4')], output_pin(1, 'node1'), delay)
    if kind == 'COUNTER':
        width = max(1, item.dig_bits)
        outputs = [output_pin(1, 'node1'), *(output_pin(n) for n in range(3, width + 2))]
        return BinaryCounter(item.name, width, pin(2, 'node2') or item.dig_clk or '0',
                             q_outputs=outputs, t_pd=delay)
    if kind == 'IC555':
        pins = [timer_pin(n) for n in range(1, 9)]
        for index in (2, 6):
            if pins[index] in GROUND:
                pins[index] = (item.name,index + 1) if editor_tick else None
        if editor_tick:
            for index in (0, 1, 3, 4, 5, 7):
                pins[index] = pins[index] or '0'
        return Timer555(item.name, *pins, t_pd=delay)
    return None


class DigitalTick:
    """Keep the existing Rust devices alive across editor ticks."""

    def __init__(self):
        self._signature = None
        self._simulator = None
        self._devices = []
        self._inputs = set()
        self._outputs = set()

    def apply(self, items, pin_node, voltages):
        devices = [(item, device) for item in items
                   if (device := digital_device(item, pin_node, editor_tick=True)) is not None]
        signature = [(id(item), device.t_pd, _descriptor(device)) for item, device in devices]
        if signature != self._signature:
            simulator = DigitalSimulator()
            for _, device in devices:
                simulator.add(device)
            self._devices = devices
            self._signature = signature
            self._simulator = simulator
            self._outputs = {net for _, device in devices for net in device.outputs
                             if net is not None}
            self._inputs = {net for _, device in devices for net in device.inputs
                            if net is not None} - self._outputs
        if not self._devices:
            return []

        std = DEFAULT_STANDARD
        inputs = {net: net not in GROUND and voltages.get(net, 0.0) >= std.Vih
                  for net in self._inputs}
        for item in items:
            if item.comp_type in ('LOGIC_STATE', 'CLK'):
                net = digital_net(item, 1, pin_node, 'node1')
                if net in self._inputs and net not in GROUND:
                    inputs[net] = bool(item.value)
        try:
            self._simulator.settle(inputs)
        except RuntimeError:
            self._signature = None
            raise

        outputs = self._simulator._levels_for(self._outputs)
        connected = {name: value for name, value in outputs.items()
                     if isinstance(name, str) and name not in GROUND}
        for net, level in connected.items():
            voltages[net] = std.Voh if level else std.Vol
        report = []
        for item, device in self._devices:
            if item.comp_type in ComponentItem.FLIPFLOP_TYPES | {'IC555'}:
                item.dig_q_state = self._simulator.latch_state(device)
                item.update()
            elif item.comp_type == 'COUNTER':
                item.dig_count_state = device.count
                item.update()
            report.append((item, outputs.get(device.outputs[0], 0)))
        return report
