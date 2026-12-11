/* ATmega328P: D2/PD2 input mirrored to D13/PB5. */
.global _start
.section .text
_start:
    cbi 0x0a, 2
    sbi 0x04, 5
scan:
    sbis 0x09, 2
    rjmp low
    sbi 0x05, 5
    rjmp scan
low:
    cbi 0x05, 5
    rjmp scan
