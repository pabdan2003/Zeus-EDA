"""ctypes bindings for the Rust PCB file writers and rule policy."""
import ctypes as c
from functools import lru_cache

from nodalab.engine.native_library import engine_symbol


class Point(c.Structure):
    _fields_ = [('x', c.c_double), ('y', c.c_double)]


class Shape(c.Structure):
    _fields_ = [('offset', c.c_size_t), ('count', c.c_size_t), ('width', c.c_double)]


class Drill(c.Structure):
    _fields_ = [('center', Point), ('diameter', c.c_double)]


class Rules(c.Structure):
    _fields_ = [('clearance_mm', c.c_double), ('min_track_width_mm', c.c_double),
                ('min_drill_mm', c.c_double)]


@lru_cache(maxsize=None)
def _writer(name, *signature):
    function = engine_symbol(name)
    function.argtypes = [*signature, c.c_void_p, c.c_size_t]
    function.restype = c.c_ssize_t
    return function


def _write(function, *args):
    size = function(*args, None, 0)
    if size <= 0:
        raise ValueError('Fabrication export contains unsupported geometry or dimensions.')
    buffer = c.create_string_buffer(size)
    if function(*args, buffer, size) != size:
        raise RuntimeError('Could not write the fabrication file.')
    return buffer.raw


def gerber(layer, graphics):
    points, shapes = [], []
    for width, vertices in graphics:
        shapes.append(Shape(len(points), len(vertices), width))
        points.extend(Point(x, y) for x, y in vertices)
    return _write(_writer('nodalab_pcb_gerber_v1', c.c_size_t,
                          c.POINTER(Shape), c.c_size_t, c.POINTER(Point), c.c_size_t),
                  layer, (Shape * len(shapes))(*shapes), len(shapes),
                  (Point * len(points))(*points), len(points))


def excellon(drills, plating=0):
    holes = (Drill * len(drills))(*(Drill(Point(x, y), size) for x, y, size in drills))
    return _write(_writer('nodalab_pcb_excellon_v1', c.POINTER(Drill), c.c_size_t, c.c_uint8),
                  holes, len(holes), plating)


@lru_cache(maxsize=512)
def effective_rules(base, net):
    function = engine_symbol('nodalab_pcb_net_rules_v1')
    function.argtypes = [Rules, Rules]
    function.restype = Rules
    result = function(Rules(*base), Rules(*net))
    return result.clearance_mm, result.min_track_width_mm, result.min_drill_mm


def structured_pcb(name, payload):
    """Exchange geometry and results as UTF-8 JSON over the existing ABI."""
    return _write(_writer(name, c.c_char_p, c.c_size_t), payload, len(payload))
