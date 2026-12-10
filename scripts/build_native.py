"""Compile NODALAB's native engine for the current host."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'nodalab' / 'engine')
    args = parser.parse_args()

    environment = os.environ.copy()
    cargo = environment.get('CARGO', 'cargo')
    command = [cargo, 'rustc', '--manifest-path', str(ROOT / 'native' / 'Cargo.toml'),
               '--locked', '--release', '--lib', '--message-format=json-render-diagnostics']
    if sys.platform == 'darwin':
        environment.setdefault('MACOSX_DEPLOYMENT_TARGET', '12.0')
        command.extend(['--', '-C', 'link-arg=-Wl,-install_name,@rpath/libnodalab_engine.dylib'])
    try:
        build = subprocess.run(command, stdout=subprocess.PIPE, text=True, env=environment)
    except FileNotFoundError:
        parser.exit(1, 'Cargo and Rust 1.85+ are required. Install Rust or set CARGO.\n')

    library = None
    for line in build.stdout.splitlines():
        message = json.loads(line)
        if message['reason'] == 'compiler-message':
            diagnostic = message['message'].get('rendered')
            if diagnostic:
                sys.stderr.write(diagnostic)
        if message['reason'] == 'compiler-artifact' and 'cdylib' in message['target']['crate_types']:
            library = next(Path(name) for name in message['filenames']
                           if Path(name).suffix in ('.dylib', '.dll', '.so'))
    if build.returncode:
        raise SystemExit(build.returncode)
    if library is None:
        parser.exit(1, 'Cargo produced no NODALAB shared library.\n')

    destination = args.output_dir.resolve() / library.name
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as build_dir:
        output = Path(build_dir) / library.name
        shutil.copy2(library, output)
        subprocess.run([
            sys.executable, '-c',
            ('import ctypes, sys; lib = ctypes.CDLL(sys.argv[1]); '
             'lib.nodalab_run_transient_v1; lib.nodalab_run_dc_v1; '
             'lib.nodalab_solve_sparse_f64_v1; lib.nodalab_factor_sparse_c64_v1; '
              'lib.nodalab_solve_sparse_c64_v1; lib.nodalab_free_sparse_c64_v1; '
             'lib.nodalab_solve_dense_f64_v1; lib.nodalab_factor_dense_f64_v1; '
             'lib.nodalab_solve_dense_factor_f64_v1; lib.nodalab_free_dense_f64_v1; '
              'lib.nodalab_assemble_netlist_v2; lib.nodalab_run_ramp_v1; lib.nodalab_run_ac_sweep_v1; '
             'lib.nodalab_digital_new_v1; lib.nodalab_digital_run_v1; lib.nodalab_digital_settle_v1; '
             'lib.nodalab_mixed_digital_inputs_v1; lib.nodalab_mixed_quantize_v1; '
             'lib.nodalab_mixed_adc_v1; lib.nodalab_mixed_dac_v1; lib.nodalab_mixed_compare_v1; '
             'lib.nodalab_mixed_pwm_new_v1; lib.nodalab_mixed_pwm_free_v1; lib.nodalab_mixed_pwm_v1; '
             'lib.nodalab_mixed_hold_v1; lib.nodalab_mixed_run_v1; lib.nodalab_pcb_raster_v1'),
            str(output),
        ], check=True)
        output.replace(destination)
    print(destination)


if __name__ == '__main__':
    main()
