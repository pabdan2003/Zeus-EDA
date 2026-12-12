"""Runner cooperativo para firmware MicroPython sencillo."""
from __future__ import annotations

from collections import deque
from queue import Empty, Queue
import ast
import builtins
import sys
import threading

from .micropython_api import ExecutionStopped, MicroPythonApi


_ALLOWED_MODULES = frozenset({"machine", "time", "utime"})
_FORBIDDEN_NAMES = frozenset({
    "__import__", "compile", "eval", "exec", "open",
})
_BUILTIN_NAMES = (
    "__build_class__", "abs", "all", "any", "AssertionError", "bool",
    "bytes", "bytearray", "callable", "chr", "dict", "divmod",
    "enumerate", "Exception", "filter", "float", "format",
    "frozenset", "hasattr", "int", "isinstance", "iter", "len", "list",
    "map", "max", "memoryview", "min", "next", "NotImplementedError",
    "object", "ord", "pow", "print", "property", "range", "repr",
    "reversed", "round", "set", "slice", "sorted", "StopIteration",
    "str", "sum", "super", "tuple", "type", "TypeError",
    "ValueError", "RuntimeError", "zip",
)


class _FirmwareValidator(ast.NodeVisitor):
    def visit_Import(self, node):
        for alias in node.names:
            if alias.name not in _ALLOWED_MODULES:
                raise ValueError(f"import not available in NODALAB: {alias.name}")
        self.generic_visit(node)

    def visit_ImportFrom(self, node):
        if node.level or node.module not in _ALLOWED_MODULES:
            raise ValueError(f"import not available in NODALAB: {node.module}")
        self.generic_visit(node)

    def visit_Name(self, node):
        if node.id in _FORBIDDEN_NAMES:
            raise ValueError(f"name not available in NODALAB: {node.id}")
        self.generic_visit(node)


class MicroPythonRunner:
    """Ejecuta un subconjunto de MicroPython en un hilo detenible.

    Esto es compatibilidad de API sobre CPython, no un emulador ARM ni un
    sandbox de seguridad. El firmware debe tratarse como código confiable.
    """

    def __init__(self, runtime):
        self.runtime = runtime
        self.api = None
        self.error = None
        self._stop_event = threading.Event()
        self._thread = None
        self.serial_ports = (0,)
        self._console = deque(maxlen=8192)
        self._lock = threading.Lock()
        self._input = Queue(128)

    def serial_read(self, port):
        with self._lock:
            return bytes(self._console)

    def serial_send(self, port, data):
        if not self.running or self._input.full():
            return False
        self._input.put_nowait(data.decode('utf-8', errors='replace').rstrip('\r\n'))
        return True

    def _print(self, *args, sep=' ', end='\n', flush=False):
        with self._lock:
            self._console.extend((sep.join(map(str, args)) + end).encode('utf-8'))

    def _read_line(self, prompt=''):
        self._print(prompt, end='')
        while not self._stop_event.is_set():
            try:
                return self._input.get(timeout=.05)
            except Empty:
                pass
        raise ExecutionStopped('Console stopped')

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, source: str, filename: str = "<firmware>") -> None:
        if self.running:
            raise RuntimeError("MicroPython runner is already running")
        if not isinstance(source, str):
            raise TypeError("MicroPython source must be text")
        tree = ast.parse(source, filename=filename)
        _FirmwareValidator().visit(tree)
        self.stop()
        self.error = None
        self._input = Queue(128)
        self._stop_event.clear()
        self.api = MicroPythonApi(self.runtime, self._stop_event)
        self._thread = threading.Thread(
            target=self._execute, args=(source, filename),
            name="nodalab-rp2040-micropython", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 1.0) -> bool:
        if self._thread is None:
            return True
        self._stop_event.set()
        return self.wait(timeout)

    def wait(self, timeout: float | None = None) -> bool:
        """Espera y devuelve si el programa terminó dentro del límite."""
        thread = self._thread
        if thread is None:
            return True
        if thread is threading.current_thread():
            return False
        thread.join(timeout)
        return not thread.is_alive()

    def _execute(self, source: str, filename: str) -> None:
        try:
            sys.settrace(self._trace)
            namespace = self.api.globals()
            namespace["__builtins__"] = self._safe_builtins()
            code = compile(source, filename, "exec")
            exec(code, namespace, namespace)
        except ExecutionStopped:
            pass
        except BaseException as exc:  # firmware errors must reach the UI
            self.error = exc
        finally:
            sys.settrace(None)

    def _trace(self, frame, event, arg):
        if self._stop_event.is_set():
            raise ExecutionStopped("MicroPython runner stopped")
        return self._trace

    def _safe_builtins(self) -> dict:
        api = self.api

        def importer(name, globals=None, locals=None, fromlist=(), level=0):
            if level:
                raise ImportError("relative imports are not available in NODALAB")
            return api.import_module(name)

        safe = {name: getattr(builtins, name) for name in _BUILTIN_NAMES}
        safe.update(print=self._print, input=self._read_line)
        safe["__import__"] = importer
        return safe
