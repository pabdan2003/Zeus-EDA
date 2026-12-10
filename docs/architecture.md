# NODALAB architecture

This document explains how the project pieces fit together. It is intended for
someone cloning the repository for the first time who wants to know which
module does what, which conventions it assumes, and where extension points are.

For details about each class or method, go straight to the code docstrings.

---

## 1. Analog, digital and mixed-signal simulation

NODALAB tiene tres subsistemas de simulación separados: MNA analógico,
eventos digitales y coordinación mixta. No comparten matrices; el
coordinador intercambia voltajes y niveles lógicos entre ambos dominios.

```
       ┌────────────────────────────────────────────────────────────┐
       │                        UI (PyQt6)                          │
       │   main.py + nodalab/ui/                                     │
       │   - Canvas, paleta, instrumentos, diálogos                 │
       └─────────┬─────────────────────────┬────────────────────────┘
                 │ build_engine_components │
                 ▼                         ▼
       ┌──────────────────┐      ┌──────────────────┐
       │  MNA Solver      │      │ DigitalSimulator │
       │  (analógico)     │      │  (digital)       │
       │  nodalab/engine/  │      │  nodalab/engine/  │
       │    mna.py        │      │  digital_engine  │
       │    components.py │      │      .py         │
       └────────┬─────────┘      └──────────┬───────┘
                │                           │
                └────────┐         ┌────────┘
                         ▼         ▼
                ┌────────────────────────┐
                │ MixedSignalInterface   │
                │ + bridges (ADC/DAC/…)  │
                │ nodalab/engine/         │
                │   mixed_signal.py      │
                │   bridges.py           │
                └────────────────────────┘
```

- **El motor analógico (MNA)** resuelve ecuaciones algebraicas en
  variables continuas (voltajes nodales y corrientes de rama).
- **El motor digital** procesa eventos discretos en Rust con la semántica binaria de NODALAB.
- **El coordinador mixto** avanza ambos dominios por ventanas de tiempo y
  traduce voltajes ↔ niveles lógicos en los puntos de cruce.

---

## 2. Motor MNA (`native/`)

### Idea

Modified Nodal Analysis arma un sistema lineal

```
G · x = I
```

donde `x = [V_nodos | I_ramas]`. Las incógnitas son los voltajes en cada
nodo (excepto GND, que es referencia) y la corriente en cada componente
que requiere variable de rama (fuentes de voltaje, inductores en DC,
op-amps, transformadores).

La clase de cada componente describe sus terminales y parámetros.
`nodalab/engine/native_netlist.py` los convierte a índices del circuito.
Rust ensambla las contribuciones a `G` e `I` y resuelve los sistemas.
`nodalab/engine/mna.py` presenta los resultados a la interfaz y al simulador mixto.

### Modos de análisis

| Modo | Método | Qué resuelve |
|---|---|---|
| DC lineal | `solve_dc` | Punto de operación con sólo R, V, I, L (corto), C (abierto) |
| DC no-lineal | `solve_dc_nonlinear` | Igual + diodos, BJT, MOSFET (Newton-Raphson con damping y continuación de fuente) |
| AC | `solve_ac`, `solve_ac_single` | Barrido en frecuencia. Matrices complejas. LU cacheada por frecuencia |
| Transitorio | `solve_transient` | Integración temporal con paso adaptativo y control de error LTE |

### Trucos numéricos

- **`gmin`** (1 nS por defecto): conductancia mínima añadida en cada
  nodo a tierra para que la matriz nunca sea singular. Truco clásico
  de SPICE. Eléctricamente invisible (12 V / 1 GΩ = 12 nA), pero
  evita NaN cuando el circuito tiene nodos flotantes momentáneamente
  (LEDs apagados, diodos en corte, etc.).
- **Diode limiting**: dentro de NR, el cambio de `Vd` entre iteraciones
  se acota con la fórmula de Vlach/SPICE para evitar saltos a la zona
  saturada de la exponencial. Ver `limit` en `native/bjt.rs`.
- **Fingerprint del circuito**: la caché de LU se indexa por
  `(_circuit_fingerprint, omega)`. Cambiar el wiper de un potenciómetro
  o la relación de un transformador invalida automáticamente el caché.

### Convenciones

Documentadas en el docstring de [nodalab/engine/components.py](../nodalab/engine/components.py).
Lo más importante:

- Nodo "0" es siempre GND.
- Unidades SI puras (V, A, Ω, F, H, s, Hz).
- Sign convention de `CurrentSource` es **SPICE** — si tu intuición
  dice "la fuente entrega +I a n_pos", probablemente tengas que invertir
  los nodos. Ver docstring de `CurrentSource` para el ejemplo.

---

## 3. Motor digital (`native/digital.rs`)

### Idea

Rust conserva la cola de eventos, los estados de los componentes y las trazas.
Cada compuerta o flip-flop tiene un retardo de propagación `t_pd`.
`nodalab/engine/digital_engine.py` enlaza el motor con la interfaz y el
simulador mixto. En el editor, ese mismo motor propaga los cambios de
entrada y conserva el estado de los dispositivos entre pasos.

### Modelo de señal

```
LogicLevel = { Z=-2, X=0, L=0, H=1 }
```

`X` y `L` comparten el valor 0. El buffer de tres estados deshabilitado
emite 0, según la semántica binaria de NODALAB.

### Componentes

Combinacionales (AND, OR, NOT, NAND, NOR, XOR, XNOR, BUF, TristateBuffer),
flip-flops (DFF, SRFF, JKFF, TFF), registros de desplazamiento, contadores
binarios, MUX/DEMUX, ROM, RAM. Ver módulo para la lista completa.

### Interfaz mínima

```python
sim = DigitalSimulator()
sim.add(AND("U1", inputs=["A", "B"], output="Y"))
sim.set_input("A", 1, at=0)
sim.set_input("B", 0, at=5e-9)
sim.run(until=50e-9)
sim.final_value("Y")     # estado final
sim.waveform("Y")        # [(t, valor), ...]
```

---

## 4. Coordinación mixta (`nodalab/engine/mixed_signal.py` + `bridges.py`)

### Algoritmo

Rust calcula las ventanas de intercambio de tamaño `dt_chunk`. En cada
ventana, Python conecta los resultados de los motores y actualiza el circuito:

1. MNA avanza el dominio analógico con `solve_transient`.
2. ADCs / comparadores leen los voltajes finales y publican señales
   digitales (eventos).
3. DigitalSimulator avanza hasta el final de la ventana.
4. Los DAC y los drivers lógicos internos actualizan las fuentes del MNA
   para la siguiente ventana. Los puentes PWM actualizan su salida promedio.

La UI crea comparadores CMOS y fuentes lógicas internas cuando un nodo
conecta ambos dominios; ADC y DAC no son símbolos del canvas. No hay
iteración entre dominios dentro de una ventana.

### Puentes disponibles

Los cálculos de los puentes se ejecutan en Rust. En una pasada, se procesan
por lotes y cada puente consulta solo sus pines en las trazas digitales.

| Puente | Dirección | Para qué |
|---|---|---|
| `ADC` | analógico → digital | Sample-and-hold + cuantización n-bit para uso desde la API |
| `DAC` | digital → analógico | Conversión de código a fuente MNA para uso desde la API |
| `ComparatorBridge` | analógico → digital (1 bit) | Histéresis configurable |
| `PWMBridge` | digital → analógico | Filtra señal PWM a su nivel DC promedio |
| `SampleAndHold` | analógico → analógico congelado | Para cadenas ADC |

---

## 5. UI (`main.py` + `nodalab/ui/`)

### Capas

| Capa | Archivo(s) | Responsabilidad |
|---|---|---|
| Ítems gráficos | `nodalab/ui/items/` | `ComponentItem`, `WireItem` — dibujo y picking |
| Escena | `nodalab/ui/scene.py` | `CircuitScene` — grid, snap opcional, conexión de pines, cables manuales y construcción del netlist (`build_engine_components_for_item`) |
| Diálogos | `nodalab/ui/dialogs/` | Editor de valores, instrumentos (multímetro, osciloscopio, generador), análisis digital, calculadoras y ajustes |
| Estilo | `nodalab/ui/style.py` | Colores del tema activo, fuentes, constantes geométricas, parseo SI |
| Metadata | `nodalab/ui/component_metadata.py` | Etiquetas de pines, prefijos, listas de tipos digitales |
| Ventana | `main.py` | `MainWindow`, toolbar, loop de simulación live, persistencia de circuitos |

### El puente UI → motor

`build_engine_components_for_item` en `nodalab/ui/scene.py` traduce un
`ComponentItem` de la escena al objeto correspondiente del motor
(`Resistor`, `VoltageSource`, etc.) usando los pines conectados como
nombres de nodo.

### Live simulation

`MainWindow._tick_live_transient` corre cada `_LIVE_TICK_MS` (50 ms = 20 Hz).
Las constantes `_LIVE_*` documentadas en `main.py` controlan el
trade-off CPU/precisión en tiempo real (tolerancias relajadas, muestras
por período, cota de pasos por tick).

---

## 6. Temas (`nodalab/theme_manager.py` + `themes/`)

`ThemeManager` carga colores desde JSON. Hay dos fuentes:

- Built-ins definidos en el propio módulo.
- Archivos `*.json` en `themes/` o `~/.nodalab/themes/`.

Cualquier módulo de UI accede a la paleta vía
`from nodalab.ui.style import COLORS`. Los colores son **propiedades**
del módulo de estilo, no constantes capturadas — al cambiar de tema
se actualizan transparentemente.

---

## 7. Firmware (`firmware/`)

Opcional e independiente del simulador: protocolo binario para alimentar
el osciloscopio con muestras reales desde un microcontrolador por USB-CDC.
El directorio contiene la especificación y ejemplos de referencia;
`firmware/README.md` explica cómo adaptarlos.

El receptor vive en `nodalab/engine/hw_stream.py` (decoder del frame
`0xAA 0x55 …`) y la integración con el dialogo del osciloscopio en
`nodalab/ui/dialogs/hardware_source_dialog.py`.

---

## 8. Tests (`tests/`)

Suite pytest. Los archivos principales son:

- `test_engine.py` — divisores, paralelos, mallas, filtro RC en frecuencia
  e impedancia compleja.
- `test_mixed.py` — compuertas, flip-flops, contador con overflow, registro
  de desplazamiento, bus, puentes y drivers internos de señal mixta.
- `test_project_io.py` — guarda y restauración de ajustes de proyectos desde
  la interfaz.
- `test_editor_scene.py` — undo/redo, alineación, distribución, snap, cables
  ortogonales manuales y ERC básico.
- `test_spice.py` — valores con sufijos y netlists SPICE básicos.

Convención: cada caso compara contra una solución analítica conocida
con tolerancia explícita (`pytest.approx`). Tests que dependen de una
convención del motor (como `test_current_source_parallel_resistors`)
documentan en el docstring de qué convención hablan y por qué el valor
esperado tiene el signo que tiene.

---

## 9. Cómo extender

### Añadir un componente analógico

1. Crear clase en `nodalab/engine/components.py` heredando de `Component`.
2. Codificar sus pines y parámetros en `nodalab/engine/native_netlist.py`.
   Implementar su contribución MNA en `native/netlist.rs` para los modos que correspondan.
3. Exportar en `nodalab/engine/__init__.py`.
4. Añadir tests en `tests/test_engine.py` con un caso analítico cerrado.
5. Para que aparezca en la UI: definir su entrada en
   `nodalab/ui/component_metadata.py` y registrar el dibujo en
   `ComponentItem`.

### Añadir una compuerta digital

1. Describir sus terminales en `nodalab/engine/digital_engine.py`.
2. Implementar el modelo y su propagación en `native/digital.rs`.
3. Exportar el descriptor en `nodalab/engine/__init__.py`.
4. Añadir una prueba de transiciones y retardos.

### Añadir un instrumento

Diálogo nuevo en `nodalab/ui/dialogs/`. Si lee del circuito (multímetro,
scope) consume el resultado del último `solve_*`. Si inyecta señal
(función generator), registra una `VoltageSourceAC` en la lista activa.
