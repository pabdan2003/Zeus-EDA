"""Regression checks for the installed RP2040 runtime and its script API."""

import json
import subprocess
import sys
from types import SimpleNamespace
import unittest

from nodalab_rp2040_backend import create_backend


class PicoSmokeTests(unittest.TestCase):
    def test_cli_loads_board_metadata_and_builtin_led(self):
        proc = subprocess.run(
            [sys.executable, "-m", "nodalab_rp2040_backend.runtime"],
            input='{"type":"set_gpio","gpio":"LED","value":1}\n'
                  '{"type":"set_gpio","gpio":30,"value":1}\n'
                  '{"type":"snapshot"}\n{"type":"stop"}\n',
            text=True, capture_output=True, check=True, timeout=5)
        led, unavailable, snapshot, stopped = map(json.loads, proc.stdout.splitlines())
        self.assertEqual((led["gpio"], led["value"]), (25, 1))
        self.assertEqual(unavailable["type"], "error")
        self.assertNotIn("30", snapshot["gpio"])
        self.assertEqual(stopped["type"], "stopped")

    def test_script_reads_adc_input_and_updates_gpio_pwm(self):
        backend = create_backend()
        runtime = backend.create_runtime()
        runtime.configure({11: "LED_NODE", 12: "PWM_NODE"})
        runtime.set_adc_input(26, 50000)
        events = []
        runtime.add_listener(events.append)
        runner = backend.create_micropython_runner(runtime)
        runner.start(
            "from machine import Pin, PWM, ADC\n"
            "from time import sleep_ms\n"
            "led = Pin(11, Pin.OUT, value=ADC(Pin(26)).read_u16() > 32000)\n"
            "pwm = PWM(Pin(12), freq=800, duty_u16=16384)\n"
            "sleep_ms(2)\n"
            "pwm.init(freq=2000, duty_u16=32768)\n"
            "led.off()\n")
        self.assertTrue(runner.wait(2))
        self.assertIsNone(runner.error)
        self.assertEqual([(e['net'], e['value'], e['time_us'])
                          for e in events if e['type'] == 'gpio'],
                         [("LED_NODE", 1, 0), ("LED_NODE", 0, 2000)])
        self.assertEqual([(e['net'], e['frequency_hz'], e['duty_u16'])
                          for e in events if e['type'] == 'pwm'],
                         [("PWM_NODE", 800, 16384), ("PWM_NODE", 2000, 32768)])

    def test_remap_and_release_gpio_without_latching_input_as_output(self):
        runtime = create_backend().create_runtime()
        runtime.configure({11: "OLD", 12: "KEEP"})
        runtime.configure({11: "NEW"})
        self.assertEqual(runtime.gpio_nets, {11: "NEW"})
        runtime.set_input(11, 1)
        mode = runtime.pin_mode(11, "OUTPUT")
        self.assertEqual((mode["net"], mode["value"]), ("NEW", 0))
        self.assertEqual(runtime.set_gpio(11, 0)["value"], 0)
        self.assertIsNone(runtime.set_gpio(11, 0))
        self.assertIsNone(runtime.set_input(11, 1))
        self.assertEqual(runtime.read_gpio(11), 0)
        mode = runtime.pin_mode(11, "INPUT")
        self.assertNotIn("value", mode)
        self.assertEqual(runtime.set_input(11, 1)["source"], "schematic")
        self.assertEqual(runtime.read_gpio(11), 1)

    def test_restored_script_stays_unapproved_until_explicit_selection(self):
        try:
            from PyQt6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PyQt6 unavailable")
        app = QApplication.instance() or QApplication([])
        backend = create_backend()
        component = SimpleNamespace(external_firmware_path="main.py")
        image = SimpleNamespace(path="main.py", format="py")
        controller = backend.create_component_controller(component, {
            "load_firmware": lambda path: image,
            "open_file": lambda *_: "main.py",
        })
        self.assertFalse(getattr(component, "external_firmware_approved", False))
        self.assertIn("reselect", controller.firmware_status.text())
        controller.load_firmware()
        self.assertTrue(component.external_firmware_approved)
        self.assertIn("SIMULATE", controller.firmware_status.text())
        app.processEvents()

    def test_wait_and_stop_can_be_reused(self):
        runner = create_backend().create_micropython_runner()
        self.assertTrue(runner.wait(0))
        for _ in range(10):
            runner.start("while True:\n    pass\n")
            self.assertTrue(runner.stop())
            self.assertFalse(runner.running)
            self.assertIsNone(runner.error)
            runner.start("x = 1\n")
            self.assertTrue(runner.wait(1))
            self.assertFalse(runner.running)


if __name__ == "__main__":
    unittest.main()
