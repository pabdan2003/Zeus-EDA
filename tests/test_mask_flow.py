from pathlib import Path
import pytest

from nodalab.engine.native_eda_jobs import mask_job
from nodalab.engine.native_exchange import inspect_exchange, write_layout
from nodalab.engine.mask_analysis import simulate_pex


def test_saved_ports_and_cells():
    data = Path('examples/asic/mask-inverter/INV.gds').read_bytes()
    result = inspect_exchange(data,'layout')
    cells = {c['name']:c for c in result['cells']}
    assert result['top'] == ['INV']
    assert {s['label'] for s in cells['INV']['shapes'] if 'label' in s} == {'A','Y','VSS','VDD'}
    for cell in cells.values():
        for i,shape in enumerate(cell['shapes']):
            shape['original'] = i
    assert write_layout(data,cells) == data


@pytest.mark.parametrize('pmos',[True,False])
def test_device(pmos):
    shapes = mask_job('mos',pmos=pmos,w=1000,l=130,n=3,origin=[-500,200])
    assert sum(s['layer']==[5,0] for s in shapes)==4
    assert any(s['layer']==[31,0] for s in shapes)==pmos
    assert all(v%5==0 for s in shapes for pt in s['xy'] for v in pt)
    with pytest.raises(ValueError):
        mask_job('mos',pmos=pmos,w=1000,l=122,n=3,origin=[0,0])


def test_route_clearance_and_width():
    options = dict(layer=8,width=200,start=[0,0],end=[3000,0])
    assert mask_job('width',layer=8,width=155)['violation']
    assert not mask_job('width',layer=8,width=160)['violation']
    assert mask_job('route',**options,obstacles=[])['xy']==[[0,0],[3000,0]]
    xy = mask_job('route',**options,obstacles=[[1000,-500,1500,500]])['xy']
    assert len(xy)==4 and abs(xy[1][1])>=820
    assert all(x==a or y==b for (x,y),(a,b) in zip(xy,xy[1:]))
    with pytest.raises(ValueError):
        mask_job('route',**options,obstacles=[[30,30,120,120]])


def test_extracted_rc_is_simulated():
    net = '.SUBCKT DUT A Y VSS\nR1 A Y 1k\nC1 Y VSS 100f\n.ENDS DUT'
    model = mask_job('pex',netlist=net)
    assert model['devices'][1][-1]==pytest.approx(1e-13,abs=1e-18)
    t, vi, vo = simulate_pex(model,'A','Y','VSS','',1.2,1e-9)
    assert len(t)==len(vo) and vi[300]<.01
    assert .05<vo[300]<.16
    with pytest.raises(ValueError):
        mask_job('pex',netlist=net.replace('C1','Z1'))
