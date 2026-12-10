"""Regresiones de persistencia del formato .csin."""
import os
import json

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox

from main import MainWindow
from nodalab.ui.scene import CircuitScene
from nodalab.pcb import PcbBoard, PcbSilk, PcbText, PcbTrack, PcbVia

_APP = QApplication.instance() or QApplication([])


def test_load_sheet_restores_digital_configuration():
    scene = CircuitScene()
    MainWindow._load_sheet_data(None, scene, {"components": [{
        "type": "AND", "name": "U1", "value": 0, "x": 0, "y": 0,
        "dig_inputs": 4, "dig_bits": 7, "dig_bits_adc": 10,
        "dig_vref": 4.2, "dig_clk": "CLOCKX", "dig_tpd_ns": 17,
        "dig_analog_node": "sense", "dig_input_nodes": ["A", "B"],
        "dig_input_neg": [True, False, True, False],
    }], "wires": []})

    item = scene.components[0]
    assert item.dig_inputs == 4
    assert item.dig_bits == 7
    assert item.dig_bits_adc == 10
    assert item.dig_vref == 4.2
    assert item.dig_clk == "CLOCKX"
    assert item.dig_tpd_ns == 17
    assert item.dig_analog_node == "sense"
    assert item.dig_input_nodes == ["A", "B"]
    assert item.dig_input_neg == [True, False, True, False]


def test_load_sheet_moves_old_rotated_meter_wire_endpoints_to_the_grid():
    scene = CircuitScene()
    MainWindow._load_sheet_data(None, scene, {
        'components': [{'type': 'MULTIMETER', 'name': 'XMM1', 'value': 0,
                        'x': 100, 'y': 100, 'angle': 90, 'meter_coupling': 'AC'}],
        'wires': [{'x1': 20, 'y1': 60, 'x2': 50, 'y2': 70},
                  {'x1': 20, 'y1': 140, 'x2': 50, 'y2': 130}],
    })
    meter = scene.components[0]
    assert meter.meter_coupling == 'AC'
    assert [wire.line().p2() for wire in scene.wires] == meter.all_pin_positions_scene()
    assert all(wire.line().dy() == 0 for wire in scene.wires)


def test_load_sheet_restores_paper_settings():
    scene = CircuitScene()

    MainWindow._load_sheet_data(None, scene, {
        "paper_format": "LETTER",
        "paper_visible": True,
        "title_block_visible": True,
        "title_block": {
            "title": "Fuente 10 V",
            "project": "Prueba",
            "author": "Pablo",
        },
        "components": [],
        "wires": [],
    })

    assert scene.paper_format == "LETTER"
    assert scene.paper_visible
    assert scene.title_block_visible
    assert scene.title_block["title"] == "Fuente 10 V"
    assert scene.title_block["author"] == "Pablo"
    assert scene.paper_rect().width() > scene.paper_rect().height()


def test_complete_pcb_survives_csin_only_copy_and_regeneration(tmp_path):
    window = MainWindow()
    try:
        window._open_pcb_editor()
        editor = window._active_pcb_editor()
        editor.board.tracks = [PcbTrack('B', points=[(12, 12), (20, 20)])]
        editor.board.vias = [PcbVia(20, 20, 'B')]
        editor.board.texts = [PcbText('Assembly', 20, 30, 'B.SilkS')]
        editor.board.layers[0].color = '#aa3344'
        editor.set_layer_visible('F.Mask', False)
        editor.board.footprints[0].pads[0].width_mm = 2.3
        custom_silk = PcbSilk('polyline', ((-2, -3), (2, -3)), 0.2)
        editor.board.footprints[0].silkscreen.append(custom_silk)
        editor._regenerate()
        assert editor.board.tracks and editor.board.vias and editor.board.texts
        assert editor.board.footprints[0].pads[0].width_mm == 2.3
        assert editor.board.footprints[0].silkscreen[-1] == custom_silk
        window._current_file = str(tmp_path / 'original.csin')
        window.documents._save_circuit()
        saved = json.loads((tmp_path / 'original.csin').read_text())
        expected = editor.board.to_dict()
        assert saved['pcb'] == expected
        assert PcbBoard.from_dict(saved['pcb']).to_dict() == expected
        assert json.loads((tmp_path / 'original.kpcb').read_text())['board'] == expected
        # A copied .csin remains self contained even without its companion.
        copy_dir = tmp_path / 'copy'
        copy_dir.mkdir()
        (copy_dir / 'project.csin').write_text(json.dumps(saved))
        window._open_circuit(str(copy_dir / 'project.csin'))
        window._open_pcb_editor()
        assert window._active_pcb_editor().board.to_dict() == expected
        # Save from the PCB tab refreshes both representations.
        window._active_pcb_editor().board.texts[0].text = 'Updated'
        window._save_circuit()
        assert json.loads((copy_dir / 'project.csin').read_text())['pcb']['texts'][0]['text'] == 'Updated'
    finally:
        window.close()


@pytest.mark.parametrize('pcb_open', [True, False])
def test_save_circuit_as_copies_pcb_without_touching_the_original(tmp_path, monkeypatch, pcb_open):
    window = MainWindow()
    try:
        original = tmp_path / 'original.csin'
        original_pcb = original.with_suffix('.kpcb')
        window._current_file = str(original)
        window._open_pcb_editor()
        assert window.documents._save_circuit()
        original_contents = original.read_bytes()
        pcb_contents = original_pcb.read_bytes()

        if pcb_open:
            board = window._active_pcb_editor().board
            board.texts.append(PcbText('Copy only', 20, 30))
            window.tab_widget.setCurrentIndex(0)
        else:
            window._open_circuit(str(original))
            assert window._active_pcb_editor() is None

        copy = tmp_path / 'copy.csin'
        monkeypatch.setattr(QFileDialog, 'getSaveFileName',
                            lambda *args: (str(copy), ''))
        window._save_circuit_as()

        saved = json.loads(copy.read_text())
        copied_pcb = json.loads(copy.with_suffix('.kpcb').read_text())
        assert saved['pcb_file'] == 'copy.kpcb'
        assert copied_pcb['source_circuit'] == 'copy.csin'
        assert copied_pcb['board'] == saved['pcb']
        assert original.read_bytes() == original_contents
        assert original_pcb.read_bytes() == pcb_contents
        if pcb_open:
            assert saved['pcb']['texts'][-1]['text'] == 'Copy only'
    finally:
        window.close()


def test_open_invalid_project_keeps_all_current_tabs(tmp_path, monkeypatch):
    window = MainWindow()
    try:
        scene = window.scene
        components = list(scene.components)
        window._open_pcb_editor()
        pcb = window._active_pcb_editor()
        window._current_file = str(tmp_path / 'original.csin')
        broken = tmp_path / 'invalid.csin'
        broken.write_text(json.dumps({'sheets': [
            {'name': 'Valid sheet', 'components': []},
            {'name': 'Invalid sheet', 'components': [{}]},
        ]}))
        errors = []
        monkeypatch.setattr(QMessageBox, 'critical', lambda *args: errors.append(args[-1]))

        window._open_circuit(str(broken))

        assert len(errors) == 1
        assert window._current_file == str(tmp_path / 'original.csin')
        assert window._active_pcb_editor() is pcb
        assert window._schematic_sheets()[0]['scene'] is scene
        assert scene.components == components
    finally:
        window.close()


def test_legacy_footprint_name_round_trips_to_nodalab_without_moving_pads():
    from PyQt6.QtCore import QPointF
    from nodalab.pcb import build_pcb_board
    from nodalab.ui.document_controller import DocumentController

    previous = 'Previous_3pin_Dbody_P2.54'
    current = 'NODALAB_3pin_Dbody_P2.54'
    scene = CircuitScene()
    transistor = scene.place_component('BJT_NPN', QPointF(), node1='collector')
    transistor.footprint_name = previous

    board = build_pcb_board(scene)
    assert board.footprints[0].footprint_name == current
    saved = board.to_dict()
    saved['footprints'][0]['footprint_name'] = previous
    restored = PcbBoard.from_dict(saved)
    assert restored.footprints[0].footprint_name == current
    assert restored.to_dict() == board.to_dict()

    restored_scene = CircuitScene()
    DocumentController._load_sheet_data(
        None, restored_scene, DocumentController._serialize_sheet(None, scene))
    assert restored_scene.components[0].footprint_name == current
