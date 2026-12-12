"""Run AVR instruction simulation in a separate, fixed-protocol simavr process."""
from __future__ import annotations

from collections import deque
from pathlib import Path
import os
from queue import Empty, Queue
import shutil
import subprocess
from tempfile import TemporaryDirectory
import threading
import time

FLASH_BOUNDS = {'atmega328p': 32*1024, 'atmega2560': 256*1024, 'atmega32u4': 32*1024}


def find_helper():
    explicit = os.environ.get('NODALAB_AVR_RUNNER')
    if explicit:
        return shutil.which(os.path.expanduser(explicit))
    return (shutil.which(str(Path.home() / '.nodalab/bin/nodalab-avr-sim'))
            or shutil.which('nodalab-avr-sim'))


class AvrRunner:
    def __init__(self, runtime):
        self.runtime = runtime
        self.error = None
        self._done = threading.Event()
        self._thread = None
        self._process = None
        self._steps = Queue(maxsize=1)
        self.stepped = False
        chip = runtime.board_definition['mcu']
        self.serial_ports = ((1,) if chip == 'atmega32u4' else
                             (0, 1, 2, 3) if chip == 'atmega2560' else (0,))
        self._tx = {i: deque(maxlen=8192) for i in self.serial_ports}
        self._rx = {i: Queue(1024) for i in self.serial_ports}
        self.serial_available = False
        self._serial_lock = threading.Lock()

    def serial_read(self, port):
        with self._serial_lock:
            return bytes(self._tx[port])

    def serial_send(self, port, data):
        queue = self._rx[port]
        if not self.running or not self.serial_available or queue.qsize()+len(data)>queue.maxsize:
            return False
        for byte in data:
            queue.put_nowait(byte)
        return True

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start_firmware(self, image, *, stepped=False):
        if self.running:
            raise RuntimeError('AVR firmware is already running.')
        helper = find_helper()
        if not helper:
            raise RuntimeError('AVR simulator not installed: build the optional simavr helper.')
        chip = self.runtime.board_definition['mcu']
        if image.format != 'hex' or len(image.data) > FLASH_BOUNDS[chip]:
            raise ValueError('Firmware format or flash size does not match this AVR profile.')
        self.error = None
        self._steps = Queue(maxsize=1)
        self.stepped = stepped
        self.serial_available = False
        self._rx = {i: Queue(1024) for i in self.serial_ports}
        self._done.clear()
        self._thread = threading.Thread(target=self._run, args=(helper, chip, image.data),
                                        name='Nodalab AVR', daemon=True)
        self._thread.start()

    def _run(self, helper, chip, flash):
        try:
            with TemporaryDirectory(prefix='nodalab-avr-') as folder:
                firmware = Path(folder) / 'flash.bin'
                firmware.write_bytes(flash)
                hz = int(self.runtime.board_definition['clock_hz'])
                with subprocess.Popen(
                        [helper, chip, str(hz), str(firmware)],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                        encoding='ascii', errors='replace', bufsize=1) as process:
                    self._process = process
                    try:
                        self._exchange(process, hz)
                    finally:
                        if process.poll() is None:
                            try:
                                process.terminate()
                            except ProcessLookupError:
                                pass
                            try:
                                process.wait(timeout=.5)
                            except subprocess.TimeoutExpired:
                                process.kill()
                                process.wait()
        except Exception as error:
            if not self._done.is_set():
                self.error = error
        finally:
            self._process = None

    def _exchange(self, process, hz):
        if not process.stdin or not process.stdout:
            raise RuntimeError('Failed to open AVR simulator pipes.')
        greeting = process.stdout.readline(128).strip()
        self.serial_available = greeting == 'READY UART'
        paused = set(self.serial_ports)
        last_supply = None
        if greeting not in ('READY', 'READY UART'):
            raise RuntimeError('AVR simulator could not initialize this board.')
        last_inputs, last_adc = {}, {}
        # 5 ms emulated CPU slices, running in a worker. This is not a scope.
        cycles = hz // 200
        while not self._done.is_set():
            request = None
            if self.stepped:
                try:
                    request = self._steps.get(timeout=.05)
                except Empty:
                    continue
            started = time.monotonic()
            values, adc = self.runtime.snapshot_inputs()
            commands = []
            supply = getattr(self.runtime, 'supply_mv', 5000) if self.serial_available else 5000
            rails = supply, getattr(self.runtime, 'reference_mv', 5000)
            if self.serial_available:
                if rails != last_supply:
                    commands.append(f'V {supply} {rails[1]}\n')
                    last_adc = {}
                    last_supply = rails
                for channel, queue in self._rx.items():
                    if channel not in paused and not queue.empty():
                        commands.append(f'U {channel} {queue.get_nowait()}\n')
            for gpio, value in values.items():
                if last_inputs.get(gpio) != value:
                    pin = self.runtime.pins[gpio]
                    commands.append(f"I {pin['port']} {pin['bit']} {value}\n")
            for channel, value in adc.items():
                if last_adc.get(channel) != value:
                    commands.append(f'A {channel} {round(value * supply / 1023)}\n')
            last_inputs, last_adc = values, adc
            commands.append('T\n' if request is not None else f'S {cycles}\n')
            timestamp = None
            snapshots = []
            process.stdin.write(''.join(commands))
            process.stdin.flush()
            for _ in range(32):
                line = process.stdout.readline(8210).strip()
                if line == 'DONE':
                    break
                if line.startswith('P '):
                    _, port, mode, value = line.split()
                    snapshot = (port, int(mode), int(value))
                    if request is None:
                        self.runtime.port_snapshot(*snapshot)
                    else:
                        snapshots.append(snapshot)
                elif line.startswith('U '):
                    _, channel, blocked, *payload = line.split()
                    channel = int(channel)
                    (paused.add if int(blocked) else paused.discard)(channel)
                    if payload:
                        with self._serial_lock:
                            self._tx[channel].extend(bytes.fromhex(payload[0]))
                elif line.startswith('C ') and request is not None:
                    timestamp = int(line[2:])
                elif self._done.is_set():
                    return
                else:
                    raise RuntimeError('AVR simulator halted: ' + (line or 'no response'))
            else:
                raise RuntimeError('AVR simulator returned an invalid port snapshot.')
            if request is not None:
                if timestamp is None:
                    raise RuntimeError('The simavr helper does not support instruction timestamps.')
                request.put((timestamp, snapshots))
            else:
                self._done.wait(max(0, .005 - (time.monotonic() - started)))

    def step_instruction(self):
        if not self.running or not self.stepped:
            raise RuntimeError(str(self.error or 'AVR instruction mode is not active.'))
        reply = Queue(maxsize=1)
        self._steps.put_nowait(reply)
        deadline = time.monotonic() + 1.0
        while self.running and time.monotonic() < deadline:
            try:
                return reply.get(timeout=.02)
            except Empty:
                pass
        raise RuntimeError(str(self.error or 'No instruction reply from simavr.'))


    def stop(self, timeout=1.0):
        self._done.set()
        process = self._process
        if process is not None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
        thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(timeout)
        return not self.running
