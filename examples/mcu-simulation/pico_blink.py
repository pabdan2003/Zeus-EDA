# Trusted local example for the RP2040 compatibility runner.
from machine import Pin
from time import sleep_ms

output = Pin(15, Pin.OUT)
while True:
    output.on()
    sleep_ms(250)
    output.off()
    sleep_ms(250)
