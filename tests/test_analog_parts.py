"""Catalog integration from a schematic to simulation and numbered PCB pads."""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PyQt6.QtCore import QPointF
from PyQt6.QtWidgets import QApplication

from nodalab.engine import CurrentSource, MNASolver, Resistor, VoltageSource, VoltageSourceAC
from nodalab.pcb import build_pcb_board
from nodalab.ui.document_controller import DocumentController
from nodalab.ui.dialogs.component_dialog import ComponentDialog
from nodalab.ui.pcb_editor import PcbEditorWidget
from nodalab.ui.scene import CircuitScene, build_engine_components_for_item
from nodalab.ui.style import COLORS

_APP = QApplication.instance() or QApplication([])


@pytest.mark.parametrize('kind,primary,secondary', [
    ('XFMR', 120, 12), ('XFMR', 6, 24),
    ('XFMR_CT', 120, 24), ('XFMR_CT', 230, 18),
])
def test_transformer_voltage_fields_round_trip_and_drive_the_ac_ratio(kind, primary, secondary):
    scene = CircuitScene()
    item = scene.place_component(kind, QPointF(), name='T1',
                                 node1='in', node2='0', node3='first')
    tapped = kind == 'XFMR_CT'
    item.node4, item.node5 = ('last', '0') if tapped else ('0', '')
    dialog = ComponentDialog(item, COLORS)
    dialog.value_spin.setValue(primary)
    dialog._xfmr_secondary_spin.setValue(secondary)
    settings = dialog.get_data()
    item.value, item.xfmr_ratio = settings['value'], settings['xfmr_ratio']
    copy = CircuitScene()
    DocumentController._load_sheet_data(None, copy, DocumentController._serialize_sheet(None, scene))
    restored = copy.components[0]
    assert len(restored.all_pin_positions_scene()) == (5 if tapped else 4)
    assert restored.xfmr_ratio == pytest.approx(primary / secondary)
    parts = [VoltageSourceAC('V1', 'in', '0', primary, 60),
             *build_engine_components_for_item(restored, {}),
             Resistor('R1', 'first', '0', 470)]
    if tapped:
        parts.append(Resistor('R2', 'last', '0', 680))
    result = MNASolver().solve_ac_single(parts, 60)
    assert result['success']
    first = result['voltages']['first']
    if tapped:
        last = result['voltages']['last']
        assert first == pytest.approx(secondary / 2)
        assert last == pytest.approx(-secondary / 2)
        assert first - last == pytest.approx(secondary)
    else:
        assert first == pytest.approx(secondary)


def test_negative_regulator_has_the_ground_on_physical_pad_one():
    scene = CircuitScene()
    scene.place_component('7912', QPointF(), name='U1',
                          node1='raw_negative', node2='0', node3='regulated')
    footprint = build_pcb_board(scene).footprints[0]
    assert footprint.footprint_name == 'TO-220-3 Vertical P2.54mm'
    assert [pad.net for pad in footprint.pads] == ['0', 'raw_negative', 'regulated']


@pytest.mark.parametrize('kind,option,secondary', [
    ('XFMR', 'Transformer TRT-02 + TRT-02 P5.08', ['s1', 's2']),
    ('XFMR_CT', 'Transformer CT TRT-02 + TRT-03 P5.08', ['s1', 'center', 's2']),
])
def test_transformer_terminal_options_preserve_pins_and_allow_independent_placement(
        kind, option, secondary):
    scene = CircuitScene()
    item = scene.place_component(kind, QPointF(), name='T1',
                                 node1='p1', node2='p2', node3='s1')
    item.node4, item.node5 = 's2', 'center'
    editor = PcbEditorWidget(board=build_pcb_board(scene))
    try:
        original = editor.board.footprints[0]
        origin = (original.x_mm, original.y_mm)
        editor.apply_properties(original, {'footprint_name': option})
        primary, output = editor.board.footprints
        assert [fp.reference for fp in (primary, output)] == ['T1.PRI', 'T1.SEC']
        assert [pad.net for pad in primary.pads] == ['p1', 'p2']
        assert [pad.net for pad in output.pads] == secondary
        assert output.pads[1].x_mm - output.pads[0].x_mm == pytest.approx(5.08)
        output_origin = (output.x_mm, output.y_mm)
        editor._footprint_items['T1.PRI'].setPos(primary.x_mm + 10, primary.y_mm)
        assert primary.x_mm != origin[0]
        assert (output.x_mm, output.y_mm) == output_origin
        assert editor.undo()
        assert [fp.reference for fp in editor.board.footprints] == ['T1']
        item.footprint_name = option
        assert [fp.reference for fp in build_pcb_board(scene).footprints] == ['T1.PRI', 'T1.SEC']
    finally:
        editor.close()


def test_rt1_pad_order_matches_step_and_electrolytic_silk_clears_d13():
    scene = CircuitScene()
    bridge = scene.place_component('BRIDGE', QPointF(), name='RT1', node1='ac1',
                                   node2='ac2', node3='plus')
    bridge.node4 = 'minus'
    bridge.footprint_name = 'RT1 2W06 WOG P5.08x5.08'
    cap = scene.place_component('C_ELECTROLYTIC', QPointF(150, 0), name='C7')
    cap.footprint_name = 'C_Radial_D13_P5.0mm_Polarized'
    rt1, c7 = build_pcb_board(scene).footprints
    assert [pad.net for pad in rt1.pads] == ['plus', 'ac1', 'minus', 'ac2']
    assert rt1.pads[1].x_mm - rt1.pads[0].x_mm == pytest.approx(5.08)
    assert rt1.pads[0].y_mm - rt1.pads[3].y_mm == pytest.approx(5.08)
    from PyQt6.QtGui import QPainterPath
    body = QPainterPath()
    body.addEllipse(QPointF(0, 0), 6.5, 6.5)
    assert not any(stroke.path().intersects(body) for stroke in c7.silkscreen)


@pytest.mark.parametrize('kind,temperature,supply,expected', [
    ('LM35', 25, 5, 0.25),
    ('LM35', 25, 3.3, 0),
    ('TMP36', 25, 3.3, 0.75),
    ('TMP36', -20, 3.3, 0.3),
    ('TMP36', 25, 0, 0),
    ('TMP37', 25, 3.3, 0.50),
    ('TMP37', 75, 3.3, 1.50),
    ('TMP37', 25, 2.0, 0),
])
def test_sensor_output_depends_on_temperature_and_supply(kind, temperature, supply, expected):
    scene = CircuitScene()
    sensor = scene.place_component(kind, QPointF(), value=temperature,
                                   node1='out', node2='0', node3='supply')
    components = build_engine_components_for_item(sensor, scene.extract_netlist())
    result = MNASolver().solve_dc([
        *components, VoltageSource('V1', 'supply', '0', supply),
        Resistor('R1', 'out', '0', 1e6),
    ])
    assert result['success'], result.get('error')
    assert result['voltages']['out'] == pytest.approx(expected, abs=2e-6)


@pytest.mark.parametrize('temperature,expected', [(0, 100), (100, 138.5055), (-100, 60.25584)])
@pytest.mark.parametrize('kind,scale', [('PT100', 1), ('PT1000', 10)])
def test_platinum_rtd_nominal_curve(temperature, expected, kind, scale):
    scene = CircuitScene()
    sensor = scene.place_component(kind, QPointF(), value=temperature)
    resistor, = build_engine_components_for_item(sensor, scene.extract_netlist())
    assert resistor.R == pytest.approx(expected * scale)


@pytest.mark.parametrize('kind,current,voltage', [
    ('1N4148', 0.010, 0.71),
    ('1N4007', 1.0, 1.10),
    ('BAT54', 0.001, 0.24),
    ('SS14', 1.0, 0.46),
])
def test_named_diode_forward_voltage_under_load(kind, current, voltage):
    scene = CircuitScene()
    item = scene.place_component(kind, QPointF(), node1='diode', node2='0')
    components = build_engine_components_for_item(item, scene.extract_netlist())
    solved = MNASolver().solve_dc([*components, CurrentSource('I1', '0', 'diode', current)])
    assert solved['success'] and not solved.get('warning'), solved
    assert solved['voltages']['diode'] == pytest.approx(voltage, abs=0.035)


@pytest.mark.parametrize('kind,current,voltage', [
    ('1N4728A', 0.076, 3.3),
    ('1N4733A', 0.049, 5.1),
    ('1N4736A', 0.037, 6.8),
    ('1N4742A', 0.021, 12.0),
])
def test_zener_blocks_below_breakdown_and_clamps_at_test_current(kind, current, voltage):
    scene = CircuitScene()
    item = scene.place_component(kind, QPointF(), node1='0', node2='clamp')
    components = build_engine_components_for_item(item, scene.extract_netlist())
    for supply, expected in ((voltage / 2, voltage / 2), (voltage + 100 * current, voltage)):
        solved = MNASolver().solve_dc([
            *components, VoltageSource('V1', 'in', '0', supply), Resistor('R1', 'in', 'clamp', 100),
        ])
        assert solved['success'] and not solved.get('warning'), solved
        assert solved['voltages']['clamp'] == pytest.approx(expected, abs=0.002)


@pytest.mark.parametrize('kind,reference,hot', [
    ('NTCLE100E3103JB0', 10_000, 1080),
    ('NTCLE100E3104JB0', 100_000, 9450),
])
def test_vishay_ntc_changes_resistance_with_temperature(kind, reference, hot):
    scene = CircuitScene()
    sensor = scene.place_component(kind, QPointF())
    for temperature, expected in ((25, reference), (85, hot)):
        sensor.value = temperature
        resistor, = build_engine_components_for_item(sensor, scene.extract_netlist())
        assert resistor.R == pytest.approx(expected, rel=0.025)


@pytest.mark.parametrize('kind,supply,negative,headroom', [
    ('LM741', 15, -15, 2.0), ('TL081', 12, -12, 1.5), ('LM321', 5, 0, 1.5),
])
def test_op_amp_follower_and_output_saturation(kind, supply, negative, headroom):
    scene = CircuitScene()
    amp = scene.place_component(kind, QPointF(), node1='out', node2='out', node3='in')
    amp.node4, amp.node5 = 'vcc', 'vee'
    controls = build_engine_components_for_item(amp, scene.extract_netlist())
    for voltage, expected in ((1, 1), (supply, supply - headroom)):
        result = MNASolver().solve_dc([
            *controls, VoltageSource('Vp', 'vcc', '0', supply),
            VoltageSource('Vn', 'vee', '0', negative),
            VoltageSource('Vin', 'in', '0', voltage),
        ])
        assert result['success'], result.get('error')
        assert result['voltages']['out'] == pytest.approx(expected, abs=1e-4)


@pytest.mark.parametrize('kind,package,expected', [
    ('LM741', '', ('?', 'p2', 'p3', 'p5', '?', 'p1', 'p4', '?')),
    ('TL081', 'SOIC-8 1.27mm', ('?', 'p2', 'p3', 'p5', '?', 'p1', 'p4', '?')),
    ('LM321', '', ('p3', 'p5', 'p2', 'p1', 'p4')),
    ('2N3904', '', ('p2', 'p3', 'p1')),
    ('2N3906', '', ('p2', 'p3', 'p1')),
    ('MMBT3904', '', ('p3', 'p2', 'p1')),
    ('MMBT3906', '', ('p3', 'p2', 'p1')),
    ('2N7002', '', ('p3', 'p2', 'p1')),
    ('BC547B', '', ('p1', 'p3', 'p2')),
    ('BC557B', '', ('p1', 'p3', 'p2')),
    ('BC847B', '', ('p3', 'p2', 'p1')),
    ('BC857B', '', ('p3', 'p2', 'p1')),
    ('1N4148', '', ('p1', 'p2')),
    ('1N4007', '', ('p1', 'p2')),
    ('BAT54', '', ('p1', '?', 'p2')),
    ('SS14', '', ('p2', 'p1')),
    ('1N4733A', '', ('p1', 'p2')),
    ('NTCLE100E3103JB0', '', ('p1', 'p2')),
    ('PT100', '', ('p1', 'p2')),
    ('PT1000', '', ('p1', 'p2')),
    ('TMP37', '', ('p3', 'p1', 'p2')),
    ('TMP37', 'SOT-23-5', ('p1', 'p3', '?', 'p3', 'p2')),
    ('LM35', '', ('p3', 'p1', 'p2')),
    ('LM35', 'SOIC-8 1.27mm', ('p1', '?', '?', 'p2', '?', '?', '?', 'p3')),
    ('TMP36', '', ('p3', 'p1', 'p2')),
    ('TMP36', 'SOT-23-5', ('p1', 'p3', '?', 'p3', 'p2')),
    ('TMP36', 'SOIC-8 1.27mm', ('p1', '?', '?', 'p2', 'p3', '?', '?', 'p3')),
])
def test_numbered_pads_follow_physical_pinout(kind, package, expected):
    scene = CircuitScene()
    item = scene.place_component(kind, QPointF())
    pins = scene.extract_netlist()
    for index in range(1, len(item.all_pin_positions_scene()) + 1):
        assert f'{item.name}__p{index}' in pins
        setattr(item, f'node{index}', f'p{index}')
    item.footprint_name = package or item.footprint_name
    board = build_pcb_board(scene)
    footprint, = board.footprints
    assert not board.warnings
    assert footprint.footprint_name == item.footprint_name
    assert tuple(pad.net for pad in footprint.pads) == expected
    assert not [issue for issue in board.check_drc() if issue.severity == 'error']


def test_package_change_and_project_round_trip():
    scene = CircuitScene()
    sensor = scene.place_component('TMP36', QPointF(), value=0,
                                   node1='reading', node2='0', node3='vcc')
    sensor.footprint_name = 'SOT-23-5'
    amp = scene.place_component('TL081', QPointF(200, 0))
    amp.footprint_name = 'SOIC-8 1.27mm'
    amp.node4, amp.node5 = 'vcc', 'vee'

    restored = CircuitScene()
    DocumentController._load_sheet_data(None, restored,
                                       DocumentController._serialize_sheet(None, scene))
    sensor, amp = restored.components
    assert (sensor.comp_type, sensor.value, sensor.footprint_name) == ('TMP36', 0, 'SOT-23-5')
    assert (amp.comp_type, amp.node4, amp.node5, amp.footprint_name) == (
        'TL081', 'vcc', 'vee', 'SOIC-8 1.27mm')

    editor = PcbEditorWidget(restored)
    footprint = editor.board.footprints[0]
    assert [pad.net for pad in footprint.pads] == ['reading', 'vcc', '?', 'vcc', '0']
    editor.apply_properties(footprint, {'footprint_name': 'TO-92 Inline P1.27mm'})
    assert [pad.net for pad in footprint.pads] == ['vcc', 'reading', '0']
    editor.apply_properties(footprint, {'footprint_name': 'SOIC-8 1.27mm'})
    assert [pad.net for pad in footprint.pads] == ['reading', '?', '?', '0', 'vcc', '?', '?', 'vcc']


@pytest.mark.parametrize('kind,sign,turn_on', [
    ('2N3904', 1, 4), ('2N3906', -1, -4), ('2N7002', 1, 5),
    ('BC547B', 1, 4), ('BC557B', -1, -4), ('BC847B', 1, 4), ('BC857B', -1, -4),
])
def test_named_transistors_switch_current(kind, sign, turn_on):
    scene = CircuitScene()
    transistor = scene.place_component(kind, QPointF(), node1='out', node2='0', node3='control')
    components = build_engine_components_for_item(transistor, scene.extract_netlist())
    for control, on in ((0, False), (turn_on, True)):
        result = MNASolver().solve_dc([
            *components, VoltageSource('Vs', 'supply', '0', sign * 5),
            VoltageSource('Vin', 'in', '0', control),
            Resistor('Rload', 'supply', 'out', 1000),
            Resistor('Rin', 'in', 'control', 10_000),
        ])
        assert result['success'] and not result.get('warning'), result
        voltage = abs(result['voltages']['out'])
        assert voltage < 1 if on else voltage > 4.9
