"""Portable topology tests and opt-in integration with the installed SG13G2 PDK."""
import os
from pathlib import Path
import pytest

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PyQt6.QtWidgets import QApplication
from nodalab.engine.native_exchange import inspect_exchange, write_layout
from nodalab.engine.mask_analysis import active_project, run_eda_job, read_pex, simulate_pex
from nodalab.ui.net_routing import route_all, islands

APP = QApplication.instance() or QApplication([])


def load(name):
    data = Path('examples/asic/multilayer', name+'.gds').read_bytes()
    design = inspect_exchange(data,'layout')
    return {cell['name']:cell for cell in design['cells']},design['top'][0]


@pytest.mark.parametrize('name,count,vias',[('INV-open',4,2),('ports',2,4)])
def test_complete_nets(name,count,vias):
    cells,top=load(name)
    result=route_all(cells,top,200)
    assert result['nets']==count and result['vias']==vias
    assert len(islands(cells,top)[0])==count
    cells[top]['shapes'].extend(result['shapes'])
    assert not route_all(cells,top,200)
    if name=='ports':
        assert {19,29,49,66} <= {s['layer'][0] for s in result['shapes']}


def test_conflicting_ports():
    cells,top=load('ports')
    cells[top]['shapes'].append(dict(layer=[8,25],xy=[[0,0]],label='OTHER'))
    with pytest.raises(ValueError,match='short'):
        route_all(cells,top,200)


@pytest.mark.skipif(not os.getenv('NODALAB_TEST_PSP'),reason='Requires KLayout, KPEX, ngspice and PSP103')
def test_psp_corners(tmp_path):
    cells,top=load('INV-open')
    cells[top]['shapes'].extend(route_all(cells,top,200)['shapes'])
    project,folder=active_project(tmp_path,write_layout(b'',cells),top,'all',
                                 'examples/asic/mask-inverter/INV.cdl',live=True)
    job=run_eda_job(project,'asic',folder)
    assert job['drc'][0]['violations']==0
    assert job['lvs']['status']=='match'
    assert (job['pex']['resistor_cards'],job['pex']['capacitor_cards'])==(21,56)
    circuit=read_pex(job['pex']['netlist'])
    import numpy as np
    def edge(t,v,rise):
        k=np.where((t[:-1]>=.99e-9)&((v[:-1]<.6)&(v[1:]>=.6) if rise else (v[:-1]>.6)&(v[1:]<=.6)))[0][0]
        return (t[k]+(t[k+1]-t[k])*(.6-v[k])/(v[k+1]-v[k]))*1e12
    for corner,fall,rise in [('tt',10.42,16.05),('ss',12.60,19.79),('ff',8.85,12.77),
                             ('sf',11.27,14.58),('fs',9.70,17.46)]:
        t,i,o=simulate_pex(circuit,'A','Y','VSS','VDD',1.2,1e-9,corner)
        assert edge(t,o,False)-edge(t,i,True)==pytest.approx(fall,abs=.25)
        assert edge(t,o,True)-edge(t,i,False)==pytest.approx(rise,abs=.25)


    samples = [simulate_pex(circuit,'A','Y','VSS','VDD',1.2,1e-9,'tt_stat',seed=k)
               for k in (1, 1, 2)]
    assert np.array_equal(samples[0][2], samples[1][2])
    assert not np.array_equal(samples[0][2], samples[2][2])


def test_shared_child_routed_once():
    from nodalab.ui.net_routing import route_hierarchy
    cells, child = load('ports')
    cells['parent'] = dict(shapes=[dict(ref=child, xy=[[x, 0]], cols=1, rows=1,
                                        mirror=False, angle=0, scale=1) for x in (0, 50000)])
    edits = route_hierarchy(cells, 'parent', 200)
    assert list(edits) == [child]
    assert edits[child]['nets'] == 2
    assert islands(cells, child)[0]  # no edits until committed
    cells[child]['shapes'].append(dict(ref='parent'))
    with pytest.raises((RuntimeError, ValueError), match='hierarchy'):
        route_hierarchy(cells, 'parent', 200)


def test_reorder_when_first_track_traps_a_terminal():
    from nodalab.engine.native_eda_jobs import mask_job
    nets = {'A': [[-4000,0,8], [4000,0,8]], 'B': [[0,900,8], [0,-2000,8]]}
    blocks = [dict(layer=8, net=name, rect=[x-150,y-150,x+150,y+150])
              for name,pins in nets.items() for x,y,_ in pins]
    # B can only leave through the bottom of this pocket. M2 covers the pocket.
    blocks.extend(dict(layer=8, net=None, rect=r) for r in
                  [[-1000,400,-700,1900], [700,400,1000,1900], [-1000,1600,1000,1900]])
    blocks.append(dict(layer=10, net=None, rect=[-1500,-500,1500,2500]))
    result = mask_job('nets', nets=nets, blocks=blocks, width=200)
    assert (result['nets'],result['retries']) == (2,1)
