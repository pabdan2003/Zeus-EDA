"""Validation of the virtual AVR loader without requiring simavr."""
from pathlib import Path
import sys
import unittest
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backends/nodalab-avr-backend/src'))
from nodalab_avr_backend.firmware import load_firmware
from nodalab_avr_backend import create_standard


class AvrFirmwareTest(unittest.TestCase):
    def test_fixture_loads_at_reset_vector(self):
        example = ROOT / 'examples/mcu-simulation/avr_blink_328p.hex'
        image = load_firmware(example)
        self.assertEqual(image.format, 'hex')
        self.assertGreater(len(image.data), 20)

    def test_rejects_bad_checksum_and_images_missing_reset(self):
        with TemporaryDirectory() as d:
            p = Path(d) / 'bad.hex'
            for text in (':02000000000000\n:00000001FF\n',
                         ':020004000000FA\n:00000001FF\n'):
                p.write_text(text)
                with self.assertRaises(ValueError):
                    load_firmware(p)

    def test_two_runtimes_are_independent_and_direction_releases(self):
        a = create_standard().create_runtime()
        b = create_standard().create_runtime()
        seen = []
        a.add_listener(seen.append)
        a.port_snapshot('B', 0x20, 0x20)
        self.assertEqual(seen[-1]['gpio'], 13)
        self.assertEqual(seen[-1]['value'], 1)
        self.assertEqual(b.gpio_modes[13], 'INPUT')
        a.port_snapshot('B', 0, 0)
        self.assertEqual(seen[-1]['mode'], 'INPUT')

if __name__ == '__main__':
    unittest.main()
