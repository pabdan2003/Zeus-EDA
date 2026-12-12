"""FFI for the Rust SystemVerilog runner, RTL session and ASIC flow."""
import ctypes as c
from functools import lru_cache
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory, mkdtemp
from threading import Lock
from weakref import finalize

from .native_library import engine_symbol


@lru_cache(maxsize=None)
def _bind(name, arguments, result):
    function = engine_symbol(f'nodalab_{name}_v1')
    function.argtypes = list(arguments)
    function.restype = result
    return function


def _call(name, types, *args):
    output = _bind(name, types, c.c_void_p)(*args)
    if not output:
        raise RuntimeError('The EDA engine returned no result.')
    try:
        answer = json.loads(c.string_at(output))
    finally:
        _bind('eda_reply_free', (c.c_void_p,), None)(output)
    if 'error' in answer:
        raise ValueError(answer['error'])
    return answer['data']


def _encode(data):
    return json.dumps(data, allow_nan=False).encode()


def _path(value, home):
    return str((home / Path(value).expanduser()).resolve())


def _tool(name, project, home):
    if project.get(name):
        return _path(project[name], home)
    path = os.pathsep.join((os.environ.get('PATH', ''), '/opt/homebrew/bin', '/usr/local/bin',
                            str(Path.home() / '.nodalab/bin'), str(Path.home() / '.nodalab/eda/icarus/bin'),
                            str(Path.home() / '.nodalab/eda/kpex/bin'),
                            str(Path.home() / '.nodalab/eda/verilator/bin'), str(Path.home() / '.nodalab/eda/yosys/bin'),
                            str(Path.home() / '.nodalab/eda/make/bin'), '/Applications/klayout.app/Contents/MacOS',
                            '/Applications/KLayout.app/Contents/MacOS'))
    found = (shutil.which('gmake', path=path) if name == 'make' else None) or shutil.which(name, path=path)
    if not found:
        raise ValueError(f'Install {name} or set "{name}" to its executable in the project file.')
    # Virtual-environment console scripts and relocatable tools can rely on their original path.
    return os.path.abspath(found)


def load_eda_project(path, kind):
    path = Path(path).resolve()
    with path.open('rb') as source:
        data = source.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise ValueError('The EDA project exceeds 1 MiB.')
    project = json.loads(data)
    if not isinstance(project, dict):
        raise ValueError('The project must be a JSON object.')
    if kind in ('testbench', 'rtl', 'synthesis'):
        for key in ('sources', 'includes'):
            paths = project.get(key, [])
            if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
                raise ValueError(f'"{key}" must be an array of file paths.')
            project[key] = [_path(p, path.parent) for p in paths]
        if kind == 'synthesis':
            project['liberty'] = _path(project['liberty'], path.parent)
            tools = ['yosys']
        elif kind == 'testbench' and project.get('backend') == 'verilator':
            tools = ['verilator', 'verilator_coverage']
        else:
            tools = ['iverilog', 'vvp']
    elif kind == 'asic':
        for key in ('pdk', 'layout', 'schematic', 'pex_lvsdb'):
            if project.get(key):
                project[key] = _path(project[key], path.parent)
        tools = [] if project.get('stage') == 'pex' and project.get('pex_lvsdb') else ['klayout']
        if project.get('stage') in ('pex', 'all'):
            tools.append('kpex')
    elif kind == 'physical':
        for key in ('orfs', 'design_config'):
            project[key] = _path(project[key], path.parent)
        tools = ['make']
    elif kind == 'power':
        if project.get('extracted_spice'):
            project['extracted_spice'] = _path(project['extracted_spice'], path.parent)
        tools = []
    else:
        raise ValueError('Unknown EDA project type.')
    for name in tools:
        project[name] = _tool(name, project, path.parent)
    return project


def run_eda_job(project, kind, output_directory):
    code = {'testbench': 0, 'asic': 1, 'synthesis': 2, 'physical': 3, 'power': 4}[kind]
    work = mkdtemp(prefix=f'nodalab-{kind}-', dir=Path(output_directory).absolute())
    config = {**project, 'work': work}
    if kind == 'testbench':
        config.setdefault('timeout', 30)
    try:
        result = _call('run_eda_job', (c.c_uint8, c.c_char_p), code, _encode(config))
    except (OSError, ValueError, RuntimeError) as error:
        raise ValueError(f'{error}\n{work}') from error
    return {**result, 'folder': work}


class RtlSession:
    def __init__(self, project):
        self._handle = c.c_void_p()
        self._lock = Lock()
        self._directory = TemporaryDirectory(prefix='nodalab-rtl-')
        config = {**project, 'work': self._directory.name}
        try:
            _call('rtl_open', (c.c_char_p, c.POINTER(c.c_void_p)), _encode(config),
                  c.byref(self._handle))
            self._release = finalize(self, _bind('rtl_free', (c.c_void_p,), None), self._handle.value)
        except Exception:
            self.close()
            raise

    def step(self, voltages):
        with self._lock:
            return _call('rtl_step', (c.c_void_p, c.c_char_p), self._handle, _encode(voltages))

    def next_edge_ps(self):
        with self._lock:
            ticks = _bind('rtl_next', (c.c_void_p,), c.c_uint64)(self._handle)
            if not ticks:
                raise ValueError('The RTL session has no pending edges.')
            return ticks

    def edge(self, voltages):
        with self._lock:
            return _call('rtl_edge', (c.c_void_p, c.c_char_p), self._handle, _encode(voltages))

    def close(self):
        with self._lock:
            if self._handle:
                if hasattr(self, '_release'):
                    self._release()
                else:
                    _bind('rtl_free', (c.c_void_p,), None)(self._handle)
                self._handle = c.c_void_p()
            self._directory.cleanup()


def job_passed(result):
    if 'compile' in result:
        reports = [result['compile'], *(run['report'] for run in result['runs'])]
        coverage = result['coverage']
        if coverage is not None:
            reports.append(coverage['report'])
        return bool(result['runs']) and all(r and r['status'] == 0 and not r['timed_out'] for r in reports)
    if 'status' in result:
        return result['status'] in ('mapped', 'routed')
    if 'worst_drop_v' in result:
        transient = result.get('transient', {})
        return (
            result['drop_exceeds_limit'] is not True
            and result['current_density_violations'] == 0
            and result.get('sg13g2_current_violations', 0) == 0
            and transient.get('drop_exceeds_limit') is not True
            and not any(
                segment['peak_density_exceeds_limit'] is True
                or (segment['thermal'] or {}).get('exceeds_limit') is True
                or (segment.get('sg13g2') or {}).get('exceeds_at_105_c') is True
                or (segment.get('sg13g2') or {}).get('temperature_above_rating') is True
                or (segment['electromigration'] or {}).get('life_below_limit') is True
                for segment in transient.get('segments', ())
            )
        )
    return (all(check['status'] == 'clean' for check in result['drc'] or [])
            and (result['lvs'] is None or result['lvs']['status'] == 'match')
            and (result['pex'] is None or result['pex']['status'] == 'extracted'))


if __name__ == '__main__':
    import argparse

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('kind', choices=('testbench', 'asic', 'synthesis', 'physical', 'power'))
    cli.add_argument('project')
    cli.add_argument('output_directory')
    args = cli.parse_args()
    try:
        job = run_eda_job(load_eda_project(args.project, args.kind), args.kind, args.output_directory)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        cli.exit(2, f'{exc}\n')
    print(json.dumps(job, ensure_ascii=False, indent=2))
    raise SystemExit(0 if job_passed(job) else 1)


def mask_job(op, **params):
    return _call('run_eda_job', (c.c_uint8, c.c_char_p), 5, _encode(dict(op=op, **params)))


def active_project(directory, data, top, stage='drc', schematic='', live=False):
    """Persist the exact GDS snapshot and a reproducible verification project."""
    folder = Path(mkdtemp(prefix='sg13g2-', dir=directory))
    (folder / 'input.gds').write_bytes(data)
    config = dict(layout='input.gds', top=top, stage=stage, drc='core' if live else 'full',
                  pdk=str(Path.home() / '.nodalab/eda/ihp-open-pdk/ihp-sg13g2'),
                  revision='e73adb4045731ddec21634146d536380057f6a26')
    if schematic:
        config['schematic'] = str(Path(schematic).resolve())
    path = folder / 'verification.json'
    path.write_text(json.dumps(config, indent=2))
    return load_eda_project(path, 'asic'), folder
