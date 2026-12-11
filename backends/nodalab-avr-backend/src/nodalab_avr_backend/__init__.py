"""Neutral AVR board definitions and optional backend entry points."""
from __future__ import annotations

import json
from pathlib import Path


DATA = Path(__file__).parent / "data" / "boards.json"
VERSION = "0.1.0"


def load_board_definition(board_id: str) -> dict:
    """Read and validate the requested independent AVR board profile."""
    definition = json.loads(DATA.read_text(encoding="utf-8"))[board_id]
    pins = definition.get("pins")
    if (definition.get("id") != board_id or definition.get("schema_version") != 1
            or not isinstance(pins, list) or len(pins) != definition.get("pin_count")):
        raise ValueError("Invalid AVR board definition")
    if [pin.get("number") for pin in pins] != list(range(1, len(pins) + 1)):
        raise ValueError("AVR symbol pin numbers must be consecutive")
    gpio_routes = {}
    for pin in [*pins, *definition.get("internal_pins", [])]:
        gpio = pin.get("gpio")
        if not isinstance(gpio, int):
            continue
        port, bit = pin.get("port"), pin.get("bit")
        if pin.get("kind") == "analog_input":
            if port is not None or bit is not None or not isinstance(pin.get("adc_channel"), int):
                raise ValueError("Invalid AVR analog-only pin")
        elif port not in ("A", "B", "C", "D", "E", "F", "G", "H", "J", "K", "L") or bit not in range(8):
            raise ValueError("Invalid AVR GPIO mapping")
        route = (port, bit, pin.get("adc_channel"))
        if gpio_routes.setdefault(gpio, route) != route:
            raise ValueError("Physical connector aliases must match the same AVR pin")
    return definition


class AvrBackend:
    version = VERSION

    def __init__(self, board_id: str):
        self.backend_id = board_id
        self.display_name = self.board_definition()["name"]

    def board_definition(self) -> dict:
        return load_board_definition(self.backend_id)

    def metadata(self) -> dict:
        return {
            "id": self.backend_id,
            "name": self.display_name,
            "version": self.version,
            "status": "simulation",
            "board_id": self.backend_id,
        }

    def schematic_components(self) -> list[dict]:
        definition = self.board_definition()
        return [{
            "type": definition["component_type"],
            "label": definition["name"],
            "symbol": f"▣{definition['pin_count']}",
            "reference_prefix": "MCU",
            "board_id": definition["id"],
            "board_definition": definition,
        }]

    def create_runtime(self):
        from .runtime import AvrRuntime
        return AvrRuntime(self.board_definition())

    def create_firmware_runner(self, runtime):
        from .runner import AvrRunner
        return AvrRunner(runtime)

    def load_firmware(self, path):
        from .firmware import load_firmware
        return load_firmware(path)

    def create_component_controller(self, component, context):
        from .component_controller import AvrComponentController
        return AvrComponentController(component, context)


def create_standard() -> AvrBackend:
    return AvrBackend("avr-328p-standard")


def create_compact() -> AvrBackend:
    return AvrBackend("avr-328p-compact")


def create_extended() -> AvrBackend:
    return AvrBackend("avr-2560-extended")


def create_usb() -> AvrBackend:
    return AvrBackend("avr-32u4-usb")
