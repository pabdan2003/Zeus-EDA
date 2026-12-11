import pytest

from nodalab.engine.native_serial_bus import decode_serial_bus


def trace(initial, changes, end):
    points = [(0., 3.3 * initial)]
    before = initial
    for time, value in changes:
        if value != before:
            points.extend([(time - .01, 3.3 * before), (time + .01, 3.3 * value)])
            before = value
    return [*points, (end, 3.3 * before)]


def test_i2c_repeated_start_10bit_address_read_ack_and_nack():
    clock, data = [], [(1, 0)]
    t = 2

    def byte(value, nack):
        nonlocal t
        for bit in [*(value >> pos & 1 for pos in range(7, -1, -1)), nack]:
            clock.extend([(t, 0), (t + 2, 1)])
            data.append((t + 1, bit))
            t += 3
        clock.append((t, 0))
        t += 1

    byte(0xf4, 0)
    byte(0xbd, 0)
    byte(0x05, 0)
    data.append((t, 1))
    clock.append((t + 1, 1))
    data.append((t + 2, 0))
    t += 3
    byte(0xf5, 0)
    byte(0xa2, 1)
    data.append((t, 0))
    clock.append((t + 1, 1))
    data.append((t + 2, 1))
    result = decode_serial_bus(trace(1, clock, t + 4), trace(1, data, t + 4), 1.65, 'i2c')
    assert [(kind, value, status) for _, value, kind, status in result] == [
        (0, 0, 0), (5, 0xf4, 1), (3, 0x2bd, 1), (6, 0x05, 1), (1, 0, 0),
        (4, 0x2bd, 1), (6, 0xa2, 2), (2, 0, 0),
    ]


@pytest.mark.parametrize('mode', range(4))
@pytest.mark.parametrize('lsb', [False, True])
def test_spi_decodes_all_modes_and_byte_orders(mode, lsb):
    idle = mode // 2
    delay = mode % 2
    data, clock = [], []
    value = 0x79
    for index in range(8):
        t = 3 + 4 * index
        clock.extend([(t, 1-idle), (t + 2, idle)])
        bit = value >> (index if lsb else 7-index) & 1
        data.append((t + 1 if delay else t - 1, bit))
    actual = decode_serial_bus(trace(idle, clock, 38), trace(0, data, 38), 1.65,
                               'spi', mode=mode, lsb_first=lsb)
    assert [row[1:] for row in actual] == [[value, 10, 0]]
    clipped = trace(idle, clock[:10], 38)
    result = decode_serial_bus(clipped, trace(0, data, 38), 1.65, 'spi', mode=mode, lsb_first=lsb)
    assert result[-1][1:] == [5, 7, 0]


def test_serial_bus_checks_capture_overlap_and_opens_scope_decoder(monkeypatch):
    from PyQt6.QtWidgets import QDialog, QTableWidget
    from nodalab.ui.dialogs.oscilloscope_dialog import OscilloscopeDialog
    from nodalab.ui.items.component_item import ComponentItem
    from tests.test_pcb_fabrication import _APP

    with pytest.raises(ValueError, match='overlap'):
        decode_serial_bus([(0, 0), (1, 0)], [(2, 0), (3, 0)], 1.65, 'i2c')
    scope = OscilloscopeDialog(ComponentItem('OSC', 'XSC1'))
    traces = (trace(1, [(3, 0), (6, 1)], 10), trace(1, [(2, 0), (7, 1)], 10))
    monkeypatch.setattr(scope.screen, 'visible_samples', lambda channel: traces[channel == 'B'])

    def verify(dialog):
        table = dialog.findChild(QTableWidget)
        assert table.item(0, 1).text() == 'START'
        assert table.item(table.rowCount() - 1, 1).text() == 'STOP'

    monkeypatch.setattr(QDialog, 'exec', verify)
    scope._show_serial_bus()
    scope.close()


@pytest.mark.parametrize('mode', range(4))
@pytest.mark.parametrize('active_high', [False, True])
def test_spi_full_duplex_frames_and_idle_clocks(mode, active_high):
    from nodalab.engine.native_serial_bus import decode_full_spi

    idle = mode // 2
    clock, mosi, miso = [], [], []
    for index in range(12):
        t = 4 + 4 * index
        clock.extend([(t, 1 - idle), (t + 2, idle)])
        bit = 7 - (index - 4) % 8
        change = t + 1 if mode % 2 else t - 1
        mosi.append((change, 0xA6 >> bit & 1))
        miso.append((change, 0x39 >> bit & 1))
    cs = [(7, active_high), (15, not active_high), (19, active_high), (51, not active_high)]
    events = decode_full_spi(trace(idle, clock, 54), trace(0, mosi, 54),
                             trace(0, miso, 54), trace(not active_high, cs, 54), 1.65,
                             mode=mode, active_high=active_high)
    assert [(e['frame'], e['kind'], e['bits']) for e in events] == [
        (1, 'select', 0), (1, 'partial', 2),
        (2, 'select', 0), (2, 'word', 8), (2, 'release', 0),
    ]
    assert (events[3]['mosi'], events[3]['miso'], events[3]['ambiguous']) == (0xA6, 0x39, False)


def test_scope_captures_synchronous_spi_nets_in_one_table():
    from nodalab.ui.dialogs.oscilloscope_dialog import OscilloscopeDialog
    from nodalab.ui.items.component_item import ComponentItem
    from tests.test_pcb_fabrication import _APP

    scope = OscilloscopeDialog(ComponentItem('OSC', 'XSC1'))
    scope._show_full_spi()
    capture = scope._spi_dialog
    try:
        names = ('clock', 'out', 'in', 'select')
        for combo, name in zip(capture.channels, names):
            combo.setCurrentText(name)
        capture.acquire.click()
        times = list(range(13))
        values = {
            'clock': [3.3 if t in (3, 5, 7, 9) else 0 for t in times],
            'out': [3.3] * len(times),
            'in': [0] * len(times),
            'select': [0 if 1 < t < 11 else 3.3 for t in times],
        }
        capture.width.setValue(4)
        scope.push_samples({'time': times, 'voltages': values}, {})
        capture.decode.click()
        assert capture.table.rowCount() == 3
        assert capture.table.item(1, 3).text() == '0xF'
        assert capture.table.item(1, 4).text() == '0x0'
    finally:
        capture.close()
        scope.close()
