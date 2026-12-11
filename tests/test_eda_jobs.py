from pathlib import Path
import shutil

import pytest

from nodalab.engine.native_eda_jobs import RtlSession, load_eda_project, run_eda_job
from nodalab.engine.native_exchange import inspect_exchange

EXAMPLE = Path(__file__).resolve().parents[1] / 'examples' / 'rtl-cosimulation'
requires_icarus = pytest.mark.skipif(not all(shutil.which(n) for n in ('iverilog', 'vvp')),
                                   reason='Icarus Verilog is optional')


@requires_icarus
def test_rust_runs_testbench_and_exposes_vcd(tmp_path):
    project = load_eda_project(EXAMPLE / 'testbench.json', 'testbench')
    result = run_eda_job(project, 'testbench', tmp_path)
    assert result['compile']['status'] == result['simulation']['status'] == 0, result
    assert 'Register test passed' in result['simulation']['stdout']
    trace, = result['traces']
    vcd = inspect_exchange(Path(trace).read_bytes(), 'vcd')
    assert any(value == 'X' for sig in vcd['signals'] for _, value in sig['transitions'])

    failed = tmp_path / 'failed.sv'
    failed.write_text('module failure; initial $fatal(1, "test failed"); endmodule\n')
    project.update(top='failure', sources=[str(failed)])
    result = run_eda_job(project, 'testbench', tmp_path)
    assert result['compile']['status'] == 0 and result['simulation']['status'] != 0
    assert 'test failed' in result['simulation']['stdout']


@requires_icarus
def test_rtl_steps_a_real_schematic_and_preserves_unknown(tmp_path):
    from PyQt6.QtCore import QPointF
    from main import MainWindow
    from tests.test_pcb_fabrication import _APP

    window = MainWindow()
    window._clear_circuit()
    source = window.scene.place_component('LOGIC_STATE', QPointF(0, 0), node1='DIN', value=1)
    source.value = 1
    window.scene.place_component('R', QPointF(300, 0), node1='DOUT', node2='0', value=10_000)
    session = RtlSession(load_eda_project(EXAMPLE / 'schematic-rtl.json', 'rtl'))
    try:
        nets = {'DIN', 'DOUT'}
        before, _ = window.simulation.sample_rtl_circuit(nets, {})
        first = session.step({'DIN': before['DIN']})
        assert first['cycle'] == 1 and first['seconds'] == pytest.approx(10e-9 + 1e-12)
        after, _ = window.simulation.sample_rtl_circuit(nets, first['drivers'])
        assert after['DOUT'] == pytest.approx(3.3, abs=.001)
        source.value = 0
        before, _ = window.simulation.sample_rtl_circuit(nets, first['drivers'])
        second = session.step({'DIN': before['DIN']})
        assert second['logic'] == {'DOUT': '0'} and second['cycle'] == 2
        third = session.step({})
        assert third['logic'] == {'DOUT': 'X'} and third['drivers'] == {}
    finally:
        session.close()
        window.close()


@pytest.mark.skipif(not shutil.which('git'), reason='The ASIC flow requires Git')
def test_asic_keeps_drc_markers_and_distinguishes_lvs_mismatch(tmp_path):
    import subprocess
    import sys

    if sys.platform == 'win32':
        pytest.skip('Uses a POSIX executable fixture')
    pdk = tmp_path / 'checkout'
    tech = pdk / 'libs.tech' / 'klayout' / 'tech'
    for deck in ('drc/ihp-sg13g2.drc', 'lvs/sg13g2.lvs'):
        path = tech / deck
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    subprocess.run(['git', 'init', '-q', pdk], check=True)
    subprocess.run(['git', '-C', pdk, 'add', '.'], check=True)
    subprocess.run(['git', '-C', pdk, '-c', 'user.name=CI', '-c', 'user.email=ci@example.invalid',
                    'commit', '-qm', 'fixture'], check=True)
    revision = subprocess.check_output(['git', '-C', pdk, 'rev-parse', 'HEAD'], text=True).strip()
    console = tmp_path / 'klayout'
    console.write_text(f'#!{sys.executable}\n' + """
from pathlib import Path
import sys

if '-v' in sys.argv:
    print('KLayout test fixture')
    raise SystemExit(0)
params = dict(arg.split('=', 1) for arg in sys.argv if '=' in arg)
report = Path(params['report'])
if report.suffix == '.lyrdb':
    report.write_text('<report-database>\\n<items>\\n<item>\\n</item>\\n</items>\\n</report-database>')
else:
    report.write_text('fixture cross-reference database')
    print("ERROR : Netlists don't match")
    raise SystemExit(1)
""")
    console.chmod(0o755)
    layout = tmp_path / 'layout.gds'
    schematic = tmp_path / 'layout.cdl'
    layout.touch()
    schematic.touch()
    project = dict(pdk=str(pdk), revision=revision, layout=str(layout),
                   schematic=str(schematic), top='cell', klayout=str(console), drc='core')
    drc = run_eda_job({**project, 'stage': 'drc'}, 'asic', tmp_path)['drc'][0]
    assert drc['status'] == 'violations' and drc['violations'] == 1
    assert Path(drc['markers']).exists()
    lvs = run_eda_job({**project, 'stage': 'lvs'}, 'asic', tmp_path)['lvs']
    assert lvs['status'] == 'mismatch' and Path(lvs['comparison']).exists()
    with pytest.raises(ValueError, match='revision mismatch'):
        run_eda_job({**project, 'stage': 'lvs', 'revision': '0' * 40}, 'asic', tmp_path)


@requires_icarus
def test_rtl_groups_simultaneous_edges_and_preserves_state():
    project = load_eda_project(EXAMPLE / 'multi-clock.json', 'rtl')
    session = RtlSession(project)
    try:
        edges = [session.edge({'DIN': 3.3}) for _ in range(7)]
        assert [edge['time_ps'] for edge in edges] == [100000, 200000, 250000, 300000, 400000, 500000, 600000]
        assert edges[2]['logic'] == {'FAST': '1', 'SLOW': '1'}
        assert edges[5]['changes'] == [{'port': 'fast_clk', 'high': True},
                                       {'port': 'slow_clk', 'high': False}]
        assert session.next_edge_ps() == 700000
    finally:
        session.close()


def test_static_power_drop_and_current_density(tmp_path):
    from nodalab.engine.native_eda_jobs import job_passed

    rails = {'supply_v': 1.2, 'pads': ['VDD'], 'loads_a': {'tap': .01, 'core': .02},
             'max_drop_v': .02,
             'segments': [
                 {'a': 'VDD', 'b': 'tap', 'ohms': .6, 'area_um2': 1.2, 'max_a_per_cm2': 2e6},
                 {'a': 'tap', 'b': 'core', 'ohms': .4, 'area_um2': .8},
             ]}
    result = run_eda_job(rails, 'power', tmp_path)
    assert result['worst_drop_v'] == pytest.approx(.026)
    assert result['segments'][0]['a_per_cm2'] == pytest.approx(2.5e6)
    assert not job_passed(result)
    with pytest.raises(ValueError, match='disconnected'):
        run_eda_job({**rails, 'pads': ['isolated']}, 'power', tmp_path)


@pytest.mark.skipif(not all(shutil.which(n) for n in ('verilator','verilator_coverage')),
                    reason='Verilator is optional')
def test_verilator_merges_seed_coverage_and_rejects_failed_assertion(tmp_path):
    from nodalab.engine.native_eda_jobs import job_passed

    project = load_eda_project(EXAMPLE / 'coverage.json', 'testbench')
    result = run_eda_job(project, 'testbench', tmp_path)
    assert job_passed(result), result['compile']
    assert [run['seed'] for run in result['runs']] == [7, 13]
    assert len(result['coverage']['inputs']) == 2
    assert 'DA:' in Path(result['coverage']['info']).read_text()
    # Run the same compiled testbench with its deliberately failing assertion.
    import subprocess
    exe = Path(result['folder']) / 'obj_dir/nodalab_tb'
    failed = subprocess.run([exe, '+fail'], cwd=tmp_path, capture_output=True)
    assert failed.returncode != 0 and b'intentional assertion' in failed.stdout + failed.stderr


def test_static_grid_from_flat_kpex_spice(tmp_path):
    netlist = tmp_path / 'parasitics.spice'
    netlist.write_text('.SUBCKT rail A B sub!\nRext_1 A B 2\nCext_1 B sub! 1f\n.ENDS rail\n')
    result = run_eda_job(dict(supply_v=1.2, pads=['A'], loads_a={'B': .012},
                            extracted_spice=str(netlist), subcircuit='rail'), 'power', tmp_path)
    assert result['node_drop_v']['B'] == pytest.approx(.024)
    assert result['segments'][0]['a_per_cm2'] is None


def test_dynamic_power_drop_self_heating_and_electromigration(tmp_path):
    import math

    from nodalab.engine.native_eda_jobs import job_passed

    step = 1e-6
    project = {
        'supply_v': 1.2, 'pads': ['VDD'], 'loads_a': {'RC': 0, 'heated': 0},
        'max_drop_v': .03,
        'segments': [
            {'a': 'VDD', 'b': 'RC', 'ohms': 10},
            {'a': 'VDD', 'b': 'heated', 'ohms': 1, 'area_um2': 1,
             'thermal': {'resistance_k_per_w': 1000, 'capacitance_j_per_k': 1e-8},
             'electromigration': {'activation_ev': .7, 'current_exponent': 2,
                                  'reference_k': 300, 'reference_a_per_cm2': 1e6,
                                  'reference_life_hours': 10000, 'min_life_hours': 10000}},
        ],
        'transient': {'step_s': step, 'ambient_k': 300, 'max_temperature_k': 300.01,
                      'capacitors': [{'a': 'RC', 'b': '0', 'farads': 1e-6}],
                      'probes': ['RC'], 'frames': [{'steps': 10, 'loads_a': {'RC': .01, 'heated': .01}}]},
    }
    result = run_eda_job(project, 'power', tmp_path)
    trace = result['transient']
    assert trace['probe_drop_v']['RC'][-1] == pytest.approx(.1 * (1 - (1.1 ** -10)))
    assert trace['worst_drop_time_s'] == pytest.approx(10 * step)
    heated = trace['segments'][1]
    assert heated['rms_a_per_cm2'] == pytest.approx(1e6)
    assert heated['thermal']['final_k'] == pytest.approx(300 + .1 * (1 - math.exp(-1)))
    assert heated['thermal']['exceeds_limit']
    assert heated['electromigration']['life_below_limit']
    assert not job_passed(result)
    assert trace['segments'][0]['electromigration'] is None

    transient = {**project['transient'], 'probes': ['missing']}
    with pytest.raises(ValueError, match='Unknown transient power-grid node'):
        run_eda_job({**project, 'transient': transient}, 'power', tmp_path)


def test_transient_spice_retains_extracted_capacitance(tmp_path):
    netlist = tmp_path / 'rail.spice'
    netlist.write_text('.SUBCKT rail VDD Q\nR1 VDD Q 1k\nC1 Q 0 1n\n.ENDS rail\n')
    project = dict(supply_v=1.2, pads=['VDD'], loads_a={'Q': 0},
                   extracted_spice=str(netlist), subcircuit='rail',
                   transient=dict(step_s=1e-6, ambient_k=300, probes=['Q'],
                                  frames=[dict(steps=1, loads_a={'Q': 0.001})]))
    result = run_eda_job(project, 'power', tmp_path)
    assert result['transient']['probe_drop_v']['Q'] == pytest.approx([0, .5])


def test_sg13g2_fixed_and_width_based_current_limits(tmp_path):
    project = {
        'supply_v': 1.2, 'pads': ['VDD'], 'loads_a': {'wire': .00038, 'via': .00041},
        'segments': [
            {'a': 'VDD', 'b': 'wire', 'ohms': 1, 'sg13g2': {'layer': 'Metal1', 'width_um': .2}},
            {'a': 'VDD', 'b': 'via', 'ohms': 1, 'sg13g2': {'layer': 'Via1'}},
        ],
        'transient': {'step_s': 1e-9, 'ambient_k': 400, 'probes': ['wire'], 'frames': [
            {'steps': 1, 'loads_a': {'wire': .0001, 'via': .0001}}
        ]},
    }
    result = run_eda_job(project, 'power', tmp_path)
    assert result['sg13g2_current_violations'] == 2
    assert result['segments'][0]['sg13g2']['limit_a'] == pytest.approx(.00036)
    assert result['segments'][1]['sg13g2']['limit_a'] == pytest.approx(.0004)
    assert result['transient']['segments'][1]['sg13g2']['temperature_above_rating']
