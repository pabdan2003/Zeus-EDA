/* Dedicated demonstration firmware, assembled with GNU AVR binutils.
 * DDR_IO, PORT_IO and LED_BIT are board-specific constants.
 */
.global _start
.section .text
_start:
    sbi DDR_IO, LED_BIT
blink:
    sbi PORT_IO, LED_BIT
    rcall delay
    cbi PORT_IO, LED_BIT
    rcall delay
    rjmp blink
delay:
    ldi r18, 10
    ldi r19, 0
    ldi r20, 0
again:
    dec r20
    brne again
    dec r19
    brne again
    dec r18
    brne again
    ret
