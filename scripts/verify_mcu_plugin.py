"""Smoke-test NODALAB's installed optional MCU boards through the Qt UI."""
from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QPointF
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFileDialog
from main import MainWindow
from nodalab.ui.items.wire_item import WireItem

EXAMPLES = ROOT / 'examples/mcu-simulation'
TARGETS = [
    ('RP2040', 15, 'pico_blink.py', 3.3),
    ('AVR_328P_STANDARD', 13, 'avr_blink_328p.hex', 5.0),
    ('AVR_328P_COMPACT', 13, 'avr_blink_328p.hex', 5.0),
    ('AVR_2560_EXTENDED', 13, 'avr_blink_2560.hex', 5.0),
    ('AVR_32U4_USB', 13, 'avr_blink_32u4.hex', 5.0),
]


def pick_pin(board, gpio):
    return next(i for i, p in enumerate(board._external_board_pins()) if p.get('gpio') == gpio)


def wire(scene, a, ai, b, bi):
    item = WireItem(a.all_pin_positions_scene()[ai], b.all_pin_positions_scene()[bi], a, ai, b, bi)
    scene.addItem(item)
    scene.wires.append(item)


def fixture(w, kind, gpio, x=0, y=0):
    scene = w.scene
    board = scene.place_component(kind, QPointF(x, y))
    assert board.is_external_component()
    index = pick_pin(board, gpio)
    pin = board.all_pin_positions_scene()[index]
    # Put the load on the outside of the connector so the wire cannot run
    # across other connector pins or cross the symbol.
    side = 1 if pin.x() >= x else -1
    label = f'DRIVE_{board.name}'
    label_item = scene.place_component('NET_LABEL_OUT', QPointF(pin.x() + side * 160, pin.y()))
    label_item.sheet_label = label
    wire(scene, board, index, label_item, 0)
    scene.place_component('R', QPointF(pin.x() + side * 250, pin.y() + 130),
                          value=10_000, unit='Ω', node1=label, node2='0')
    return board, label


def run():
    app = QApplication([])
    w = MainWindow()
    w.resize(1280, 800)
    assert {t[0] for t in TARGETS} <= w._external_components.keys()
    records = []
    last = {}
    solve = w.simulation.solver.solve_dc

    def tracked(components, *args, **kwargs):
        result = solve(components, *args, **kwargs)
        if result.get('success'):
            last.clear()
            last.update(result['voltages'])
            records.append(dict(last))
        return result

    w.simulation.solver.solve_dc = tracked
    dialog = QFileDialog.getOpenFileName
    try:
        for kind, gpio, firmware, supply in TARGETS:
            w._clear_circuit()
            board, label = fixture(w, kind, gpio)
            w._on_component_selected(board)
            ctl = w._external_component_controller
            assert ctl is not None
            QFileDialog.getOpenFileName = lambda *a, **k: (str(EXAMPLES / firmware), '')
            # The frontend's component panel executes its normal load action.
            ctl.load_firmware()
            assert board.external_firmware_path.endswith(firmware)
            w._configure_external_runtimes()
            net = w.scene.extract_netlist()[f'{board.name}__p{pick_pin(board, gpio)+1}']
            assert net == label,(net,label)
            records.clear()
            w.run_btn.click()
            QTest.qWait(1000)
            runner = board.external_firmware_runner
            assert runner.running and not runner.error, (kind, runner.error, w.results_text.toPlainText())
            w.run_btn.click()
            assert not runner.running and not w.simulation._external_gpio_values
            levels = sorted({round(r[net], 3) for r in records if net in r})
            assert 0.0 in levels and any(abs(v-supply)<.02 for v in levels),(kind,levels,w.results_text.toPlainText())
            print(kind, 'actual circuit voltages (V):', levels, flush=True)

            # Cycle the real board input through a labelled schematic connection.
            name, nominal = ('VSYS', 3.) if kind == 'RP2040' else ('VIN', 9.)
            index = next(i for i, p in enumerate(board._external_board_pins()) if p['name'] == name)
            pin = board.all_pin_positions_scene()[index]
            pos = pin + QPointF(-160 if pin.x() < 0 else 160, 0)
            marker = w.scene.place_component('NET_LABEL_OUT', pos)
            marker.sheet_label = 'VSOURCE'
            wire(w.scene, board, index, marker, 0)
            source = w.scene.place_component('V', QPointF(600, -220), value=nominal,
                                             node1='0', node2='VSOURCE')
            w.run_btn.click()
            for level in (nominal, 0., nominal):
                source.value = level
                QTest.qWait(520)
                assert runner.running == bool(level), (kind, level, board.board_status, runner.error)
            w.run_btn.click()
            print(kind, 'power cycle passed', flush=True)

        # Two physical instances of the same board must not share D13.
        w._clear_circuit()
        a, na = fixture(w,'AVR_328P_STANDARD',13,0,-400)
        b, nb = fixture(w,'AVR_328P_STANDARD',13,0,400)
        w._configure_external_runtimes()
        ra, rb = w._external_runtime_for(a), w._external_runtime_for(b)
        assert ra is not rb
        ra.pin_mode(13, 'OUTPUT')
        rb.pin_mode(13, 'OUTPUT')
        ra.set_gpio(13,1)
        QTest.qWait(65)
        assert abs(last[na]-5.0)<.02 and abs(last[nb])<.02, last
        ra.pin_mode(13, 'INPUT')
        rb.set_gpio(13,1)
        QTest.qWait(65)
        assert abs(last[na])<.02 and abs(last[nb]-5.0)<.02, last
        print('Repeated boards: isolated; high-impedance release confirmed', flush=True)

        # Verify a circuit input moves real firmware, not just a UI toggle.
        w._clear_circuit()
        avr, drive_net = fixture(w,'AVR_328P_STANDARD',13,0,0)
        pin_index = pick_pin(avr,2)
        pp = avr.all_pin_positions_scene()[pin_index]
        pin_side = 1 if pp.x() >= 0 else -1
        in_label = w.scene.place_component('NET_LABEL_OUT', QPointF(pp.x()+pin_side*165,pp.y()))
        in_label.sheet_label = 'AVR_INPUT'
        wire(w.scene,avr,pin_index,in_label,0)
        source = w.scene.place_component('V',QPointF(470,-220),value=5.0,node1='0',node2='AVR_INPUT')
        w._on_component_selected(avr)
        QFileDialog.getOpenFileName=lambda *a,**k:(str(EXAMPLES/'avr_echo_328p.hex'),'')
        w._external_component_controller.load_firmware()
        w.run_btn.click()
        QTest.qWait(280)
        assert abs(last[drive_net]-5.0)<.02,last
        source.value=0.0
        QTest.qWait(300)
        assert abs(last[drive_net])<.02,last
        w.run_btn.click()
        print('AVR 328P input: simulated D2 high/low propagated through AVR firmware to D13', flush=True)

        # A real DC node on ADC0 must reach a running Pico compatibility script.
        w._clear_circuit()
        pico, in_net = fixture(w,'RP2040',26,0,0)
        output_index = pick_pin(pico,15)
        p = pico.all_pin_positions_scene()[output_index]
        side = 1 if p.x()>=0 else -1
        marker = w.scene.place_component('NET_LABEL_OUT',QPointF(p.x()+side*155,p.y()))
        marker.sheet_label = 'ADC_RESULT'
        wire(w.scene,pico,output_index,marker,0)
        w.scene.place_component('V',QPointF(440,-180),value=1.65,node1='0',node2=in_net)
        w.scene.place_component('R',QPointF(440,180),value=10_000,node1='ADC_RESULT',node2='0')
        with TemporaryDirectory() as d:
            src=Path(d)/'adc_copy.py'
            src.write_text("from machine import Pin, ADC\nfrom time import sleep_ms\na=ADC(26)\np=Pin(15, Pin.OUT)\nwhile True:\n    p.value(30000 < a.read_u16() < 36000)\n    sleep_ms(20)\n")
            QFileDialog.getOpenFileName=lambda *a,**k:(str(src),'')
            w._on_component_selected(pico)
            w._external_component_controller.load_firmware()
            w.run_btn.click()
            QTest.qWait(250)
            assert abs(last['ADC_RESULT']-3.3)<.02,last
            w.run_btn.click()
            print('Pico ADC: 1.65 V reached the script, GP15 drove 3.3 V', flush=True)
        w.close()
        app.processEvents()
    finally:
        QFileDialog.getOpenFileName = dialog
        w.simulation._stop_external_firmware()

if __name__ == '__main__':
    run()
