# Nodalab RP2040 backend

Plugin separado para la Raspberry Pi Pico original (RP2040). Incluye el
símbolo de 40 pines en el esquemático, GPIO virtuales y un adaptador de un
subconjunto de MicroPython. No incluye huella PCB ni acceso por USB, ni emula
la CPU ARM. No es un producto oficial del fabricante de la placa.

## Instalar y probar

Desde el checkout de Nodalab, con el entorno Python de la aplicación:

```bash
./.venv/bin/python -m pip install --upgrade --target ~/.nodalab/libraries ./backends/nodalab-rp2040-backend
```

Reiniciá Nodalab. Insertá **RP2040 Dev Board** desde **External boards**.
En el panel de la placa, **Set HIGH** y **Set LOW** sirven para comprobar un
GPIO conectado a un nodo del esquema. Con **Load firmware…** podés
seleccionar un archivo local `.py` de confianza, por ejemplo:

```python
from machine import Pin
from time import sleep_ms

led = Pin(11, Pin.OUT, value=0)
while True:
    led.toggle()
    sleep_ms(100)
```

El botón global **SIMULATE** inicia o detiene el script. La selección explícita
del archivo habilita su ejecución en la sesión; al reabrir un esquema,
volvé a seleccionar el script antes de ejecutarlo. Los scripts se ejecutan
sobre CPython: **no están aislados por un sandbox de seguridad**. No cargues
archivos de origen desconocido. La frecuencia y los tiempos no reproducen
ciclos de reloj del RP2040.

La API virtual incluye `machine.Pin`, `PWM` (incluyendo los argumentos
`freq` y `duty_u16`) y `ADC`, además de `time.sleep_ms`. No todos los
periféricos o métodos de MicroPython están implementados. También se pueden
cargar y validar imágenes `.uf2` de la familia RP2040, pero no ejecutarlas.

## Runtime por eventos

El paquete publica `create_runtime()` y el comando
`nodalab-rp2040-runtime` (JSON Lines por stdin/stdout) con la definición de
la placa. Ejemplo:

```json
{"type":"ping"}
{"type":"configure","gpio_nets":{"11":"LED_NET"}}
{"type":"pin_mode","gpio":11,"mode":"OUTPUT"}
{"type":"set_gpio","gpio":11,"value":1,"time_us":1000}
{"type":"snapshot"}
{"type":"stop"}
```

Cada mensaje `configure` reemplaza el mapa anterior. Al entrar en modo
`OUTPUT`, el evento de modo incluye el nivel de salida guardado (0 tras
reset); el primer valor explícito se emite aunque sea 0. Al cambiar a
`INPUT`, la salida se libera. `LED` identifica el LED integrado de GP25;
una señal de ese pin no equivale a una salida del conector de 40 pines.
