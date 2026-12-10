"""Portable tessellated component models stored in PCB projects."""

from dataclasses import dataclass, asdict
import json
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import numpy as np

MAX_FACES = 60_000


@dataclass(frozen=True)
class PcbModel:
    name: str
    vertices: tuple
    faces: tuple
    colors: tuple
    offset: tuple = (0., 0., 0.)
    rotation: tuple = (0., 0., 0.)

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, raw):
        if raw is None:
            return None
        if (not isinstance(raw, dict) or not isinstance(raw.get('name'), str)
                or not all(isinstance(raw.get(key), (list, tuple))
                           for key in ('vertices', 'faces', 'colors'))
                or len(raw['vertices']) > MAX_FACES * 3 or len(raw['faces']) > MAX_FACES
                or len(raw['colors']) != len(raw['faces'])):
            raise ValueError('Invalid PCB component mesh')
        vertices = tuple(tuple(map(float, p)) for p in raw['vertices'])
        faces = tuple(tuple(p) for p in raw['faces'])
        colors = tuple(tuple(p) for p in raw['colors'])
        offset = tuple(map(float, raw.get('offset', (0., 0., 0.))))
        rotation = tuple(map(float, raw.get('rotation', (0., 0., 0.))))
        if (not 0 < len(vertices) <= MAX_FACES * 3 or not 0 < len(faces) <= MAX_FACES
                or len(colors) != len(faces)
                or any(len(p) != 3 or not all(math.isfinite(x) for x in p)
                       for p in (*vertices, offset, rotation))
                or any(len(f) != 3 or any(type(i) is not int or not 0 <= i < len(vertices)
                                          for i in f) for f in faces)
                or any(len(c) != 3 or any(type(i) is not int or not 0 <= i <= 255
                                          for i in c) for c in colors)):
            raise ValueError('Invalid PCB component mesh')
        return cls(str(raw['name']), vertices, faces, colors, offset, rotation)

    def positioned_vertices(self):
        xyz = np.array(self.vertices)
        for axis, angle in enumerate(self.rotation):
            if not angle:
                continue
            i, j = (axis + 1) % 3, (axis + 2) % 3
            radians = math.radians(angle)
            c, s = math.cos(radians), math.sin(radians)
            xyz[:, [i, j]] = xyz[:, [i, j]] @ np.array([[c, s], [-s, c]])
        return xyz + self.offset


def import_step(source, use_helper=True):
    source = Path(source)
    if source.suffix.lower() not in ('.step', '.stp') or source.stat().st_size > 50_000_000:
        raise ValueError('Use a STEP file smaller than 50 MB.')
    helper = Path(__file__).resolve().parent.parent / 'nodalab-step'
    if use_helper and helper.is_file():
        with TemporaryDirectory() as directory:
            output = Path(directory) / 'model.json'
            result = subprocess.run([str(helper), str(source), str(output)], capture_output=True,
                                    text=True, timeout=90)
            if result.returncode or not output.is_file():
                raise ValueError(result.stderr.strip() or 'Could not convert STEP model.')
            return PcbModel.from_dict(json.loads(output.read_text()))
    try:
        import cascadio
        import trimesh
    except ImportError as error:
        raise ValueError('Install NODALAB with the models3d extra to import STEP files.') from error

    with TemporaryDirectory() as directory:
        glb = Path(directory) / 'model.glb'
        status = cascadio.step_to_glb(str(source), str(glb), tol_linear=0.08,
                                      merge_primitives=False)
        if status or not glb.is_file():
            raise ValueError('Could not read this STEP model.')
        scene = trimesh.load_scene(glb)

    vertices, faces, colors = [], [], []
    for node in scene.graph.nodes_geometry:
        transform, name = scene.graph[node]
        mesh = scene.geometry[name].copy()
        mesh.apply_transform(transform)
        points = np.round(mesh.vertices * (1000., -1000., 1000.), 5)
        # Negating CAD Y changes handedness. Restore the outward face winding.
        triangles = mesh.faces[:, [0, 2, 1]]
        material = getattr(mesh.visual, 'material', None)
        color = getattr(material, 'main_color', (153, 157, 163, 255))
        if len(faces) + len(triangles) > MAX_FACES:
            raise ValueError('The STEP model is too detailed. Export a simplified model.')
        faces.extend((triangles + len(vertices)).tolist())
        vertices.extend(points.tolist())
        colors.extend([tuple(int(v) for v in color[:3])] * len(triangles))
    if not faces:
        raise ValueError('The STEP file contains no drawable geometry.')
    xyz = np.asarray(vertices)
    xyz[:, :2] -= (xyz[:, :2].max(axis=0) + xyz[:, :2].min(axis=0)) / 2
    return PcbModel.from_dict({'name': source.name, 'vertices': xyz.tolist(),
                               'faces': faces, 'colors': colors})
