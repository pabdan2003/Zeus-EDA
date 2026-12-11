from dataclasses import replace
from io import BytesIO, StringIO
import tarfile
from zipfile import ZipFile

from PyQt6.QtCore import QPointF
import pytest

from nodalab.pcb import PcbBoard, PcbRule
from nodalab.pcb_fabrication import fabrication_geometry, manufacturing_archive, odb_archive
from nodalab.pcb_routing import bga_escape, import_bga
from nodalab.pcb_stack import default_stack
from tests.test_pcb_fabrication import _APP


def thin_board():
    board = PcbBoard(width_mm=15, height_mm=15, outline=(0, 0, 15, 15), rules=PcbRule(.075, .075, .2, .2))
    board.set_stackup(tuple(replace(layer, thickness=.08) if index % 2 else layer
                            for index, layer in enumerate(default_stack(6))))
    return board


@pytest.mark.parametrize('side,destination,drills,odb_layer', [
    ('F.Cu', 'In2.Cu', ('Laser-L1-L2-entry-L1.drl', 'Laser-L2-L3-entry-L2.drl'), 'laser_l1_l2_e1'),
    ('B.Cu', 'In3.Cu', ('Laser-L5-L6-entry-L6.drl', 'Laser-L4-L5-entry-L5.drl'), 'laser_l5_l6_e6'),
])
def test_bga_in_pad_stack_round_trip_and_fabrication(side, destination, drills, odb_layer):
    board = thin_board()
    grid = 'ball,x_mm,y_mm,net\n' + ''.join(
        f'{chr(65 + i)}{j + 1},{j * .5},{i * .5},N{i}{j}\n'
        for i in range(4) for j in range(4))
    footprint = import_bga(StringIO(grid), 'U1', .28, QPointF(7, 7))
    footprint.side = side
    board.footprints.append(footprint)
    traces, vias, failures = bga_escape(board, footprint, destination, 'laser', .075, in_pad=True)
    assert (len(traces), len(vias), failures) == (16, 32, [])
    board.tracks.extend(traces)
    board.vias.extend(vias)
    restored = PcbBoard.from_dict(board.to_dict())
    assert restored.to_dict() == board.to_dict()
    assert not [issue for issue in restored.check_drc() if issue.severity == 'error']
    assert bga_escape(restored, restored.footprints[0], destination, 'laser', .075, in_pad=True) == ([], [], [])
    for trace in traces:
        first, second = [via for via in vias if via.net == trace.net]
        assert first.in_pad and not second.in_pad
        assert first.copper_filled and second.copper_filled
        assert first.laser_entry == side and destination in second.layers
        assert (first.x_mm, first.y_mm) == (second.x_mm, second.y_mm) == trace.points[0]
    with ZipFile(BytesIO(manufacturing_archive(restored))) as output:
        for name in drills:
            data = output.read(name)
            assert b'FILL=COPPER;CAP=COPPER;IPC4761=VII' in data
            assert sum(line.startswith(b'X') for line in data.splitlines()) == 16
        assert len(output.read('Laser-treatment.csv').splitlines()) == 33
    with tarfile.open(fileobj=BytesIO(odb_archive(restored))) as output:
        feature_file = f'nodalab/steps/pcb/layers/{odb_layer}/features'
        features = output.extractfile(feature_file).read()
        assert b'@3 .via_in_pad' in features
        assert sum(line.endswith(b',3') for line in features.splitlines()) == 16
        assert len(output.extractfile('nodalab/misc/laser-treatment.csv').read().splitlines()) == 33
    assert fabrication_geometry(restored, finished=True)[2] == []


def test_stack_drill_exception_only_allows_a_shared_interface():
    board = thin_board()
    first, second = board.new_laser_stack(6, 6, 'NET', 'F.Cu', 'In2.Cu')
    board.vias.append(first)
    assert board.routing_error(second) is None
    for other in (replace(first), replace(second, net='OTHER'),
                  replace(second, laser_entry='In2.Cu'), replace(second, x_mm=6.01)):
        assert board.routing_error(other) is not None
    assert board.via_pad_error(replace(first, in_pad=True)) is not None


def test_manual_stack_placement_and_removal_are_atomic():
    from nodalab.ui.pcb_editor import PcbEditorWidget, PcbViaItem

    editor = PcbEditorWidget(board=thin_board())
    try:
        editor._pending_via = ('SIGNAL', ('F.Cu', 'In2.Cu'), 'stacked')
        assert editor._place_pending_via(QPointF(6, 6))
        assert len(editor.board.vias) == 2
        item = next(item for item in editor.scene.items() if isinstance(item, PcbViaItem)
                    and item.via.laser_entry == 'F.Cu')
        item.setSelected(True)
        assert editor.delete_selected()
        assert editor.board.vias == []
        assert editor.undo() and len(editor.board.vias) == 2
        assert editor.undo() and editor.board.vias == []
    finally:
        editor.close()
