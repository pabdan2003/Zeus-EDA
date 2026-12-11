"""Intercambio SPICE básico para los elementos analógicos de NODALAB."""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
from typing import Iterable

from nodalab.analog_parts import ANALOG_PARTS, CAPACITOR_TYPES, DIODE_MODELS, NTC_MODELS, ntc_resistance
from nodalab.engine.native_spice import SpiceParameters, import_deck


@dataclass(frozen=True)
class SpiceElement:
    name: str
    kind: str
    node1: str
    node2: str
    value: float = 0.0
    phase_deg: float = 0.0
    diode_model: dict | None = None
    node3: str = ''
    transistor_model: dict | None = None
    dc_bias: float = 0.0


@dataclass(frozen=True)
class SpiceParseResult:
    elements: list[SpiceElement]
    warnings: list[str]


_PARAMETER = re.compile(r"(?<!\S)([a-z_][a-z_0-9]*)\s*=\s*", re.I | re.ASCII)
_FIELDS = re.compile(r"\{[^{}]*\}|'[^']*'|[^\s]+")


def parse_value(token: str) -> float:
    """Lee valores numéricos SPICE, incluidas las expresiones constantes."""
    with SpiceParameters() as parameters:
        return parameters.evaluate(token)


def format_value(value: float) -> str:
    """Da formato compacto y compatible con SPICE, sin usar ``M`` ambiguo."""
    value = float(value)
    for threshold, suffix, divisor in (
        (1e12, "T", 1e12), (1e9, "G", 1e9), (1e6, "Meg", 1e6),
        (1e3, "k", 1e3), (1.0, "", 1.0), (1e-3, "m", 1e-3),
        (1e-6, "u", 1e-6), (1e-9, "n", 1e-9), (1e-12, "p", 1e-12),
    ):
        if abs(value) >= threshold:
            return f"{value / divisor:.9g}{suffix}"
    return f"{value:.9g}"


def parse_netlist(text: str, *, source: str | Path | None = None) -> SpiceParseResult:
    """Parse a SPICE deck, resolving relative libraries from its source file."""
    deck = import_deck(text, str(Path(source).absolute()) if source is not None else None)
    with SpiceParameters() as parameters:
        for name, expression in deck['parameters']:
            parameters.define(name, expression)
        return _parse_elements(deck['lines'], deck['warnings'], parameters)


def parse_netlist_file(source: str | Path) -> SpiceParseResult:
    limit = 32 * 1024 * 1024
    with Path(source).open('rb') as file:
        data = file.read(limit + 1)
    if len(data) > limit:
        raise ValueError('SPICE input exceeds 32 MiB.')
    return parse_netlist(data.decode('utf-8-sig', errors='replace'), source=source)


_DIODE_DECLARATION = re.compile(r'^\.model\s+(\S+)\s+D(?=\s|\(|$)\s*(.*)$', re.I)


def saved_diode_model(raw):
    if not isinstance(raw, dict) or not isinstance(raw.get('name'), str):
        return None
    n, rs = raw.get('n'), raw.get('rs')
    if (not isinstance(n, (int, float)) or not isinstance(rs, (int, float))
            or not math.isfinite(n) or not math.isfinite(rs) or n <= 0 or rs < 0):
        return None
    return {'name': raw['name'], 'n': n, 'rs': rs}


def _load_diode_models(lines, warnings, parameters):
    models = {}
    for location, line in lines:
        match = _DIODE_DECLARATION.fullmatch(line)
        if not match:
            continue
        name, body = match.groups()
        name = name.upper()
        if name.startswith('D_NODALAB_') and name.removeprefix('D_NODALAB_') in DIODE_MODELS:
            continue
        if body.startswith('('):
            if not body.endswith(')'):
                warnings.append(f'{location}: unclosed diode model {name}')
                continue
            body = body[1:-1].strip()
        body = body.replace(',', ' ')
        assignments = list(_PARAMETER.finditer(body))
        if body and (not assignments or body[:assignments[0].start()].strip()):
            warnings.append(f'{location}: invalid diode model {name}')
            continue
        fields = {}
        for index, match in enumerate(assignments):
            end = assignments[index + 1].start() if index + 1 < len(assignments) else len(body)
            fields[match[1].upper()] = body[match.end():end].strip()
        try:
            current, n, rs = parameters.diode_model(fields.get('IS', '1e-14'),
                                                     fields.get('N', '1'), fields.get('RS', '0'))
        except ValueError as error:
            warnings.append(f'{location}: {name}: {error}')
            continue
        unsupported = sorted(fields.keys() - {'IS', 'N', 'RS'})
        if unsupported:
            warnings.append(f'{location}: {name}: unsupported diode model fields: {", ".join(unsupported)}')
        models[name] = (current, {'name': name, 'n': n, 'rs': rs})
    return models


_TRANSISTOR_DECLARATION = re.compile(r'^\.model\s+(\S+)\s+(NPN|PNP|NMOS|PMOS)\((.*)\)$', re.I)
_TRANSISTOR_DEFAULTS = {
    'NPN': {'is': 1e-16, 'bf': 100., 'br': 1., 'nf': 1., 'nr': 1., 'vaf': 0., 'kf': 0., 'af': 1.,
            'cje': 0., 'cjc': 0., 'vje': .75, 'vjc': .75, 'mje': .33, 'mjc': .33, 'fc': .5, 'tf': 0.},
    'PNP': {'is': 1e-16, 'bf': 100., 'br': 1., 'nf': 1., 'nr': 1., 'vaf': 0., 'kf': 0., 'af': 1.,
            'cje': 0., 'cjc': 0., 'vje': .75, 'vjc': .75, 'mje': .33, 'mjc': .33, 'fc': .5, 'tf': 0.},
    'NMOS': {'vto': 0., 'kp': 2e-5, 'lambda': 0., 'kf': 0., 'af': 1., 'tox': 100e-9,
             'cgso': 0., 'cgdo': 0., 'cgbo': 0., 'cbd': 0., 'pb': .8, 'mj': .5, 'fc': .5,
             'level': 1, 'theta': 0., 'vmax': 0., 'u0': 600.},
    'PMOS': {'vto': 0., 'kp': 2e-5, 'lambda': 0., 'kf': 0., 'af': 1., 'tox': 100e-9,
             'cgso': 0., 'cgdo': 0., 'cgbo': 0., 'cbd': 0., 'pb': .8, 'mj': .5, 'fc': .5,
             'level': 1, 'theta': 0., 'vmax': 0., 'u0': 600.},
}


def saved_transistor_model(raw):
    if not isinstance(raw, dict) or not isinstance(raw.get('name'), str):
        return None
    kind = raw.get('kind')
    if not isinstance(kind, str) or kind not in _TRANSISTOR_DEFAULTS:
        return None
    values = {key: raw.get(key, default) for key, default in _TRANSISTOR_DEFAULTS[kind].items()}
    if kind in {'NMOS', 'PMOS'}:
        values.update({key: raw.get(key, 100e-6) for key in ('w', 'l')})
    for key, value in values.items():
        if not isinstance(value, (float, int)) or not math.isfinite(value):
            return None
        if key != 'vto' and (value < 0 or (value == 0 and key in {'is', 'bf', 'br', 'nf', 'nr', 'kp', 'tox', 'w', 'l', 'vje', 'vjc', 'pb', 'u0'})):
            return None
        if key == 'level' and value not in (1, 3):
            return None
        if key == 'fc' and value >= 1 or key in {'mje', 'mjc', 'mj'} and value > 1:
            return None
    return {'name': raw['name'], 'kind': kind, **values}


def _load_transistor_models(lines, warnings):
    models = {}
    for location, line in lines:
        match = _TRANSISTOR_DECLARATION.fullmatch(line)
        if match is None:
            continue
        name, kind, body = match.groups()
        name, kind = name.upper(), kind.upper()
        tokens = list(_PARAMETER.finditer(body))
        fields = {token[1].lower(): body[token.end():tokens[i + 1].start() if i + 1 < len(tokens) else len(body)].strip()
                  for i, token in enumerate(tokens)}
        supported = _TRANSISTOR_DEFAULTS[kind]
        unsupported = sorted(fields.keys() - supported.keys() - {'level'})
        if unsupported:
            warnings.append(f'{location}: {name}: unsupported {kind} model fields: {", ".join(unsupported)}')
        resolved = {**supported, **{key: float(fields[key]) for key in supported if key in fields}}
        if resolved.get('level') == 3 and resolved['lambda'] != 0:
            warnings.append(f'{location}: {name}: MOS3 channel ignores LAMBDA')
        if resolved.get('level') == 1 and (resolved['theta'] or resolved['vmax']):
            warnings.append(f'{location}: {name}: THETA and VMAX require MOS level 3')
        models[name] = {'name': name, 'kind': kind, **resolved}
    return models


def _transistor_element(fields, models, parameters):
    name = fields[0]
    is_mosfet = name[0].upper() == 'M'
    terminals = 4 if is_mosfet else 3
    if len(fields) < terminals + 2:
        raise ValueError(f'{name}: missing transistor terminals or model')
    drain, gate, source = fields[1:4]
    if is_mosfet and fields[4].lower() != source.lower():
        raise ValueError(f'{name}: the MOSFET bulk must connect to its source')
    model_name = fields[terminals + 1].upper()
    model = models.get(model_name)
    family = {'NMOS', 'PMOS'} if is_mosfet else {'NPN', 'PNP'}
    if model is None or model['kind'] not in family:
        raise ValueError(f'{name}: missing or incompatible transistor model {model_name}')
    model = model.copy()
    extra = ' '.join(fields[terminals + 2:])
    if extra and not is_mosfet:
        raise ValueError(f'{name}: BJT instance parameters are unsupported')
    assignments = list(_PARAMETER.finditer(extra))
    if extra and (not assignments or assignments[0].start() != 0):
        raise ValueError(f'{name}: invalid MOSFET instance parameters')
    for index, item in enumerate(assignments):
        key = item[1].lower()
        if key not in {'w', 'l'} or key in model:
            raise ValueError(f'{name}: unsupported or repeated MOSFET instance parameter {key}')
        end = assignments[index + 1].start() if index + 1 < len(assignments) else len(extra)
        model[key] = parameters.evaluate(extra[item.end():end])
    clean = saved_transistor_model(model)
    if clean is None:
        raise ValueError(f'{name}: invalid transistor parameters')
    value = clean['kp'] * clean['w'] / clean['l'] if is_mosfet else clean['bf']
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f'{name}: invalid effective transistor gain')
    kind = clean['kind'] if is_mosfet else 'BJT_' + clean['kind']
    return SpiceElement(name, kind, drain, source, value, node3=gate, transistor_model=clean)


def _parse_elements(lines, warnings, parameters):
    elements: list[SpiceElement] = []
    saw_title = False
    diode_models = _load_diode_models(lines, warnings, parameters)
    transistor_models = _load_transistor_models(lines, warnings)
    for location, line in lines:
        fields = _FIELDS.findall(line)
        head = fields[0].lower()
        if head.startswith("."):
            continue
        kind = head[0].upper()
        if kind in {'Q', 'M'} and len(fields) >= (5 if kind == 'Q' else 6):
            saw_title = True
            try:
                elements.append(_transistor_element(fields, transistor_models, parameters))
            except ValueError as error:
                warnings.append(f'{location}: {error}')
            continue
        if kind not in {"R", "C", "L", "V", "I", "D"} or len(fields) < 3:
            if not saw_title:
                saw_title = True
                continue
            warnings.append(f"{location}: unsupported statement ignored")
            continue
        saw_title = True
        if len(fields) < 4:
            warnings.append(f"{location}: missing value")
            continue
        try:
            value_index = 3
            phase = 0.0
            diode_model = None
            dc_bias = 0.0
            lower_fields = [field.lower() for field in fields]
            ac_index = next((index for index, field in enumerate(lower_fields[3:], 3)
                             if field == "ac"), None)
            if kind == "V" and ac_index is not None:
                value_index = ac_index + 1
                kind = "VAC"
                if ac_index == 5 and lower_fields[3] == 'dc':
                    dc_bias = parameters.evaluate(fields[4])
                elif ac_index == 4:
                    dc_bias = parameters.evaluate(fields[3])
                phase = parameters.evaluate(fields[value_index + 1]) if len(fields) > value_index + 1 else 0.0
            elif kind in {"V", "I"} and fields[3].lower() == "dc":
                value_index = 4
            if kind == "D":
                model_name = fields[3].upper()
                part = model_name.removeprefix("D_NODALAB_")
                if model_name in diode_models:
                    value, diode_model = diode_models[model_name]
                elif part in DIODE_MODELS:
                    kind, value = part, ANALOG_PARTS[part].value
                else:
                    value = 0.0
                    if model_name != "D_NODALAB":
                        warnings.append(f"{location}: unknown diode model {model_name}; using generic diode")
            else:
                value = parameters.evaluate(fields[value_index])
        except (IndexError, ValueError) as exc:
            warnings.append(f"{location}: {exc}")
            continue
        elements.append(SpiceElement(fields[0], kind, fields[1], fields[2], value, phase, diode_model, dc_bias=dc_bias))
    return SpiceParseResult(elements, warnings)


def export_netlist(components: Iterable, pin_node: dict[str, str], title: str) -> tuple[str, list[str]]:
    """Exporta los primitives compatibles usando nodos reales de la escena."""
    lines = [f"* {title}", "* Generated by NODALAB", ""]
    warnings: list[str] = []
    diode_models: dict[str, str] = {}
    transistor_models: list[str] = []
    type_map = {"R": "R", "C": "C", "L": "L", "V": "V", "VAC": "V", "I": "I"}
    type_map.update(dict.fromkeys(CAPACITOR_TYPES, 'C'))
    for item in components:
        kind = type_map.get(item.comp_type)
        diode = DIODE_MODELS.get(item.comp_type)
        if diode or item.comp_type in {"D", "LED"}:
            n1 = item.node1.strip() or pin_node.get(f"{item.name}__p1", "")
            n2 = item.node2.strip() or pin_node.get(f"{item.name}__p2", "")
            if not n1 or not n2:
                warnings.append(f"{item.name}: missing node")
                continue
            custom = saved_diode_model(getattr(item, 'spice_diode_model', None))
            if custom is not None:
                # Use a per-instance name because model-bearing diodes can be edited independently.
                model_name = f"DIMP{len(diode_models) + 1}"
                params = (f"IS={format_value(item.value)} N={custom['n']:.12g} "
                          f"RS={format_value(custom['rs'])}")
            elif diode:
                model_name = f"D_NODALAB_{item.comp_type}"
                params = (f"IS={format_value(diode.saturation_current)} "
                          f"N={diode.ideality:g} RS={diode.series_resistance:g}")
                if diode.breakdown:
                    voltage, current, _ = diode.breakdown
                    params += f" BV={voltage - current * diode.series_resistance:.9g} IBV={format_value(current)}"
                    warnings.append(f"{item.name}: SPICE Zener curve approximated at its test current")
            else:
                model_name, params = "D_NODALAB", "Is=1e-14 N=1"
            lines.append(f"D{item.name.lstrip('D')} {n1} {n2} {model_name}")
            diode_models[model_name] = f".model {model_name} D({params})"
            continue
        transistor = saved_transistor_model(getattr(item, 'spice_transistor_model', None))
        if transistor is not None:
            n1, n2, n3 = (getattr(item, f'node{i}', '').strip() or pin_node.get(f'{item.name}__p{i}', '')
                          for i in (1, 2, 3))
            if not all((n1, n2, n3)):
                warnings.append(f'{item.name}: missing transistor node')
                continue
            model_name = f'QMOD{len(transistor_models) + 1}'
            family = transistor.pop('kind')
            transistor.pop('name')
            if family in {'NMOS', 'PMOS'}:
                w, l = transistor.pop('w'), transistor.pop('l')
                transistor['kp'] = item.value * l / w
                lines.append(f'M{item.name.lstrip("M")} {n1} {n3} {n2} {n2} {model_name} W={w:.12g} L={l:.12g}')
            else:
                transistor['bf'] = item.value
                lines.append(f'Q{item.name.lstrip("Q")} {n1} {n3} {n2} {model_name}')
            fields = ' '.join(f'{key.upper()}={value:.12g}' for key, value in transistor.items())
            transistor_models.append(f'.model {model_name} {family}({fields})')
            continue
        if item.comp_type in NTC_MODELS:
            kind = "R"
        if kind is None:
            if item.comp_type not in {"GND", "NODE", "NET_LABEL_IN", "NET_LABEL_OUT"}:
                warnings.append(f"{item.name}: {item.comp_type} is not exportable to basic SPICE")
            continue
        n1 = item.node1.strip() or pin_node.get(f"{item.name}__p1", "")
        n2 = item.node2.strip() or pin_node.get(f"{item.name}__p2", "")
        if not n1 or not n2:
            warnings.append(f"{item.name}: missing node")
            continue
        if item.comp_type == "VAC":
            bias = format_value(getattr(item, 'spice_dc_bias', 0.0))
            lines.append(f"{item.name} {n2} {n1} DC {bias} AC {format_value(item.value)} {item.phase_deg:.9g}")
        elif item.comp_type == "V":
            lines.append(f"{item.name} {n2} {n1} {format_value(item.value)}")
        elif item.comp_type in NTC_MODELS:
            name = item.name if item.name.upper().startswith("R") else f"R{item.name}"
            resistance = ntc_resistance(item.comp_type, item.value)
            lines.append(f"* {item.comp_type}: equivalent resistance at the configured temperature")
            lines.append(f"{name} {n1} {n2} {format_value(resistance)}")
        else:
            lines.append(f"{item.name} {n1} {n2} {format_value(item.value)}")
    if diode_models or transistor_models:
        lines.extend(["", *diode_models.values(), *transistor_models])
    lines.extend(["", ".op", ".end", ""])
    return "\n".join(lines), warnings
