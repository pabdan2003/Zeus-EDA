import struct

import pytest

from nodalab.engine.native_exchange import inspect_exchange
from nodalab.engine.native_firmware_clock import cycle_time


def test_vcd_preserves_logic_states_equal_timestamps_and_aliases():
    result = inspect_exchange(b"""
        $timescale 10 ns $end
        $scope module top $end
        $var wire 4 ! bus [3:0] $end
        $scope module child $end
        $var wire 4 ! input [3:0] $end
        $upscope $end
        $upscope $end
        $enddefinitions $end
        $dumpvars bX ! $end
        #5 b1 ! b01xZ !
        #10 bz !
    """, 'vcd')
    assert result['seconds_per_tick'] == pytest.approx(1e-8)
    assert result['signals'] == [{
        'width': 4,
        'names': ['top.bus [3:0]', 'top.child.input [3:0]'],
        'transitions': [[0, 'XXXX'], [5, '0001'], [5, '01XZ'], [10, 'ZZZZ']],
    }]


def record(record_type, data_type, payload=b''):
    return struct.pack('>HBB', 4 + len(payload), record_type, data_type) + payload


def gds_real(value):
    exponent = 64
    while value < 1 / 16:
        value *= 16
        exponent -= 1
    return struct.pack('>Q', exponent << 56 | round(value * (1 << 56)))


def test_gds_hierarchy_counts_repeated_refs_and_layers():
    child = (record(5, 2, bytes(24)) + record(6, 6, b'CELL')
             + record(8, 0) + record(13, 2, b'\x00\x2a') + record(14, 2, b'\x00\x07')
             + record(16, 3, struct.pack('>10i', 0, 0, 0, 1, 1, 1, 1, 0, 0, 0))
             + record(17, 0) + record(7, 0))
    references = (record(10, 0) + record(18, 6, b'CELL') + record(16, 3, bytes(8))
                  + record(17, 0) + record(11, 0) + record(18, 6, b'CELL')
                  + record(19, 2, struct.pack('>HH', 2, 3)) + record(16, 3, bytes(24))
                  + record(17, 0))
    top = record(5, 2, bytes(24)) + record(6, 6, b'TOP\0') + references + record(7, 0)
    stream = record(2, 6, b'LAB\0') + record(3, 5, gds_real(.001) + gds_real(1e-9))
    stream += child + top + record(4, 0)
    result = inspect_exchange(stream, 'gds')
    layout = inspect_exchange(stream, 'layout')
    cells = {cell['name']: cell for cell in layout['cells']}
    assert cells['CELL']['shapes'][0]['layer'] == [42, 7]
    array = cells['TOP']['shapes'][1]
    assert (array['cols'], array['rows']) == (2, 3)
    from nodalab.ui.silicon import geometry
    array['xy'] = [[10, 20], [20, 20], [10, 50]]
    array['angle'] = 90
    array['mirror'] = True
    paths = list(geometry(cells, 'TOP'))
    assert len(paths) == 7
    last = paths[-1][1].boundingRect()
    assert (last.x(), last.y(), last.width(), last.height()) == pytest.approx((15, 40, 1, 1))

    assert result['dbu_m'] == pytest.approx(1e-9)
    assert result['top'] == ['TOP'] and not result['missing'] and not result['cyclic']
    assert result['cells'][0]['layers'] == [[42, 7, 1]]
    assert result['cells'][1]['references'] == {'CELL': 7}
    with pytest.raises(ValueError, match='incomplete'):
        inspect_exchange(stream[:-4], 'gds')


def test_firmware_clock_uses_absolute_cycles_and_rejects_regression():
    assert cycle_time(16_000_000, 4, 6) == pytest.approx((375e-9, 125e-9))
    with pytest.raises(ValueError):
        cycle_time(16_000_000, 6, 5)
