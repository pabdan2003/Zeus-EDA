# NODALAB AVR backend

Four optional, independently named board profiles. The schematic symbols use connector facts, not vendor graphics or names.

| Display name | MCU | Schematic contacts | Distinguishing capabilities |
|---|---|---:|---|
| Core 328P (pinout Uno R3) | ATmega328P | 38 | 32 main-header contacts including the duplicated I²C pair; 6 target ICSP contacts |
| Mini 328P (pinout Nano clásico) | ATmega328P | 36 | 30 edge pins plus 6 ICSP contacts; A6/A7 are analog-only |
| Max 2560 (pinout Mega 2560 R3) | ATmega2560 | 92 | 86 main-header contacts, including duplicated I²C, 70 numeric GPIO IDs and 16 ADC channels; 6 target ICSP contacts |
| USB 32U4 (pinout Leonardo) | ATmega32U4 | 38 | 32 main-header contacts plus 6 target ICSP contacts, including its SPI connections; A6–A11 alias pins on the digital header |

All four specify nominal 5 V GPIO logic and a 16 MHz device clock.
In the board data, `gpio` is a logical programming pin number, not the package or schematic contact number. `port` and `bit` locate the MCU GPIO register connection; `adc_channel` is the ADC input selector. The Compact profile routes A6/A7 by logical input IDs 20/21, without exposing them as digital I/O. The USB profile includes internal D17 only in MCU metadata.

Connector contacts sharing a logical GPIO are alternate access points to the same signal, not independent signals. Numeric schematic contact IDs are consecutive and used for serialization. For the Compact board they use the DIP-style header order; for the other boards they are NODALAB symbol IDs rather than manufacturer connector numbering. PCB footprints, regulator behavior, electrical current limits, and tooling/USB features do not follow from the pin definitions.

## Install into the optional-library directory

From a source checkout (using the same Python environment that launches NODALAB):

```sh
python -m pip install --upgrade --target ~/.nodalab/libraries ./backends/nodalab-avr-backend
```

The backend registers four separate entries under `External boards`. Existing RP2040 projects use a separate entry point and do not migrate.

## Pinout references

The following sources are cited for connector and device facts only; none of their figures, branding, or source code is bundled.

- [Standard 328P connector facts (A000066)](https://docs.arduino.cc/resources/pinouts/A000066-full-pinout.pdf)
- [Compact 328P connector facts (A000005)](https://docs.arduino.cc/resources/pinouts/A000005-full-pinout.pdf)
- [Extended 2560 connector facts (A000067)](https://docs.arduino.cc/resources/pinouts/A000067-full-pinout.pdf)
- [USB 32U4 connector facts (A000057)](https://docs.arduino.cc/resources/pinouts/A000057-full-pinout.pdf)
