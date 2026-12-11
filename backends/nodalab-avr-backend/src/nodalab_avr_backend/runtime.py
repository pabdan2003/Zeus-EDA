"""Host-side isolated I/O state for a single AVR board."""
from threading import RLock


class AvrRuntime:
    adc_full_scale = 1023

    def __init__(self, definition):
        self.board_definition = definition
        self.pins = {p['gpio']: p for p in [*definition['pins'], *definition.get('internal_pins', [])]
                     if isinstance(p.get('gpio'), int)}
        self.gpio_nets = {}
        self._listeners = []
        self._lock = RLock()
        self.reset()

    def add_listener(self, listener):
        self._listeners.append(listener)

    def configure(self, nets):
        self.gpio_nets = {g: n for g, n in nets.items() if g in self.pins}

    def reset(self):
        with self._lock:
            self.gpio_modes = dict.fromkeys(self.pins, 'INPUT')
            self.gpio_values = dict.fromkeys(self.pins, 0)
            self.inputs = {}
            self.adc_values = {}

    def _send(self, event):
        for listener in tuple(self._listeners):
            listener(event)

    def pin_mode(self, gpio, mode):
        if self.pins[gpio].get('port') is None or mode not in ('INPUT', 'OUTPUT'):
            raise ValueError('Not a supported digital AVR pin/mode.')
        with self._lock:
            if self.gpio_modes[gpio] == mode:
                return
            self.gpio_modes[gpio] = mode
            value = self.gpio_values[gpio]
        self._send({'type': 'gpio_mode', 'gpio': gpio, 'mode': mode, 'value': value})

    def set_gpio(self, gpio, value):
        if value not in (0, 1) or self.pins[gpio].get('port') is None:
            raise ValueError('Expected digital AVR pin and 0 or 1.')
        with self._lock:
            if self.gpio_modes[gpio] != 'OUTPUT' or self.gpio_values[gpio] == value:
                return
            self.gpio_values[gpio] = value
        self._send({'type': 'gpio', 'gpio': gpio, 'value': value, 'source': 'firmware'})

    def set_input(self, gpio, level):
        if self.pins[gpio].get('port') is not None:
            with self._lock:
                if self.gpio_modes[gpio] != 'OUTPUT':
                    self.inputs[gpio] = int(bool(level))

    def set_adc_input(self, gpio, count):
        channel = self.pins[gpio].get('adc_channel')
        if channel is not None:
            with self._lock:
                self.adc_values[channel] = max(0, min(self.adc_full_scale, int(count)))

    def snapshot_inputs(self):
        with self._lock:
            return dict(self.inputs), dict(self.adc_values)

    def port_snapshot(self, port, direction, value):
        for gpio, data in self.pins.items():
            if data.get('port') != port:
                continue
            bit = data['bit']
            enabled = bool(direction & (1 << bit))
            if enabled:
                level = int(bool(value & (1 << bit)))
                with self._lock:
                    old = self.gpio_modes[gpio]
                    if old == 'INPUT':
                        self.gpio_values[gpio] = level
                self.pin_mode(gpio, 'OUTPUT')
                self.set_gpio(gpio, level)
            else:
                self.pin_mode(gpio, 'INPUT')
