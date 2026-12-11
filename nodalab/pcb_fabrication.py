"""Copper artwork in board coordinates for toner transfer and CNC CAM."""
from gzip import GzipFile
import csv
from io import BytesIO, StringIO
import json
import tarfile
import math
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QPainterPath, QPen, QTransform

from nodalab.engine.native_pcb import excellon, gerber, structured_pcb
from nodalab.pcb import PcbPad, PcbTrack, PcbVia, silk_text_path
from nodalab.pcb_zones import PcbZoneIsland, contours_of

COPPER_SIDES = ('F.Cu', 'B.Cu')
GERBER_LAYERS = ('F.Cu', 'B.Cu', 'Edge.Cuts', 'F.Mask', 'B.Mask', 'F.Paste',
                 'B.Paste', 'F.SilkS', 'B.SilkS')


def _board_bounds(board):
    bounds = QRectF(*board.outline) if board.outline is not None else None
    if bounds is None or not bounds.isValid() or not all(map(math.isfinite, bounds.getRect())):
        raise ValueError('Define the PCB area first.')
    return bounds


def fabrication_geometry(board, *, finished=False):
    bounds = _board_bounds(board)
    copper = board.copper_items(drilled=False)
    holes = [(x, y, diameter, board.drill_layers(obj))
             for obj, x, y, diameter in board.drill_holes()
             if diameter > 0 and not (finished and getattr(obj, 'copper_filled', False))]
    return bounds, copper, holes


def paint_transfer(painter, geometry, layer, mirror, outline):
    bounds, copper, drills = geometry
    if mirror:
        painter.translate(bounds.left() + bounds.right(), 0)
        painter.scale(-1, 1)
    painter.setClipRect(bounds)
    for _, path, layers in copper:
        if layer in layers:
            painter.fillPath(path, Qt.GlobalColor.black)
    if outline:
        edge = QPainterPath()
        edge.addRect(bounds.adjusted(.1, .1, -.1, -.1))
        painter.strokePath(edge, QPen(Qt.GlobalColor.black, .2))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(Qt.GlobalColor.white)
    for x, y, diameter, sides in drills:
        if layer not in sides:
            continue
        painter.drawEllipse(QRectF(x - diameter / 2, y - diameter / 2, diameter, diameter))


def _svg(bounds, content):
    width, height = bounds.width(), bounds.height()
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:g}mm" '
            f'height="{height:g}mm" viewBox="0 0 {width:g} {height:g}">'
            f'{content}</svg>\n')


def _copper_svg(bounds, paths):
    # Boolean operations are evaluated at micrometre scale to retain curved pads.
    scale = QTransform.fromScale(1000, 1000)
    paths = [scale.map(path) for path in paths if not path.isEmpty()]
    while len(paths) > 1:
        paths = [paths[i].united(paths[i + 1]) if i + 1 < len(paths) else paths[i]
                 for i in range(0, len(paths), 2)]
    if not paths:
        return _svg(bounds, '')
    path = QTransform.fromScale(.001, .001).map(paths[0])
    path.translate(-bounds.x(), -bounds.y())
    commands = []
    for index in range(path.elementCount()):
        point = path.elementAt(index)
        coords = f'{point.x:.5f} {point.y:.5f}'
        if point.isMoveTo():
            if commands:
                commands.append('Z')
            commands.append('M' + coords)
        elif point.isLineTo():
            commands.append('L' + coords)
        else:
            commands.append(('C' if point.isCurveTo() else '') + coords)
    commands.append('Z')
    fill = 'nonzero' if path.fillRule() == Qt.FillRule.WindingFill else 'evenodd'
    return _svg(bounds, f'<path fill-rule="{fill}" d="{" ".join(commands)}"/>')


def _relative_drills(bounds, drills):
    return [(x - bounds.left(), bounds.bottom() - y, diameter) for x, y, diameter in drills]


def _check_copper_bounds(bounds, copper):
    tolerance = bounds.adjusted(-1e-6, -1e-6, 1e-6, 1e-6)
    if any(not path.isEmpty() and not tolerance.contains(path.boundingRect())
           for _, path, _ in copper):
        raise ValueError('Move all pads, tracks and vias inside the PCB area before exporting.')


def _manufacturing_layers(board, bounds, copper):
    layers = {name: [] for name in (*GERBER_LAYERS, *board.copper_layers[1:-1])}
    curve_scale = QTransform.fromScale(100, 100)

    def position(x, y):
        return x - bounds.left(), bounds.bottom() - y

    def add_path(layer, path, width=0):
        polygons = (path.toSubpathPolygons(curve_scale) if width else
                    path.toFillPolygons(curve_scale))
        for polygon in polygons:
            if len(polygon) >= (2 if width else 3):
                layers[layer].append((width, [position(p.x() / 100, p.y() / 100)
                                              for p in polygon]))

    for obj, path, sides in copper:
        for side in sides:
            if side not in board.copper_layers:
                raise ValueError('Copper refers to a layer outside the stackup.')
            if isinstance(obj, PcbTrack):
                layers[side].append((obj.width_mm, [position(*point) for point in obj.points]))
                continue
            add_path(side, path)
            if isinstance(obj, PcbZoneIsland) or side not in COPPER_SIDES:
                continue
            if not getattr(obj, 'in_pad', False):
                add_path(side[0] + '.Mask', path)
            if not isinstance(obj, PcbVia) and obj.pad_type == 'smd':
                add_path(side[0] + '.Paste', path)

    for footprint in board.footprints:
        transform = footprint.transform()
        layer = footprint.side[0] + '.SilkS'
        for graphic in footprint.silkscreen:
            add_path(layer, transform.map(graphic.centerline()), graphic.width_mm)
    for text in board.texts:
        if text.layer in ('F.SilkS', 'B.SilkS') and text.text.strip():
            transform = QTransform().translate(text.x_mm, text.y_mm).rotate(text.angle)
            if text.layer.startswith('B.'):
                transform.scale(-1, 1)
            add_path(text.layer, transform.map(silk_text_path(text.text, text.size_mm)))

    left, top, width, height = bounds.getRect()
    layers['Edge.Cuts'].append((0.05, [position(x, y) for x, y in (
        (left, top), (left + width, top), (left + width, top + height),
        (left, top + height), (left, top))]))
    return layers


def _drill_span(board, obj):
    layers = board.drill_layers(obj)
    copper = board.copper_layers
    return copper.index(layers[0]) + 1, copper.index(layers[-1]) + 1


def _laser_treatment(board, bounds):
    filled = [via for via in board.vias if via.copper_filled]
    if not filled:
        return ''
    output = StringIO(newline='')
    writer = csv.writer(output, lineterminator='\n')
    writer.writerow(('x_mm', 'y_mm', 'drill_mm', 'entry_layer', 'target_layer',
                     'fill', 'cap', 'ipc_4761_type', 'solderable_pad'))
    for via in filled:
        if error := board.via_size_error(via) or board.via_pad_error(via):
            raise ValueError(error)
        target = next(layer for layer in via.layers if layer != via.laser_entry)
        writer.writerow((f'{via.x_mm - bounds.left():.6f}', f'{bounds.bottom() - via.y_mm:.6f}',
                         f'{via.drill_mm:.6f}', via.laser_entry, target,
                         'copper', 'planarized copper', 'VII', 'yes' if via.in_pad else 'no'))
    return output.getvalue()


def manufacturing_archive(board):
    """Write PCB fabrication files using a common lower-left origin."""
    bounds, copper, _ = fabrication_geometry(board)
    _check_copper_bounds(bounds, copper)
    layers = _manufacturing_layers(board, bounds, copper)
    drills = {}
    last = len(board.copper_layers)
    for obj, x, y, diameter in board.drill_holes():
        hole = QRectF(x - diameter / 2, y - diameter / 2, diameter, diameter)
        if not bounds.contains(hole):
            raise ValueError('Move all drill holes inside the PCB area before exporting.')
        first, end = _drill_span(board, obj)
        plating = 2 if getattr(obj, 'pad_type', None) == 'npth' else 1
        technology = getattr(obj, 'technology', 'mechanical')
        if isinstance(obj, PcbVia) and (error := board.via_size_error(obj)):
            raise ValueError(error)
        entry = board.copper_layers.index(obj.laser_entry) + 1 if getattr(obj, 'copper_filled', False) else 0
        drills.setdefault((plating, first, end, technology, entry), []).append(
            (x - bounds.left(), bounds.bottom() - y, diameter))
    output = BytesIO()
    with ZipFile(output, 'w') as archive:
        for index, (layer, graphics) in enumerate(layers.items()):
            if layer == 'B.Cu' and len(board.copper_layers) > 2:
                index = 32 + len(board.copper_layers)
            archive.writestr(ZipInfo(layer + '.gbr'), gerber(index, graphics), ZIP_DEFLATED)
        for (plating, first, end, technology, entry), holes in sorted(drills.items()):
            data = excellon(holes, plating)
            if (first, end) == (1, last):
                name = 'PTH.drl' if plating == 1 else 'NPTH.drl'
            else:
                kind = 'Blind' if first == 1 or end == last else 'Buried'
                name = f'{kind}-L{first}-L{end}.drl'
                attribute = f'; #@! TF.FileFunction,Plated,{first},{end},{kind},Drill\n'.encode()
                if technology == 'laser':
                    name = f'Laser-L{first}-L{end}.drl'
                    attribute += b';PROCESS=LASER\n'
                    if entry:
                        name = f'Laser-L{first}-L{end}-entry-L{entry}.drl'
                        attribute += f';ENTRY_LAYER=L{entry}\n;FILL=COPPER;CAP=COPPER;IPC4761=VII\n'.encode()
                data = data.replace(b'M48\n', b'M48\n' + attribute, 1)
            archive.writestr(ZipInfo(name), data, ZIP_DEFLATED)
        if instructions := _laser_treatment(board, bounds):
            archive.writestr(ZipInfo('Laser-treatment.csv'), instructions, ZIP_DEFLATED)
    return output.getvalue()


def electrical_test_netlist(board):
    bounds = _board_bounds(board)
    points = []
    for fp in board.footprints:
        for pad in fp.pads:
            x, y = fp.pad_position(pad)
            npth = pad.pad_type == 'npth'
            layers = board.pad_layers(fp, pad)
            access = 0 if pad.drill_mm > 0 else 1 if 'F.Cu' in layers else len(board.copper_layers)
            mask = 0 if pad.drill_mm > 0 else 2 if access == 1 else 1
            width = pad.drill_mm if npth else pad.width_mm
            round_pad = npth or (pad.shape == 'circle' and pad.width_mm == pad.height_mm)
            points.append(dict(
                net='N/C' if npth or pad.net in ('?', '') else pad.net,
                reference=fp.reference, pin=pad.label or str(pad.number),
                position=[x - bounds.left(), bounds.bottom() - y],
                size=[width, 0 if round_pad else pad.height_mm], drill=pad.drill_mm,
                angle=-fp.angle, access=access, mask=mask, npth=npth, via=False))
    for via in board.vias:
        first, last = _drill_span(board, via)
        through = (first, last) == (1, len(board.copper_layers))
        access = 0 if through else 1 if first == 1 else last if last == len(board.copper_layers) else 0
        mask = 0 if through else 2 if first == 1 else 1 if access else 3
        points.append(dict(
            net='N/C' if via.net in ('?', '') else via.net, reference='VIA', pin='',
            position=[via.x_mm - bounds.left(), bounds.bottom() - via.y_mm],
            size=[via.diameter_mm, 0], drill=via.drill_mm, angle=0,
            access=access, mask=mask, npth=False, via=True,
            span=None if through else [first, last]))
    try:
        return structured_pcb('nodalab_pcb_ipc356_v1', json.dumps(points, allow_nan=False).encode())
    except ValueError as error:
        raise ValueError('IPC-D-356A cannot represent one or more identifiers or dimensions.') from error


def step_assembly(board):
    bounds = _board_bounds(board)
    holes = sorted({(x - bounds.left(), bounds.bottom() - y, diameter, *board.drill_depth(obj))
                    for obj, x, y, diameter in board.drill_holes() if not getattr(obj, 'copper_filled', False)})
    parts = []
    for fp in board.footprints:
        model = fp.model_3d
        if model is None:
            continue
        parts.append(dict(name=fp.reference, vertices=model.vertices, faces=model.faces,
                          rotation=model.rotation, offset=model.offset,
                          position=[fp.x_mm - bounds.left(), bounds.bottom() - fp.y_mm],
                          angle=fp.angle, back=fp.side == 'B.Cu'))
    payload = {'size': [bounds.width(), bounds.height()], 'thickness': board.thickness_mm,
               'holes': holes, 'parts': parts}
    return structured_pcb('nodalab_pcb_step_v1', json.dumps(payload, allow_nan=False).encode())


def mechanical_dxf(board):
    bounds = _board_bounds(board)
    holes = {'PTH': set(), 'NPTH': set()}
    for obj, x, y, diameter in board.drill_holes():
        hole = QRectF(x - diameter / 2, y - diameter / 2, diameter, diameter)
        if not bounds.contains(hole):
            raise ValueError('Move all drill holes inside the PCB area before exporting.')
        category = 'NPTH' if getattr(obj, 'pad_type', None) == 'npth' else 'PTH'
        first, last = _drill_span(board, obj)
        if (first, last) != (1, len(board.copper_layers)):
            category = f'LASER_L{first}_L{last}' if obj.technology == 'laser' else f'PTH_L{first}_L{last}'
        holes.setdefault(category, set()).add((x, y, diameter))
    payload = {
        'size': [bounds.width(), bounds.height()],
        'drills': {name: _relative_drills(bounds, sorted(drills)) for name, drills in holes.items()},
    }
    return structured_pcb('nodalab_pcb_dxf_v1', json.dumps(payload, allow_nan=False).encode())


def odb_archive(board):
    """Export the board geometry and electrical data as an ODB++Design 8.1 job."""
    bounds, copper, _ = fabrication_geometry(board)
    _check_copper_bounds(bounds, copper)
    gerber_layers = _manufacturing_layers(board, bounds, copper)
    copper_names = {name: 'top' if i == 0 else 'bottom' if name == 'B.Cu' else f'inner{i}'
                    for i, name in enumerate(board.copper_layers)}
    layers = {name: [] for name in (*copper_names.values(), 'plated', 'non_plated')}
    for source, target in (('F.Mask', 'f.mask'), ('B.Mask', 'b.mask'),
                           ('F.Paste', 'f.paste'), ('B.Paste', 'b.paste'),
                           ('F.SilkS', 'f.silk'), ('B.SilkS', 'b.silk')):
        layers[target] = [{'contours': [points], 'width': width, 'tag': None}
                          for width, points in gerber_layers[source]]
    nets = ['', *sorted({obj.net for obj, _, _ in copper if obj.net not in ('', '?')})]
    index_by_net = {net: index for index, net in enumerate(nets)}
    owner = {}
    pad_footprints = {}
    components = []
    subnets = {}

    def position(x, y):
        return x - bounds.left(), bounds.bottom() - y

    for footprint_index, footprint in enumerate(board.footprints):
        pins = []
        for pad_index, pad in enumerate(footprint.pads):
            owner[id(pad)] = f'p:{footprint_index}:{pad_index}'
            pad_footprints[id(pad)] = footprint
            plated = pad.pad_type != 'npth'
            sides = board.pad_layers(footprint, pad)
            pins.append({
                'number': pad.label or str(pad.number), 'absolute': position(*footprint.pad_position(pad)),
                'local': [pad.x_mm, -pad.y_mm], 'width': pad.width_mm, 'height': pad.height_mm,
                'drill': pad.drill_mm, 'net': index_by_net.get(pad.net, 0), 'shape': pad.shape,
                'plated': plated, 'side': 'B' if len(sides) > 1 else 'D' if 'B.Cu' in sides else 'T',
            })
        components.append({
            'reference': footprint.reference, 'package': footprint.footprint_name or footprint.component_type,
            'value': footprint.value, 'position': position(footprint.x_mm, footprint.y_mm),
            'angle': footprint.angle, 'back': footprint.side == 'B.Cu',
            'width': footprint.width_mm, 'height': footprint.height_mm, 'pins': pins,
        })

    for sequence, (obj, path, sides) in enumerate(copper):
        tag = owner.get(id(obj))
        if tag is None:
            kind = 'v' if isinstance(obj, PcbVia) else 'z' if isinstance(obj, PcbZoneIsland) else 't'
            tag = f'{kind}:{sequence}'
            owner[id(obj)] = tag
            subnets[tag] = index_by_net.get(obj.net, 0)
        flash = None
        if isinstance(obj, PcbVia):
            polygons = [[(obj.x_mm, obj.y_mm)]]
            flash = dict(shape='circle', width=obj.diameter_mm, height=obj.diameter_mm, angle=0)
            width = 0
        elif isinstance(obj, PcbPad) and (obj.shape in ('rect', 'oval') or
                                         (obj.shape == 'circle' and obj.width_mm == obj.height_mm)):
            footprint = pad_footprints[id(obj)]
            polygons = [[footprint.pad_position(obj)]]
            flash = dict(shape=obj.shape, width=obj.width_mm, height=obj.height_mm, angle=footprint.angle)
            width = 0
        elif isinstance(obj, PcbTrack):
            polygons = [obj.points]
            width = obj.width_mm
        else:
            polygons = obj.contours if isinstance(obj, PcbZoneIsland) else contours_of(path)
            width = 0
        if not polygons:
            continue
        feature = {'contours': [[position(*point) for point in polygon] for polygon in polygons],
                   'width': width, 'tag': tag, 'flash': flash}
        for side in sides:
            layers[copper_names[side]].append(feature)

    drill_spans = {}
    laser_drill_layers = []
    laser_entries = {}
    for obj, x, y, diameter in board.drill_holes():
        hole = QRectF(x - diameter / 2, y - diameter / 2, diameter, diameter)
        if not bounds.contains(hole):
            raise ValueError('Move all drill holes inside the PCB area before exporting.')
        layer = 'non_plated' if getattr(obj, 'pad_type', None) == 'npth' else 'plated'
        first, last = _drill_span(board, obj)
        if (first, last) != (1, len(board.copper_layers)):
            layer = f'drill_l{first}_l{last}'
            if isinstance(obj, PcbVia) and obj.technology == 'laser':
                if error := board.via_size_error(obj):
                    raise ValueError(error)
                layer = f'laser_l{first}_l{last}'
                if obj.copper_filled:
                    entry = board.copper_layers.index(obj.laser_entry) + 1
                    layer += f'_e{entry}'
                    laser_entries[layer] = entry
                if layer not in laser_drill_layers:
                    laser_drill_layers.append(layer)
            drill_spans[layer] = [first, last]
        layers.setdefault(layer, []).append({'contours': [[position(x, y)]], 'width': diameter,
                              'drill': True, 'tag': owner.get(id(obj)),
                              'filled_capped': getattr(obj, 'copper_filled', False),
                              'in_pad': getattr(obj, 'in_pad', False)})

    payload = json.dumps({'size': [bounds.width(), bounds.height()], 'nets': nets,
                          'stack': [vars(layer) for layer in board.stackup], 'drill_spans': drill_spans, 'laser_drill_layers': laser_drill_layers,
                          'laser_entries': laser_entries, 'layers': layers, 'components': components,
                          'subnets': subnets}, allow_nan=False).encode()
    files = json.loads(structured_pcb('nodalab_pcb_odb_v1', payload))
    if instructions := _laser_treatment(board, bounds):
        files['nodalab/misc/laser-treatment.csv'] = instructions
    output = BytesIO()
    with GzipFile(fileobj=output, mode='wb', mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode='w') as archive:
            directories = {parent for name in files for parent in _parents(name)}
            for name in sorted(directories):
                info = tarfile.TarInfo(name)
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                archive.addfile(info)
            for name, value in files.items():
                if name.endswith('/'):
                    continue
                data = value.encode('utf-8')
                info = tarfile.TarInfo(name)
                info.size = len(data)
                archive.addfile(info, BytesIO(data))
    return output.getvalue()


def _parents(name):
    while '/' in name:
        name = name.rsplit('/', 1)[0]
        yield name


def cnc_archive(geometry):
    bounds, copper, drills = geometry
    if any('F.Cu' not in sides or 'B.Cu' not in sides for _, _, _, sides in drills):
        raise ValueError('CNC export requires through holes. Use Gerber and Excellon for partial-depth vias.')
    _check_copper_bounds(bounds, copper)
    output = BytesIO()
    with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
        for layer, name in zip(COPPER_SIDES, ('front-copper.svg', 'back-copper.svg')):
            archive.writestr(name, _copper_svg(bounds, [path for _, path, layers in copper
                                                      if layer in layers]))
        archive.writestr('outline.svg', _svg(
            bounds, f'<rect x="0" y="0" width="{bounds.width():g}" height="{bounds.height():g}" '
                    'fill="none" stroke="black" stroke-width="0.01"/>'))
        archive.writestr('drills.drl', excellon(_relative_drills(bounds, [hole[:3] for hole in drills])))
    return output.getvalue()
