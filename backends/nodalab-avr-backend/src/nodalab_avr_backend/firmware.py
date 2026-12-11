"""Intel HEX validation for regular AVR flash images (not EEPROM/bootloader-only)."""
from dataclasses import dataclass
from pathlib import Path

MAX_FLASH = 256 * 1024
MAX_FILE = 3 * 1024 * 1024


@dataclass(frozen=True)
class FlashImage:
    path: str
    data: bytes
    format: str = 'hex'


def load_firmware(path):
    p = Path(path)
    if p.suffix.lower() not in ('.hex', '.ihex') or p.stat().st_size > MAX_FILE:
        raise ValueError('Select a valid Intel HEX file.')
    image = bytearray(b'\xff' * MAX_FLASH)
    base = 0
    end = 0
    seen = set()
    eof = False
    for raw in p.read_text(encoding='ascii').splitlines():
        raw = raw.strip()
        if not raw:
            continue
        if eof or not raw.startswith(':') or len(raw) > 521:
            raise ValueError('Invalid Intel HEX record.')
        record = bytes.fromhex(raw[1:])
        if len(record) < 5 or len(record) != record[0] + 5 or sum(record) & 255:
            raise ValueError('Invalid Intel HEX length or checksum.')
        addr = (record[1] << 8) | record[2]
        kind, data = record[3], record[4:-1]
        if kind == 0:
            start = base + addr
            stop = start + len(data)
            if stop > MAX_FLASH:
                raise ValueError('Intel HEX contains addresses outside AVR flash.')
            for target, byte in zip(range(start, stop), data):
                if target in seen and image[target] != byte:
                    raise ValueError('Conflicting Intel HEX records.')
                seen.add(target)
                image[target] = byte
            end = max(end, stop)
        elif kind == 1 and addr == 0 and not data:
            eof = True
        elif kind in (2, 4) and addr == 0 and len(data) == 2:
            base = int.from_bytes(data, 'big') << (4 if kind == 2 else 16)
        elif kind in (3, 5) and addr == 0 and len(data) == 4:
            # Execution starts at the MCU reset vector, not at a host-supplied address.
            continue
        else:
            raise ValueError('Unsupported Intel HEX record.')
    if not eof or not end or 0 not in seen or 1 not in seen:
        raise ValueError('Missing EOF or reset vector in Intel HEX.')
    return FlashImage(str(p.resolve()), bytes(image[:end]))
