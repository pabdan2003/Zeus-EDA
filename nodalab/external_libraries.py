"""Instalación y descubrimiento de librerías opcionales de NODALAB.

Las librerías externas se instalan en ``~/.nodalab/libraries`` y no forman
parte de las dependencias obligatorias de la aplicación. Los backends pueden
publicar entry points en el grupo ``nodalab.backends`` para que NODALAB los
descubra cuando llegue la integración de simuladores de microcontroladores.
"""
from __future__ import annotations

import importlib.metadata
import os
from pathlib import Path
import subprocess
import sys
from typing import List

from nodalab.paths import user_directory


BACKEND_ENTRY_POINT_GROUP = "nodalab.backends"


class ExternalLibraryManager:
    """Gestiona paquetes opcionales en un directorio aislado por usuario."""

    def __init__(self, user_dir: str | os.PathLike[str] | None = None,
                 python_executable: str | None = None):
        self.user_dir = Path(user_dir or user_directory() / "libraries")
        self.python_executable = python_executable or sys.executable

    def ensure_user_dir(self) -> str:
        """Crea y devuelve la carpeta de librerías opcionales."""
        self.user_dir.mkdir(parents=True, exist_ok=True)
        return str(self.user_dir)

    def activate(self) -> str:
        """Hace importables las librerías instaladas, sin importarlas todavía."""
        path = str(self.user_dir)
        if path not in sys.path and self.user_dir.is_dir():
            sys.path.insert(0, path)
        return path

    def list_installed(self) -> List[dict]:
        """Lista los paquetes instalados en la carpeta externa del usuario."""
        packages = []
        for distribution in importlib.metadata.distributions(
                path=[str(self.user_dir)]):
            name = distribution.metadata.get("Name") or distribution.name
            packages.append({"name": name, "version": distribution.version})
        return sorted(packages, key=lambda package: package["name"].lower())

    def list_backends(self) -> List[dict]:
        """Descubre entry points de simuladores externos sin cargarlos."""
        backends = {}
        for distribution in importlib.metadata.distributions(
                path=[str(self.user_dir)]):
            package = distribution.metadata.get("Name") or distribution.name
            for entry_point in distribution.entry_points:
                if entry_point.group != BACKEND_ENTRY_POINT_GROUP:
                    continue
                backends.setdefault(entry_point.name, {
                    "name": entry_point.name,
                    "package": package,
                    "version": distribution.version,
                    "value": entry_point.value,
                })
        return sorted(backends.values(), key=lambda backend: backend["name"].lower())

    def list_schematic_components(self) -> List[dict]:
        """Devuelve símbolos publicados por backends externos instalados.

        Un backend puede exponer ``schematic_components()``. Los errores de un
        paquete opcional se aíslan para no impedir el arranque de NODALAB.
        """
        components = []
        for backend_meta in self.list_backends():
            try:
                backend = self.load_backend(backend_meta["name"])()
                provider = getattr(backend, "schematic_components", None)
                if not callable(provider):
                    continue
                for component in provider() or []:
                    if not isinstance(component, dict):
                        continue
                    component_type = str(component.get("type", "")).strip()
                    label = str(component.get("label", "")).strip()
                    if not component_type or not label:
                        continue
                    entry = dict(component)
                    entry["type"] = component_type
                    entry["label"] = label
                    entry.setdefault("backend", backend_meta["name"])
                    board_definition = getattr(backend, "board_definition", None)
                    if callable(board_definition):
                        entry.setdefault("board_definition", board_definition())
                    components.append(entry)
            except Exception:
                continue
        return sorted(components, key=lambda component: component["label"].lower())

    def load_backend(self, name: str):
        """Carga un backend descubierto por nombre cuando NODALAB lo necesite."""
        self.activate()
        for distribution in importlib.metadata.distributions(
                path=[str(self.user_dir)]):
            for entry_point in distribution.entry_points:
                if (entry_point.group == BACKEND_ENTRY_POINT_GROUP
                        and entry_point.name == name):
                    return entry_point.load()
        raise LookupError(f"External backend not found: {name}")

    def create_runtime(self, name: str):
        """Crea el runtime opcional de un backend, si lo publica."""
        try:
            backend = self.load_backend(name)()
            creator = getattr(backend, "create_runtime", None)
            return creator() if callable(creator) else None
        except Exception:
            return None

    def create_micropython_runner(self, name: str, runtime=None):
        """Crea el runner MicroPython opcional de un backend."""
        try:
            backend = self.load_backend(name)()
            creator = getattr(backend, "create_micropython_runner", None)
            return creator(runtime) if callable(creator) else None
        except Exception:
            return None

    def create_firmware_runner(self, name: str, runtime=None):
        """Generic optional runner, falling back to existing Pico plugins."""
        try:
            backend = self.load_backend(name)()
            creator = (getattr(backend, "create_firmware_runner", None)
                       or getattr(backend, "create_micropython_runner", None))
            return creator(runtime) if callable(creator) else None
        except Exception:
            return None

    def create_component_controller(self, component, context: dict):
        """Crea el panel/controlador publicado por el backend del componente."""
        backend_name = getattr(component, "external_backend", "")
        if not backend_name:
            return None
        try:
            backend = self.load_backend(backend_name)()
            factory = getattr(backend, "create_component_controller", None)
            return factory(component, context) if callable(factory) else None
        except Exception:
            return None

    def load_firmware(self, name: str, path):
        """Carga firmware mediante el backend opcional correspondiente."""
        try:
            backend = self.load_backend(name)()
            loader = getattr(backend, "load_firmware", None)
            return loader(path) if callable(loader) else None
        except Exception:
            return None

    def install(self, requirement: str) -> subprocess.CompletedProcess:
        """Instala un paquete, wheel, ruta o URL mediante pip sin usar shell."""
        requirement = requirement.strip()
        if not requirement or requirement.startswith("-") or "\x00" in requirement:
            raise ValueError("Invalid package specification")
        self.ensure_user_dir()
        return subprocess.run(
            [self.python_executable, "-m", "pip", "install", "--upgrade",
             "--target", str(self.user_dir), requirement],
            capture_output=True,
            text=True,
            check=False,
            shell=False,
        )
