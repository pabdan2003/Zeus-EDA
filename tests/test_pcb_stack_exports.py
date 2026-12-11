from io import BytesIO
import tarfile
from zipfile import ZipFile

import pytest
from PyQt6.QtCore import QPointF

from nodalab.pcb import PcbBoard, PcbFootprint, PcbPad, PcbTrack, PcbVia
from nodalab.pcb_fabrication import (electrical_test_netlist, manufacturing_archive,
                                     odb_archive, step_assembly)
from nodalab.pcb_stack import default_stack
from nodalab.pcb_zones import PcbZone
from nodalab.pcb_model import PcbModel
from tests.test_pcb_fabrication import _APP


def multilayer_board():
    board = PcbBoard(outline=(20, 30, 26, 18))
    board.footprints = [
        PcbFootprint('J1', 'R', '', '', 26, 37, 0, 2, 2, [PcbPad(1, 0, 0, 'GND')]),
        PcbFootprint('J2', 'R', '', '', 34, 37, 0, 2, 2, [PcbPad(1, 0, 0, 'GND')]),
        PcbFootprint('U1', 'U', '', '', 42, 40, 90, 2, 2, [
            PcbPad(1, 0, 0, 'A_VERY_LONG_SUPPLY_NET', width_mm=.8, height_mm=1.2,
                   shape='rect', drill_mm=0, pad_type='smd', layers=('F.Cu',))], side='B.Cu'),
        PcbFootprint('H1', 'H', '', '', 37, 40, 0, 2, 2, [
            PcbPad(1, 0, 0, '?', drill_mm=1.1, pad_type='npth')]),
    ]
    board.vias.append(PcbVia(30, 37, 'GND'))
    board.set_stackup(default_stack(4))
    board.tracks.append(PcbTrack('GND', 'In2.Cu', .25, [(26, 37), (34, 37)]))
    board.zones.append(PcbZone('GND', 'In2.Cu', ((24, 35), (35, 35), (35, 40), (24, 40))))
    return board


def test_internal_copper_connects_through_pads_and_exports_with_real_layer_numbers():
    board = multilayer_board()
    assert board.vias[0].layers == ('F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu')
    island, = board.zone_islands()
    assert island.path().contains(QPointF(31, 39))
    assert not board.unrouted_connections()
    assert not board.check_drc()
    assert PcbBoard.from_dict(board.to_dict()).copper_layers == board.copper_layers
    with pytest.raises(ValueError, match='before removing'):
        board.set_stackup(default_stack(2))

    with ZipFile(BytesIO(manufacturing_archive(board))) as archive:
        assert b'FileFunction,Copper,L3,Inr' in archive.read('In2.Cu.gbr')
        assert b'FileFunction,Copper,L4,Bot' in archive.read('B.Cu.gbr')
        assert 'In2.Mask.gbr' not in archive.namelist()
    with tarfile.open(fileobj=BytesIO(odb_archive(board))) as archive:
        stack = archive.extractfile('nodalab/matrix/stackup.xml').read()
        assert b'StackupThickness="1.600000000"' in stack
        assert b'LayerName="INNER2" LayerType="SIGNAL"' in stack
        assert b'L ' in archive.extractfile('nodalab/steps/pcb/layers/inner2/features').read()


def test_ipc_356a_columns_alias_and_bottom_access():
    lines = electrical_test_netlist(multilayer_board()).decode().splitlines()
    assert 'P  IMAGE PRIMARY' in lines
    assert 'P NNAME N0001 A_VERY_LONG_SUPPLY_NET' in lines
    assert lines[-1] == '999'
    records = [line for line in lines if len(line) == 80]
    assert len(records) == 5
    bottom = next(line for line in records if line[:3] == '327')
    assert bottom[3:17].strip() == 'N0001'
    assert bottom[38:57] == 'A04X+022000Y+008000'
    assert bottom[72:74] == 'S1'
    assert next(line for line in records if line[:3] == '367')[32:38] == 'D1100U'
    assert next(line for line in records if line[20:26].strip() == 'VIA')[31:38] == 'MD0300P'


def test_step_assembly_includes_a_named_bottom_part_and_pcb_solid():
    board = multilayer_board()
    board.footprints[2].model_3d = PcbModel('case', ((0, 0, 0), (1, 0, 0), (0, 1, 1)),
                                           ((0, 1, 2),), ((20, 20, 20),))
    data = step_assembly(board)
    assert data.startswith(b'ISO-10303-21;')
    assert b'MANIFOLD_SOLID_BREP' in data
    assert b"NEXT_ASSEMBLY_USAGE_OCCURRENCE('U1','U1'" in data
    assert b'21.0000000,8.0000000,-1.8000000' in data
