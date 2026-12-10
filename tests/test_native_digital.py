import json

import pytest
from pathlib import Path

from nodalab.engine.digital_engine import (
    BUF, BinaryCounter, DEMUX, DFF, DigitalSimulator, Gate, JKFF, LogicLevel,
    MUX, RAM, ROM, SRFF, ShiftRegister, TFF, Timer555, TristateBuffer,
)


def digital_workload():
    sim = DigitalSimulator()
    for gate in ('AND', 'OR', 'NAND', 'NOR', 'XOR', 'XNOR', 'BUF', 'NOT'):
        sim.add(Gate(gate, gate, ['A', 'B'], gate, t_pd=0.25, input_invert=[True]))
    sim.add(Timer555('555', '0', 'T', '555Q', 'RSTN', 'CTRL', 'B', 'DIS', 'VCC', t_pd=0.25))
    sim.add(TristateBuffer('TRI', 'A', 'B', 'TRI', active_high=False, t_pd=0.25))
    sim.add(DFF('DFF', 'A', 'CLK', 'DQ', 'DQN', reset='RST', set_='SET', t_pd=0.5))
    sim.add(SRFF('SRFF', 'A', 'B', 'SQ', 'SQN', t_pd=0.5))
    sim.add(JKFF('JKFF', 'A', 'B', 'CLK', 'JQ', 'JQN', reset='RST', set_='SET', t_pd=0.5))
    sim.add(TFF('TFF', 'A', 'CLK', 'TQ', 'TQN', reset='RST', set_='SET', t_pd=0.5))
    sim.add(ShiftRegister('LR', 2, 'B', 'CLK', 'LQ', load='LOAD', d_prefix='DATA', t_pd=0.5))
    sim.add(ShiftRegister('RR', 2, 'A', 'CLK', 'RQ', direction='right', t_pd=0.5))
    sim.add(BinaryCounter('C', 2, 'CLK', en='EN', reset='RST',
                          q_outputs=['C0'], carry='CARRY', t_pd=0.5))
    sim.add(MUX('MUX', ['A', 'C0'], ['B'], 'MOUT', t_pd=0.25))
    sim.add(DEMUX('DEMUX', 'MOUT', ['B'], 'DEMUX', t_pd=0.25))
    sim.add(ROM('ROM', ['B'], 'ROM', {0: 1, 1: 2}, data_bits=2, t_pd=0.25))
    sim.add(RAM('RAM', ['B'], ['DATA0', 'DATA1'], 'RAM', 'CLK', 'WR', data_bits=2, t_pd=0.5))
    stimuli = {
        0: [('A', 1), ('B', 0), ('T', 1), ('RSTN', 1), ('CLK', 0),
            ('EN', 1), ('DATA0', 1), ('DATA1', 0), ('WR', 1), ('LOAD', 1)],
        1: [('CLK', 1), ('T', 0), ('A', 0)],
        2: [('CLK', 0), ('B', 1), ('DATA0', 0), ('DATA1', 1)],
        3: [('CLK', 1), ('LOAD', 0), ('A', 1)],
        4: [('CLK', 0), ('B', 0), ('WR', 0), ('RST', 1)],
        5: [('CLK', 1), ('SET', 1), ('RST', 0)],
        6: [('CLK', 0), ('RSTN', 0), ('SET', 0)],
        7: [('CLK', 1), ('A', 1), ('B', 1)],
    }
    for time, changes in stimuli.items():
        for net, value in changes:
            sim.set_input(net, value, at=time)
    return sim


def test_native_timing_and_models_match_the_pre_migration_event_fixture():
    sim = digital_workload()
    chunks = [sim.run(until=end) for end in (2.4, 4.25, 8)]
    result = [[[event.time, event.net, event.value, event.source] for event in chunk]
              for chunk in chunks]
    path = Path(__file__).with_name('data') / 'digital_events.json'
    assert result == json.loads(path.read_text())
    assert sim.events_count == sum(map(len, chunks)) == sum(map(len, sim.history.values()))
    assert sim.value_at('A', 0.9) == 1
    assert sim.value_at('A', 1.0) == 0


def test_advance_keeps_history_and_reset_preserves_future_events():
    sim = DigitalSimulator().add(BUF('B', 'clk', 'q', t_pd=0.125))
    sim.set_clock('clk', period=1.0, until=1.0)
    sim.set_input('future', 1, at=4)
    assert sim.advance(2) == 6
    assert sim.history['q'] == [(0.125, 1), (0.625, 0), (1.125, 1)]
    sim.reset(preserve_events=True)
    assert not sim.history and not sim.nets and sim.events_count == 0
    assert sim.advance(4) == 1
    assert sim.nets == {'future': 1}


def test_ram_keeps_bits_above_native_integer_width():
    sim = DigitalSimulator()
    data_in = [f'D{i}' for i in range(70)]
    sim.add(RAM('R', ['A'], data_in, 'Q', 'CLK', 'WR', data_bits=70))
    sim.set_input('WR', 1, at=0).set_input('D69', 1, at=0)
    sim.set_input('CLK', 1, at=1)
    sim.advance(2)
    assert sim.final_value('Q69') == 1
    sim.set_input('A', 1, at=3)
    sim.advance(4)
    assert sim.final_value('Q69') == 0
    sim.set_input('A', 0, at=5)
    sim.advance(6)
    assert sim.final_value('Q69') == 1


def test_digital_levels_keep_existing_binary_semantics():
    sim = DigitalSimulator().add(TristateBuffer('B', 'A', 'enable', 'Q'))
    sim.set_input('A', LogicLevel.Z)
    sim.set_input('enable', 0)
    sim.advance(1)
    assert sim.final_value('A') == 1
    assert sim.final_value('Q') == LogicLevel.X == LogicLevel.L


def test_editor_settle_enforces_a_limit_on_oscillating_feedback():
    simulator = DigitalSimulator()
    simulator.add(Gate('NOT1', 'NOT', ['loop'], 'loop'))
    with pytest.raises(RuntimeError, match='did not settle'):
        simulator.settle({})
    assert not list(simulator.history)
