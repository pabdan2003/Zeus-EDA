from types import SimpleNamespace

import pytest

from nodalab.spice import export_netlist, format_value, parse_netlist, parse_value


def test_spice_numbers_use_standard_milli_and_meg_suffixes():
    assert parse_value("4.7k") == 4700
    assert parse_value("2m") == 0.002
    assert parse_value("1Meg") == 1_000_000
    assert parse_value("10uF") == pytest.approx(10e-6)
    assert format_value(0.0000047) == "4.7u"


def test_parse_basic_spice_primitives_and_ac_source():
    result = parse_netlist("""Example
V1 in 0 DC 5
R1 in out 1k
C1 out 0 10u
V2 ac 0 DC 0 AC 1 90
.op
""")

    assert [(item.name, item.kind, item.node1, item.node2)
            for item in result.elements] == [
                ("V1", "V", "in", "0"), ("R1", "R", "in", "out"),
                ("C1", "C", "out", "0"), ("V2", "VAC", "ac", "0"),
            ]
    assert [item.value for item in result.elements] == pytest.approx([5.0, 1000.0, 10e-6, 1.0])
    assert result.elements[-1].phase_deg == 90.0
    assert result.warnings == []


def test_export_uses_extracted_nodes_instead_of_placeholder_nodes():
    class Item:
        comp_type = "R"
        name = "R1"
        node1 = ""
        node2 = ""
        value = 1000.0

    text, warnings = export_netlist([Item()], {"R1__p1": "in", "R1__p2": "0"}, "Test")

    assert "R1 in 0 1k" in text
    assert "?" not in text
    assert warnings == []


def test_catalog_diodes_round_trip_by_model_name_and_ntc_exports_as_resistance():
    components = [
        SimpleNamespace(comp_type='BAT54', name='D1', node1='a', node2='0'),
        SimpleNamespace(comp_type='1N4733A', name='D2', node1='0', node2='b'),
        SimpleNamespace(comp_type='NTCLE100E3103JB0', name='RT1',
                        node1='c', node2='0', value=25),
    ]
    text, warnings = export_netlist(components, {}, 'Catalog')
    assert 'D1 a 0 D_NODALAB_BAT54' in text
    assert 'RS=2.2' in text and 'IBV=49m' in text
    assert warnings == ['D2: SPICE Zener curve approximated at its test current']
    result = parse_netlist(text)
    assert result.warnings == []
    assert [part.kind for part in result.elements] == ['BAT54', '1N4733A', 'R']
    assert result.elements[-1].value == 10_000


def test_global_parameters_resolve_forward_references_and_continuations():
    result = parse_netlist("""Parameter test
.PARAM MAIN={base * 2 + 5k} CUT=2e-3
+ base=10k
R1 input out {main / 5}
C1 out 0 '{cut * 1u}'
V1 input 0 DC { 2 ** 3 - 3 }
.end
Rignored input 0 3
""")
    assert [element.name for element in result.elements] == ['R1', 'C1', 'V1']
    assert [element.value for element in result.elements] == pytest.approx([5000, 2e-9, 5])
    assert result.warnings == []


def test_parameters_reject_cycles_and_do_not_import_subcircuit_internals():
    result = parse_netlist("""Example
.param first={second+1} second={first+1}
R1 a 0 {first}
R2 b 0 {unbound}
R3 c 0 {1 / 0}
.subckt internals A B
Rhidden A B 1k
.ends
R4 out 0 42
""")
    assert [element.name for element in result.elements] == ['R4']
    assert any('cyclic' in warning for warning in result.warnings)
    assert any('undefined parameter' in warning for warning in result.warnings)
    assert any('non-finite result' in warning for warning in result.warnings)


def test_spice_power_precedence_and_engineering_units():
    assert parse_value('2^3^2') == 512
    assert parse_value('-2^2') == -4
    assert parse_value('2^-2') == .25
    assert parse_value('400mil') == pytest.approx(.01016)


def test_inline_diode_model_reaches_rust_solver_and_survives_export():
    import math
    from nodalab.engine import MNASolver, Resistor, VoltageSource
    from nodalab.ui.scene import build_engine_components_for_item

    result = parse_netlist("""Model example
.PARAM leakage=2n
D1 a 0 hs
.MODEL hs D(IS={leakage*2} N=1.7
+ RS=15 CJ0=3p)
""")
    diode, = result.elements
    assert diode.value == pytest.approx(4e-9)
    assert diode.diode_model == {'name': 'HS', 'n': 1.7, 'rs': 15.0}
    assert result.warnings == ['Line 4: HS: unsupported diode model fields: CJ0']
    item = SimpleNamespace(comp_type='D', name='D1', node1='a', node2='0', node3='',
                           value=diode.value, spice_diode_model=diode.diode_model)
    component, = build_engine_components_for_item(item, {})
    result = MNASolver().solve_dc([VoltageSource('V1','in','0',1), Resistor('R1','in','a',120), component])
    assert result['success']
    a = result['voltages']['a']
    current = (1 - a) / 120
    assert current == pytest.approx(4e-9 * math.expm1((a - 15 * current) / (1.7 * .02585)), rel=5e-4)
    exported, warnings = export_netlist([item], {}, 'Model')
    assert warnings == []
    assert parse_netlist(exported).elements[0].diode_model['rs'] == 15


def test_invalid_diode_model_reports_incompatible_parameters():
    parsed = parse_netlist('D1 a 0 Unknown\n.MODEL Unknown D(IS=0 N=-1 RS=3)')
    assert any('must be positive' in warning for warning in parsed.warnings)
    assert parsed.elements[0].diode_model is None


def test_rust_subcircuits_expand_nested_instances_and_isolate_local_nodes():
    result = parse_netlist("""Subcircuit regression
.param resistance=1k
X1 IN OUT Filter
X2 NEXT 0 FILTER
.subckt filter in out
Xdiv in tmp out Divide
C1 TMP 0 100n
.ends Filter
.subckt divide a tap b
R1 a tap {resistance * 2}
R2 tap b {resistance}
.ends
""")
    assert result.warnings == []
    r1, r2, cap1, r3, r4, cap2 = result.elements
    assert len({part.name for part in result.elements}) == 6
    assert (r1.node1, r2.node2, r3.node1, r4.node2) == ('IN', 'OUT', 'NEXT', '0')
    assert r1.node2 == r2.node1 == cap1.node1
    assert r3.node2 == r4.node1 == cap2.node1 and cap1.node1 != cap2.node1
    assert cap1.node2 == cap2.node2 == '0'
    assert [r.value for r in (r1, r2, r3, r4)] == [2000, 1000, 2000, 1000]


def test_structural_subcircuit_errors_do_not_import_partial_instances():
    result = parse_netlist("""Bad calls
Xwrong a b simple
Xrecursive a 0 recursive
Xmodel a 0 b simple gain=3
Xmissing a 0 unknown
.subckt simple a b c
R1 a b 1k
.ends
.subckt recursive in out
R1 in out 1k
Xagain in out recursive
.ends
Rgood a 0 33
""")
    assert [part.name for part in result.elements] == ['Rgood']
    assert len(result.warnings) == 4
    for reason in ('needs 3 node', 'recursive or deeply nested', 'overrides', 'unknown subcircuit'):
        assert any(reason in warning for warning in result.warnings)


def test_library_sections_and_nested_include_resolve_from_the_declaring_file(tmp_path):
    from nodalab.spice import parse_netlist_file

    libraries = tmp_path / 'vendor parts'
    libraries.mkdir()
    (libraries / 'defaults; shared.inc').write_text('.PARAM base=2k\n', encoding='utf-8')
    (libraries / 'filters.lib').write_text("""* Corner library
.LIB slow
.INC "defaults; shared.inc"
.SUBCKT cell a b PARAMS: r=base
R1 a b {2*r}
.ENDS cell
.ENDL slow
.LIB fast
.INCLUDE absent-file.inc
.SUBCKT cell a b r=1
R1 a b {r}
.ENDS
.ENDL fast
""", encoding='utf-8')
    (tmp_path / 'outer.inc').write_text('.LIB "vendor parts/filters.lib" SLOW\n', encoding='utf-8')
    source = tmp_path / 'source.cir'
    source.write_text("""Corner selection
.LIB outer.inc
X1 a 0 cell
X2 b 0 cell PARAMS: r = {base + 1k}
.end
.INCLUDE ignored.inc
""", encoding='utf-8')
    result = parse_netlist_file(source)
    assert result.warnings == []
    assert [element.value for element in result.elements] == [4000, 6000]


def test_local_parameters_models_and_nested_overrides_are_isolated():
    result = parse_netlist("""Local scopes
.PARAM scale=9 bias={2*scale} n=1.1
.MODEL shared D (IS=1n N={n})
Xone a 0 branch
Xtwo b 0 branch scale={scale / 3} floor=.8n
Dglobal c 0 shared
.SUBCKT branch in out PARAMS: scale=2 floor=2n
.PARAM choice={scale+1} n={1+scale/10} leakage={floor*choice}
.MODEL shared D(IS={leakage}, N={n}, RS={bias})
R1 in midway {bias * choice}
D1 midway out shared
X1 midway out inner N={n + .5}
.ENDS
.SUBCKT inner in out N=1
.MODEL shared D(IS={leakage} N={N} RS=4)
D1 in out SHARED
.ENDS
""")
    assert result.warnings == []
    ra, da, dchild_a, rb, db, dchild_b, global_diode = result.elements
    assert [ra.value, rb.value] == [54, 72]
    diodes = (da, dchild_a, db, dchild_b, global_diode)
    assert [d.value for d in diodes] == pytest.approx([6e-9, 6e-9, 3.2e-9, 3.2e-9, 1e-9])
    assert [d.diode_model['n'] for d in diodes] == pytest.approx([1.2, 1.7, 1.3, 1.8, 1.1])
    assert [d.diode_model['rs'] for d in diodes] == [18, 4, 18, 4, 0]
    assert len({d.diode_model['name'] for d in diodes}) == 5
    assert da.node1 == ra.node2 and db.node1 == rb.node2 and da.node1 != db.node1


def test_library_errors_report_the_reference_chain_and_do_not_silently_import(tmp_path):
    from nodalab.spice import parse_netlist_file

    source = tmp_path / 'source.cir'
    library = tmp_path / 'external.lib'
    source.write_text('Test\nR1 a 0 5\n.LIB external.lib TT\n', encoding='utf-8')
    library.write_text('.LIB FF\n.param a=2\n.ENDL FF\n', encoding='utf-8')
    with pytest.raises(ValueError, match=r'Line 3.*external\.lib.*missing .LIB section tt'):
        parse_netlist_file(source)
    library.write_text('.LIB TT\n.INCLUDE source.cir\n.ENDL TT\n', encoding='utf-8')
    with pytest.raises(ValueError, match=r'Line 3.*external\.lib:2.*recursive SPICE library'):
        parse_netlist_file(source)
    library.write_text('.LIB TT\n.INCLUDE absent.inc\n.ENDL TT\n', encoding='utf-8')
    with pytest.raises(ValueError, match=r'Line 3.*external\.lib:2.*absent\.inc'):
        parse_netlist_file(source)
    with pytest.raises(ValueError, match='library resolution requires a source file'):
        parse_netlist('.include absent.inc')


def test_invalid_local_models_and_parameters_do_not_leave_partial_instances():
    result = parse_netlist("""Test
X1 a b failed
X2 c d cyclic
X3 e f good
.SUBCKT failed in out
R1 in out 1k
.MODEL localmod NPN(IS=1n)
D1 in out localmod
.ENDS
.SUBCKT cyclic in out
R1 in out 1k
.PARAM x=y y=x
R2 in out {x}
.ENDS
.SUBCKT good in out
R1 in out 23
.ENDS
""")
    element, = result.elements
    assert element.value == 23
    assert any('unsupported local model type' in warning for warning in result.warnings)
    assert any('cyclic or deeply nested expression' in warning for warning in result.warnings)


def test_file_menu_import_uses_library_path_and_preserves_sheet_on_missing_dependency(tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QFileDialog, QMessageBox

    from main import MainWindow
    from tests.test_pcb_fabrication import _APP

    source = tmp_path / 'deck.cir'
    source.write_text('Test\n.INCLUDE parts.inc\nX1 in out stage factor=3\n', encoding='utf-8')
    parts = tmp_path / 'parts.inc'
    parts.write_text('.SUBCKT stage a b factor=2\nR1 a b {factor*1k}\n.ENDS\n', encoding='utf-8')
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *args: (str(source), ''))
    monkeypatch.setattr(QMessageBox, 'question', lambda *args: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, 'information', lambda *args: None)
    errors = []
    monkeypatch.setattr(QMessageBox, 'critical', lambda _, __, detail: errors.append(detail))
    window = MainWindow()
    try:
        window._import_spice()
        resistor, = window.scene.components
        assert (resistor.value, resistor.node1, resistor.node2) == (3000, 'in', 'out')
        parts.unlink()
        window._import_spice()
        assert list(window.scene.components) == [resistor]
        assert len(errors) == 1 and 'parts.inc' in errors[0]
    finally:
        window.close()


def test_spice_transistors_load_local_models_and_preserve_node_order_and_geometry(tmp_path):
    from PyQt6.QtCore import QPointF

    from nodalab.spice import parse_netlist_file
    from nodalab.ui.scene import CircuitScene, build_engine_components_for_item
    from nodalab.ui.document_controller import DocumentController
    from tests.test_pcb_fabrication import _APP

    library = tmp_path / 'devices.lib'
    library.write_text("""*. Models
.LIB TT
.PARAM process=1m
.SUBCKT cell c b e d g s PARAMS: gain=130
.MODEL apt NPN (IS=2f BF={gain} BR=2 NF=1.1 NR=1.3 VAF=90)
.MODEL fet PMOS (LEVEL=1 VTO=-0.75 KP={process} LAMBDA=.02)
Q1 c b e apt
M1 d g s s fet W={2u * gain / 130} L=1u
.ENDS
.ENDL
""", encoding='utf-8')
    source = tmp_path / 'circuit.cir'
    source.write_text('BJT/MOS model test\n.LIB devices.lib TT\nX1 c b e d g s cell\n', encoding='utf-8')
    result = parse_netlist_file(source)
    assert result.warnings == []
    bjt, mosfet = result.elements
    assert (bjt.kind, bjt.node1, bjt.node2, bjt.node3, bjt.value) == ('BJT_NPN', 'c', 'e', 'b', 130)
    assert (mosfet.kind, mosfet.node1, mosfet.node2, mosfet.node3) == ('PMOS', 'd', 's', 'g')
    assert mosfet.value == pytest.approx(.002)

    scene = CircuitScene()
    for i, element in enumerate(result.elements):
        item = scene.place_component(element.kind, QPointF(i * 100, 0), name=element.name,
                                     value=element.value, node1=element.node1, node2=element.node2,
                                     node3=element.node3)
        item.spice_transistor_model = element.transistor_model
    data = DocumentController._serialize_sheet(None, scene)
    restored = CircuitScene()
    DocumentController._load_sheet_data(None, restored, data)
    q, m = [build_engine_components_for_item(item, {})[0] for item in restored.components]
    assert (q.n_c, q.n_b, q.n_e, q.Is, q.Bf, q.Br, q.Nf, q.Nr, q.Vaf) == ('c', 'b', 'e', 2e-15, 130, 2, 1.1, 1.3, 90)
    assert (m.n_d, m.n_g, m.n_s, m.Vth, m.Kn, m.lam) == ('d', 'g', 's', -.75, .002, .02)
    exported, warnings = export_netlist(restored.components, {}, 'Export test')
    imported = parse_netlist(exported)
    assert warnings == imported.warnings == []
    for original, roundtrip in zip(result.elements, imported.elements):
        assert original.kind == roundtrip.kind
        assert {k: v for k, v in original.transistor_model.items() if k != 'name'} == {
            k: v for k, v in roundtrip.transistor_model.items() if k != 'name'}


def test_spice_transistor_diagnostics_exclude_wrong_bulk_and_model_level():
    result = parse_netlist("""Test
.MODEL good NMOS (VTO=.5 KP=2m)
.MODEL bad NMOS (LEVEL=8)
.MODEL p PNP(BF=90)
Mbad out gate source bulk good
Mlevel out gate source source bad
Q1 c b e p
V1 b 0 DC -0.65 AC 1
""")
    transistor, source = result.elements
    assert transistor.kind == 'BJT_PNP'
    assert source.dc_bias == -.65
    assert any('bulk must connect' in warning for warning in result.warnings)
    assert any('model level 8' in warning for warning in result.warnings)


def test_mos3_mobility_and_velocity_saturation_in_rust():
    from nodalab.engine.components import MOSFET, VoltageSource
    from nodalab.engine.mna import MNASolver

    parsed = parse_netlist("""MOS3 fixture
.MODEL speed NMOS (LEVEL=3 VTO=1 KP=1m THETA=.25 U0=500 VMAX=1e5)
M1 d g 0 0 speed W=1u L=1u
""")
    assert not parsed.warnings
    params = parsed.elements[0].transistor_model
    assert [params[key] for key in ('level', 'theta', 'u0', 'vmax')] == [3, .25, 500, 1e5]
    mos = MOSFET('M1', 'd', 'g', '0', level=3, theta=.25, u0=500, vmax=1e5, length=1e-6)
    overdrive = 2.0
    mobility = 1 / 1.5
    critical = 2 / mobility
    saturation = overdrive + critical - (overdrive**2 + critical**2)**.5

    for vd in (.5, 4.0):
        result = MNASolver().solve_dc([VoltageSource('VD', 'd', '0', vd),
                                       VoltageSource('VG', 'g', '0', 3.0), mos])
        assert result['success']
        channel = min(vd, saturation)
        expected = 1e-3 * mobility * channel * (overdrive - channel / 2) / (1 + channel / critical)
        assert mos.operating_point['Ids'] == pytest.approx(expected, abs=1e-8)
        assert abs(result['branch_currents']['VD']) == pytest.approx(expected, abs=1e-8)
        current, gm, _ = mos._ids_and_gm_gds(3, vd)
        varied = mos._ids_and_gm_gds(3.000001, vd)[0]
        assert gm == pytest.approx((varied - current) / .000001, rel=1e-6)
