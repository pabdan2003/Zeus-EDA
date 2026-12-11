import pytest

from nodalab.engine.native_uart import decode_uart


def waveform(payload, *, baud=9600, bits=8, parity='none', stops=1, invert=False):
    data = [1, 1]
    for value, flip_parity, bad_stop in payload:
        data.append(0)
        data.extend((value >> bit) & 1 for bit in range(bits))
        if parity != 'none':
            data.append((value.bit_count() % 2) ^ (parity == 'odd') ^ flip_parity)
        data.extend([int(not bad_stop)] * stops)
    data.extend([1, 1])
    fractions = [0.015, .12, .235, .34, .475, .6, .72, .855, .985]
    return [((index + step) / baud, 3.3 * (level ^ invert))
            for index, level in enumerate(data) for step in fractions]


def test_uart_decodes_back_to_back_nonuniform_samples_and_inverted_parity():
    for invert in [False, True]:
        samples = waveform([(0x154, False, False), (0x25, True, False), (0x1AA, False, False)],
                           bits=9, parity='odd', stops=2, invert=invert)
        frames = decode_uart(samples, 9600, 1.65, 9, 'odd', 2, invert)
        assert [(value, flags) for _, value, flags in frames] == [(0x154, 0), (0x25, 1), (0x1AA, 0)]
        assert [start * 9600 for start, _, _ in frames] == pytest.approx([2, 15, 28])


def test_uart_reports_framing_errors_incomplete_frames_and_sparse_sampling():
    samples = waveform([(0x53, False, True)])
    assert decode_uart(samples, 9600, 1.65)[0][1:] == (0x53, 2)
    truncated = [sample for sample in samples if sample[0] < 7 / 9600]
    assert decode_uart(truncated, 9600, 1.65)[0][1:] == (None, 4)
    with pytest.raises(ValueError, match='four samples'):
        decode_uart(samples[::4], 9600, 1.65)


def test_oscilloscope_decodes_visible_channel_and_exports_timestamps(tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QFileDialog, QTableWidget

    from nodalab.ui.dialogs.oscilloscope_dialog import OscilloscopeDialog
    from nodalab.ui.items.component_item import ComponentItem
    from tests.test_pcb_fabrication import _APP

    scope = OscilloscopeDialog(ComponentItem('OSC', 'XSC1'))
    trace = waveform([(0x41, False, False), (0x42, False, False)])
    monkeypatch.setattr(scope.screen, 'visible_samples', lambda channel: trace if channel == 'A' else [])
    output = tmp_path / 'uart.csv'
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *args: (str(output), ''))

    def check_and_export(dialog):
        table = dialog.findChild(QTableWidget)
        assert table.rowCount() == 2
        assert (table.item(0, 1).text(), table.item(1, 2).text()) == ('41', 'B')
        buttons = dialog.findChild(QDialogButtonBox).buttons()
        next(button for button in buttons if 'CSV' in button.text()).click()

    monkeypatch.setattr(QDialog, 'exec', check_and_export)
    scope._show_uart()
    assert output.read_text().splitlines()[1].split(',')[1:] == ['65', '0', '0', '0']
    scope.close()
