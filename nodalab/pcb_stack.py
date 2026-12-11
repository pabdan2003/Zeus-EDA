"""Physical stack from front to back, separate from display layers."""
from dataclasses import dataclass
import json
from functools import lru_cache

from nodalab.engine.native_pcb import structured_pcb


@dataclass(frozen=True)
class StackLayer:
    name: str
    material: str
    thickness: float
    relative_permittivity: float | None = None


def default_stack(count=2):
    copper = ('F.Cu', *(f'In{i}.Cu' for i in range(1, count - 1)), 'B.Cu')
    result = []
    for index, name in enumerate(copper):
        if index:
            result.append(StackLayer(f'Dielectric{index}', 'FR-4', (1.6 - count * .035) / (count - 1)))
        result.append(StackLayer(name, 'Copper', .035))
    return tuple(result)


def validate_stack(stack):
    try:
        return json.loads(structured_pcb(
            'nodalab_pcb_stack_v1',
            json.dumps([vars(layer) for layer in stack], allow_nan=False).encode()))
    except ValueError as error:
        raise ValueError('Use 2–16 copper layers with finite positive thickness and a material on each layer.') from error

@lru_cache(maxsize=512)
def via_span(copper, first, last):
    try:
        request = (len(copper), copper.index(first), copper.index(last))
        start, end, kind = json.loads(structured_pcb(
            'nodalab_pcb_via_span_v1', json.dumps(request).encode()))
    except ValueError as error:
        raise ValueError('Choose two different copper layers in the board stackup.') from error
    return copper[start:end + 1], kind

@lru_cache(maxsize=512)
def microvia_error(layers, drill, pad, depth):
    request = json.dumps((layers, drill, pad, depth), allow_nan=False).encode()
    return json.loads(structured_pcb('nodalab_pcb_microvia_v1', request))


@lru_cache(maxsize=512)
def laser_stack(copper, start, destination):
    try:
        request = len(copper), copper.index(start), copper.index(destination)
        steps = json.loads(structured_pcb('nodalab_pcb_laser_stack_v1', json.dumps(request).encode()))
    except ValueError as error:
        raise ValueError('A laser stack must start at an outer layer and end at an inner layer.') from error
    return tuple((copper[a], copper[b]) for a, b in steps)


@lru_cache(maxsize=512)
def shared_laser_interface(copper, first, second):
    request = [[copper.index(layer) for layer in ends] for ends in (first, second)]
    return json.loads(structured_pcb('nodalab_pcb_stack_interface_v1', json.dumps(request).encode()))
