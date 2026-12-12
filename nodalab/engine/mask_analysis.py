"""Bridge from the layout snapshot to IHP rule markers and the native transient solver."""
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from .native_eda_jobs import active_project, mask_job, run_eda_job


def live_drc(data, top):
    with TemporaryDirectory() as tmp:
        project, folder = active_project(tmp, data, top, live=True)
        result = run_eda_job(project, 'asic', folder)
        check = result['drc'][0]
        if check['violations'] is None:
            raise ValueError(check['error'] or 'DRC failed')
        markers = []
        for _, item in ET.iterparse(Path(result['folder']) / 'drc-main.lyrdb'):
            if item.tag != 'item':
                continue
            if item.findtext('cell') == top:
                coords = re.findall(r'([-+\d.eE]+),([-+\d.eE]+)', ' '.join(
                    v.text or '' for v in item.findall('values/value')))
                if coords:
                    xs, ys = zip(*[(float(x), float(y)) for x, y in coords])
                    markers.append((item.findtext('category'), min(xs), min(ys), max(xs), max(ys)))
            item.clear()
            if len(markers) == 500:
                break
        return check['violations'], markers


def read_pex(path):
    with open(path, 'rb') as source:
        raw = source.read(512 * 1024 + 1)
    if len(raw) > 512 * 1024:
        raise ValueError('KPEX preview limited to 512 KiB')
    return mask_job('pex', netlist=raw.decode('ascii'))


def simulate_pex(model, source, output, ground, supply, voltage, period, corner="tt", temp=27, seed=1):
    from .components import Resistor, Capacitor, VoltageSource, VoltageSourceAC
    from .mna import MNASolver
    pins = [source, output, ground] + ([supply] if supply else [])
    if len(set(pins)) != len(pins) or set(pins) != set(model['ports']) or '0' in pins and ground != '0':
        raise ValueError('Select distinct input, output, ground and optional supply for all ports.')
    if any(card[0].startswith('X') for card in model['devices']):
        from .native_eda_jobs import _tool
        import numpy as np
        with TemporaryDirectory() as work:
            sim = dict(devices=model['devices'], pins=pins, seed=seed, corner=corner, temp=temp,
                       voltage=voltage, period=period, work=work,
                       ngspice=_tool('ngspice',{},Path.home()),eda=str(Path.home()/'.nodalab/eda'))
            return tuple(np.asarray(v) for v in mask_job('psp', simulation=sim))
    def node(pin):
        return '0' if pin == ground else pin
    parts = [VoltageSourceAC('Vstim', source, '0', voltage/2, 1/period,
                             mode='peak', waveform='square', offset=voltage/2)]
    if supply:
        parts.append(VoltageSource('Vbias', supply, '0', voltage))
    for name, *args in model['devices']:
        a, b, value = args
        parts.append((Resistor if name[0]=='R' else Capacitor)(name, node(a), node(b), value))
    result = MNASolver().solve_transient(parts, 2*period, period/400, method='euler',
                                        adaptive=False, max_steps=810, max_runtime_s=15)
    if not result['success'] or not len(result['time']) or result['time'][-1] < 1.999*period:
        raise ValueError(result.get('error') or 'Transient simulation incomplete')
    return result['time'], result['voltages'][source], result['voltages'][output]
