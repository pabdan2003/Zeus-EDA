"""Immutable external-board profile contracts; no emulator needed."""
from pathlib import Path
import importlib.util
import unittest

from nodalab.external_libraries import ExternalLibraryManager


PACKAGE = Path(__file__).resolve().parents[1] / "backends" / "nodalab-avr-backend"
MODULE = PACKAGE / "src" / "nodalab_avr_backend" / "__init__.py"


def load_module():
    spec = importlib.util.spec_from_file_location("_avr_board_metadata_tests", MODULE)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class AvrBoardDefinitionsTest(unittest.TestCase):
    def setUp(self):
        m = load_module()
        self.standard, self.compact, self.mega, self.usb = (
            f().board_definition() for f in
            (m.create_standard, m.create_compact, m.create_extended, m.create_usb))

    def test_unique_board_ids_and_consecutive_pin_numbers(self):
        self.assertEqual(len({b["id"] for b in (self.standard, self.compact, self.mega, self.usb)}), 4)
        for data,count,mcu in (
            (self.standard,38,"atmega328p"), (self.compact,36,"atmega328p"),
            (self.mega,92,"atmega2560"), (self.usb,38,"atmega32u4"),
        ):
            self.assertEqual(data["pin_count"], count)
            self.assertEqual([p["number"] for p in data["pins"]], list(range(1, count+1)))
            self.assertEqual(data["mcu"], mcu)
            self.assertEqual(data["logic_voltage"], 5.0)
            self.assertEqual(data["clock_hz"], 16_000_000)
            self.assertNotIn("arduino", data["name"].lower())

    def _pin(self, board, name):
        return next(pin for pin in board["pins"] if pin["name"] == name)

    def test_328p_port_alias_and_nano_analog_only(self):
        for data in (self.standard,self.compact):
            pin = self._pin(data, "D13")
            self.assertEqual((pin["gpio"],pin["port"],pin["bit"]), (13,"B",5))
            self.assertIn("LED_BUILTIN", pin["aliases"])
            a4 = self._pin(data,"A4")
            self.assertEqual((a4["gpio"],a4["port"],a4["bit"],a4["adc_channel"]), (18,"C",4,4))
            self.assertIn("i2c.sda",a4["functions"])
        self.assertEqual(self._pin(self.compact,"D1")["number"],1)
        for n in (6,7):
            analog = self._pin(self.compact,f"A{n}")
            self.assertEqual(analog["kind"],"analog_input")
            self.assertEqual(analog["gpio"],14+n)
            self.assertEqual(analog["adc_channel"],n)
            self.assertNotIn("port",analog)

    def test_mega_layout_high_ports_and_pwm(self):
        for name,id_,port,bit in (("D22",22,"A",0),("D30",30,"C",7),
                                  ("D42",42,"L",7),("D53",53,"B",0),("A15",69,"K",7)):
            p = self._pin(self.mega,name)
            self.assertEqual((p["gpio"],p["port"],p["bit"]), (id_,port,bit))
        self.assertIn("pwm", self._pin(self.mega,"D44")["functions"])
        self.assertNotIn("pwm", self._pin(self.mega,"D42")["functions"])

    def test_32u4_real_adc_multiplexing_and_spi_pins(self):
        a0 = self._pin(self.usb, "A0")
        self.assertEqual((a0["gpio"], a0["port"], a0["bit"], a0["adc_channel"]), (18,"F",7,7))
        d12 = self._pin(self.usb, "D12")
        self.assertEqual((d12["adc_channel"], d12["aliases"]), (9,["A11"]))
        miso = self._pin(self.usb, "MISO")
        self.assertEqual((miso["gpio"],miso["port"],miso["bit"]), (14,"B",3))
        self.assertEqual(self._pin(self.usb, "SDA")["gpio"], self._pin(self.usb, "D2")["gpio"])

    def test_package_entry_points_discover_all_four_distinct_schematic_types(self):
        m = load_module()
        manager = ExternalLibraryManager()
        factories = {"avr-328p-standard": m.create_standard, "avr-328p-compact": m.create_compact,
                     "avr-2560-extended": m.create_extended, "avr-32u4-usb": m.create_usb}
        spec = (PACKAGE/"pyproject.toml").read_text(encoding="utf-8")
        for name, factory in factories.items():
            self.assertIn(f'{name} = "nodalab_avr_backend:{factory.__name__}"', spec)
        manager.list_backends = lambda: [{"name": name} for name in factories]
        manager.load_backend = factories.__getitem__
        parts = manager.list_schematic_components()
        self.assertEqual(len({entry["type"] for entry in parts}), 4)
        self.assertEqual({entry["backend"] for entry in parts}, set(factories))
        self.assertTrue(all("footprint" not in entry for entry in parts))
