# Simulación de microcontroladores

## Qué se incluyó

NODALAB sigue usando el solver eléctrico en Rust. Los backends Python conectan el esquema con **una instancia independiente por placa**. Para AVR, un proceso opcional basado en [simavr](https://github.com/buserror/simavr) ejecuta instrucciones del microcontrolador en C y devuelve el estado de sus puertos. No se agregan marcas ni dibujos de terceros al menú.

| Placa del menú External boards | CPU | Inicio de la simulación | HIGH nominal |
|---|---|---|---:|
| RP2040 Dev Board | RP2040 | Script local `.py` con un subconjunto de MicroPython ejecutado en CPython; **sin emulación ARM** | 3.3 V |
| Core 328P (pinout Uno R3) | ATmega328P | Intel HEX de aplicación desde dirección 0 | 5 V |
| Mini 328P (pinout Nano clásico) | ATmega328P | Intel HEX de aplicación desde dirección 0 | 5 V |
| Max 2560 (pinout Mega 2560 R3) | ATmega2560 | Intel HEX de aplicación desde dirección 0 | 5 V |
| USB 32U4 (pinout Leonardo) | ATmega32U4 | Intel HEX de aplicación desde dirección 0 | 5 V |

Un nombre de perfil describe el formato de la placa. USB, arranque desde bootloader, tiempos de PWM precisos y periféricos no verificados no se incluyen como prestaciones. Revisá [el pinout AVR](../backends/nodalab-avr-backend/README.md#pinout-references) antes de elegir una placa. No hay footprints PCB de las placas ni control de una placa física. El perfil RP2040 no agrega el RP2350 (Pico 2).

## Instalar desde la copia con el cambio

Desde la raíz, con el Python/venv que usás para NODALAB:

```bash
python -m pip install --upgrade --target "$HOME/.nodalab/libraries" \
  ./backends/nodalab-rp2040-backend ./backends/nodalab-avr-backend
python scripts/build_native.py
```

Si el motor Rust de esta copia ya está compilado, no repitas el segundo comando. Cerrá y abrí NODALAB para que vea las placas nuevas. Podés probar GPIO manual en las AVR sin instalar el emulador adicional.

Para ejecutar firmware AVR, instalá las cabeceras y la biblioteca de simavr, un compilador C y `pkg-config`. En Debian 13: `build-essential pkg-config libsimavr-dev libelf-dev`. En macOS, obtené simavr desde el [proyecto que lo mantiene](https://github.com/buserror/simavr#installation) y verificá que `pkg-config --modversion simavr` funcione en tu terminal. La integración pasó las pruebas en macOS Apple Silicon con simavr 1.8 y las cabeceras AVR de avr-libc 2.2.1. Luego ejecutá:

```bash
./scripts/avr-simavr/build.sh
```

Si ya compilaste simavr, ejecuta el mismo script con SIMAVR_INCLUDE apuntando a sus cabeceras y SIMAVR_LIBRARY a la biblioteca compilada. Por defecto instala el ejecutable local en `~/.nodalab/bin`. NODALAB lo detecta ahí o en PATH. Para una instalación aislada, `NODALAB_AVR_RUNNER` puede apuntar a un ejecutable local de confianza. El código del adaptador C y su licencia se incluyen por separado; no se distribuye simavr en este cambio.

## Probar

1. Colocá una placa del menú **External boards** en el esquema. Conectá **GP15** en RP2040 o **D13** en AVR a una resistencia de 10 kΩ a GND para observar el voltaje. Los GPIO de la placa se referencian a GND en esta simulación; los pines de alimentación no simulan un regulador ni habilitan/deshabilitan el CPU.
2. Seleccioná la placa, **Load firmware…**, y uno de los ejemplos de `examples/mcu-simulation/`: `pico_blink.py` o el `avr_blink_*.hex` del microcontrolador de la tabla. Para AVR podés usar un `.hex` compilado por tus herramientas habituales. Elegí la imagen de aplicación, sin bootloader, del MCU correcto; Intel HEX no identifica el modelo de chip.
3. Presioná **SIMULATE** para iniciar/detener. Los firmwares de ejemplo alternan entre LOW y HIGH. Los botones HIGH/LOW del panel permiten probar salidas manualmente. No cargues scripts Python que no sean de confianza: se ejecutan como código local, no en un sandbox. Un esquema reabierto recuerda la ruta, pero exige seleccionar de nuevo su `.py` para ejecutarlo.
4. Prueba completa con los paquetes ya instalados, desde esta raíz: `QT_QPA_PLATFORM=offscreen python scripts/verify_mcu_plugin.py`. Valida estados con el solver de la app, no con una captura estática. Los fixtures AVR se escribieron en ensamblador y las imágenes de parpadeo y eco acompañan sus fuentes.

### Límites de esta edición

- Modo de microcontroladores: estados de GPIO y entradas DC en un circuito con referencia común. El runtime de Pico permite ADC virtual y una aproximación DC de PWM (valor medio según el duty). No es una simulación temporal de las formas de onda a nivel de ciclo ni reproduce el lazo AC/mixed-signal del simulador.
- El proceso simavr ejecuta los `.hex`, pero el puente del esquema consulta puertos en pasos de 5 ms emulados y agrupa cambios para no saturar Qt. No usar este modo para medir pulsos rápidos, temporización de buses, USB, SPI/I²C o formas de onda PWM. El puente ofrece entrada ADC al backend AVR, pero esta entrega no valida precisión ADC en los cuatro perfiles.
- `.uf2` de RP2040 se valida pero no se ejecuta; no hay emulación de CPU/USB para Pico, simulación térmica ni conexión con la placa por USB.

### Avance por instrucciones en AVR

En el panel de una placa AVR, carga un Intel HEX y pulsa **Step instruction** con la simulación continua detenida. Cada avance muestra el contador del emulador y los voltajes del circuito DC. Los pines y el ADC se sincronizan en los límites de las instrucciones. **Stop stepping** cierra la sesión. Esta modalidad opera sobre una placa AVR a la vez.


### Lectura de las placas

El selector muestra el nombre de NODALAB y una referencia de pinout para identificar la placa. Son símbolos esquemáticos propios con USB arriba. Las cabeceras ICSP se despliegan en las últimas tres filas, con contactos impares a la izquierda. En Max 2560 el conector de expansión se despliega en pares D22/D23 a D52/D53 entre 5V y GND. El símbolo ~ identifica PWM. Los identificadores de archivo no indican la posición física. La placa RP2040 sigue el [mapa de 40 contactos](https://datasheets.raspberrypi.com/pico/Pico-R3-A4-Pinout.pdf).

Los esquemas que ya guardaron la definición anterior conservan su distribución y cables. Para usar el nuevo dibujo en ellos, coloca la placa nueva y traslada las conexiones por nombre de señal. Los contactos de alimentación compartidos y RESET unen redes sin modelar reguladores ni el reinicio del procesador.

### Alimentación DC y monitor serie

En Propiedades de la placa, Auto activa USB virtual cuando no hay alimentación externa conectada a VIN o VSYS/VBUS. External only permite probar una desconexión sin respaldo USB. USB 5 V fuerza la fuente virtual. La elección se guarda en el esquema. Con el firmware en simulación DC, RESET o RUN bajo detiene la ejecución y libera las salidas. Al recuperarse se reinicia el programa.

Los AVR usan un regulador funcional de 5 V con caída aproximada de 1,1 V y salida auxiliar de 3,3 V. El perfil RP2040 incluye VBUS, VSYS, habilitación del convertidor y RUN. Son equivalentes estáticos para comprobar lógica y niveles. No predicen consumo, transitorios de arranque, protecciones ni calentamiento.

Serial monitor intercambia bytes UTF-8 con el firmware en ejecución y conserva los últimos 8192 bytes por puerto. Core y Mini usan UART0. Max añade UART1–3. USB 32U4 expone Serial1, sin emular el CDC de Serial. En RP2040 el monitor conecta print e input de MicroPython. No se emulan paquetes USB, DTR ni una señal UART temporizada sobre los cables.
