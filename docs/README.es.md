<img src="img/zeus-eda-banner-es.png" alt="Zeus EDA · Esquemáticos, simulación de circuitos y diseño PCB" width="100%">

# Zeus EDA

Zeus es una aplicación **EDA (automatización del diseño electrónico)** de código abierto para dibujar esquemáticos, simular circuitos analógicos, digitales y de señal mixta, y diseñar placas PCB.

[Read the English documentation in the project README](../README.md).

El editor integra un multímetro, un osciloscopio de dos canales y un generador de funciones. Zeus usa Python y PyQt6 para la interfaz y Rust para la simulación analógica, digital y mixta.

![Captura principal](img/screenshot-main.png)

---

## Características

### Motor de simulación

- **Análisis DC** — lineal y no-lineal (Newton-Raphson) con continuación de fuente para circuitos con diodos, LEDs, BJT, MOSFET y op-amps.
- **Análisis AC** — barrido en frecuencia con factorización LU cacheada por punto de frecuencia.
- **Análisis transitorio** — paso adaptativo con control de error LTE para circuitos analógicos lineales y no lineales.
- **Motor digital** — simulación binaria a eventos con retardos de propagación.
- **Señal mixta** — puentes internos acoplan nodos analógicos y digitales compartidos durante la co-simulación.

### Componentes disponibles desde el editor

| Categoría | Componentes |
|---|---|
| Pasivos | Resistor, Potenciómetro, Capacitor, Inductor, Impedancia genérica |
| Fuentes | Voltaje DC, Voltaje AC, Corriente, Generador de funciones |
| Semiconductores | Diodo, LED (Vf por color), BJT NPN/PNP, MOSFET N/P, Op-Amp ideal, TL082 dual |
| Conversores | Transformador ideal, Puente de diodos rectificador |
| Digital | AND, OR, NOT, NAND, NOR, XOR, DFF, JKFF, TFF, SRFF, contador binario, MUX 2:1, NE555, estado lógico y reloj |
| Señal mixta | Puentes CMOS internos automáticos; ADC/DAC no son componentes del canvas |

La API del motor expone además XNOR, buffers, registros, memorias y clases de
puentes A/D. No todos están conectados al editor de esquemáticos.

### Instrumentos virtuales

- **Multímetro** — lecturas de voltaje DC/AC, corriente y resistencia entre dos pines del esquemático.
- **Osciloscopio** — 2 canales diferenciales, base de tiempo y escala vertical configurables; puede leer el stream serie opcional de hardware.
- **Generador de funciones** — senoidal, cuadrada y triangular con control de amplitud, frecuencia y offset.

### Herramientas auxiliares

- **Analizador de circuitos digitales** — tablas de verdad, minimización SOP/POS y construcción automática de un circuito de compuertas.
- **Calculadora de resistencias** — código de colores ↔ valor, serie E12/E24/E96.
- **Triángulo de potencia** — P, Q, S y factor de potencia para análisis AC.
- **Intercambio SPICE** — importa y exporta R, C, L, fuentes independientes y
  diodos en archivos `.cir`, `.net` o `.sp`. Conserva los nombres de nodo;
  subcircuitos, modelos y expresiones aún no se interpretan.
- **Temas** — soporte para temas JSON personalizables. Ver [`themes/README.md`](../themes/README.md) para crear el tuyo propio.

---

## Instalación

**Requisitos para ejecutar desde el código fuente.** Python 3.10 o superior y Cargo con Rust 1.85 o superior en Windows, Linux o macOS.

```bash
git clone https://github.com/pabdan2003/Zeus-EDA.git
cd Zeus-EDA
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux/macOS
source .venv/bin/activate
pip install -r requirements.txt
python scripts/build_native.py
python main.py
```

### Pantalla táctil en Kubuntu

En **Vista → Modo táctil**, Zeus muestra una barra inferior con botones grandes
y pliega el inspector. La preferencia se guarda en el equipo.

- Toca para seleccionar, colocar un componente o marcar el punto de un cable o
  una pista. En **Seleccionar**, arrastra una pieza para moverla y tócala dos
  veces para abrir su acción habitual.
- Junta o separa dos dedos para cambiar el zoom y deslízalos juntos para
  desplazar la vista. Usa **Mover vista** y **Zoom − / +** si el sistema entrega
  los toques como clics de ratón.
- Elige **Seleccionar** para cancelar un cable o una pista en curso.
  En la PCB, toca un pad y un punto de la pista, luego usa
  **Editar → Colocar vía** para seguir en la otra capa.
- Usa **Inspector** para ver propiedades, capas o resultados de simulación.

### Aplicación macOS

Para crear la aplicación distribuible de macOS, instala la herramienta de
empaquetado opcional y ejecuta:

```bash
python -m pip install ".[build]"
sh scripts/build_macos.sh
```

Esto genera `dist/Zeus.app` y `dist/Zeus-<version>-macOS.dmg`. El DMG incluye
un acceso a **Applications**. Arrastra **Zeus.app** sobre
él para instalar. En cada versión nueva, incrementa `version` en
`pyproject.toml`. Sustituye la aplicación instalada en Applications para actualizarla.
Las instalaciones nuevas guardan las preferencias y temas personalizados en `~/.zeus`.

Con Xcode instalado, la compilación para macOS usa un icono de Icon Composer con un fondo azul degradado y una capa transparente para el personaje.
Usa `--app-only` para compilar la aplicación sin generar un DMG.

Antes de distribuir fuera de un grupo pequeño y confiable, firma y notariza la
app con un certificado de Apple Developer; de lo contrario macOS mostrará una
advertencia de seguridad en el primer inicio.

### Instalador de Windows (pruebas)

En Windows x64, instala [Inno Setup](https://jrsoftware.org/isinfo.php) y la
herramienta de empaquetado opcional; después ejecuta PowerShell:

```powershell
py -m pip install ".[build]"
.\scripts\build_windows.ps1
```

Esto genera `dist\Zeus-<version>-Windows-x64-Setup.exe` con accesos en el menú
Inicio y, opcionalmente, en el escritorio.

## Descargas

La [pre-release v0.1.0](https://github.com/pabdan2003/Zeus-EDA/releases/tag/v0.1.0) incluye compilaciones para las plataformas de la tabla.
Estas descargas históricas usan el nombre **Kirho**. Para compilar Zeus, sigue las instrucciones anteriores.

| Plataforma | Arquitectura | Descarga |
| --- | --- | --- |
| macOS | Apple Silicon | [Imagen de disco (.dmg)](https://github.com/pabdan2003/Zeus-EDA/releases/download/v0.1.0/Kirho-0.1.0-macOS.dmg) |
| Windows | x64 | [Instalador (.exe)](https://github.com/pabdan2003/Zeus-EDA/releases/download/v0.1.0/Kirho-0.1.0-Windows-x64-Setup.exe) · [Portable (.zip)](https://github.com/pabdan2003/Zeus-EDA/releases/download/v0.1.0/Kirho-0.1.0-Windows-x64-portable.zip) |
| Linux (Debian / Ubuntu / Kubuntu) | amd64 | [Paquete Debian (.deb)](https://github.com/pabdan2003/Zeus-EDA/releases/download/v0.1.0/Kirho-0.1.0-Linux-amd64.deb) |
| Linux (Debian / Ubuntu / Kubuntu) | arm64 | [Paquete Debian (.deb)](https://github.com/pabdan2003/Zeus-EDA/releases/download/v0.1.0/Kirho-0.1.0-Linux-arm64.deb) |

En macOS, abrí la imagen de disco y arrastrá la aplicación incluida a **Aplicaciones**.

---

## Uso rápido

1. Abre Zeus con `python main.py`.
2. Elige una categoría y un componente; después haz clic en el canvas para colocarlo.
3. Conecta pines haciendo clic en un pin y luego en otro.
4. Haz doble clic en un componente para editar su valor.
5. Pulsa **▶ SIMULAR**; Zeus detecta automáticamente el modo DC, AC, digital o mixto.

## Ejemplos

Abre cualquier proyecto de [`examples/`](../examples/) con **Archivo → Abrir**.
Son circuitos funcionales, pequeños y pensados para aprender el editor y
comprobar una versión nueva.

| Área | Proyectos |
| --- | --- |
| Analógica | LED DC, regulador de intensidad LED, polarización fija BJT, filtros activos, transformador, factor de potencia |
| Digital | Compuertas lógicas, contador binario, MUX con reloj, 555 astable |
| Editor e instrumentos | Multímetro DC, hojas con Net Labels, subcircuito reutilizable |

| Simulación LED DC | Punto de operación BJT |
| --- | --- |
| ![Simulación LED DC](img/examples/led-dc-simulation.png) | ![Punto de operación BJT](img/examples/bjt-bias-dc.png) |

| Lógica digital | Diagrama de Bode pasa bajos |
| --- | --- |
| ![Simulación lógica digital](img/examples/digital-logic-simulation.png) | ![Bode pasa bajos](img/examples/bode-low-pass.png) |

### Corrección del factor de potencia

<p align="center">
  <img src="img/examples/power-factor.png" width="820" alt="Corrección del factor de potencia">
</p>

### Ejemplo mínimo (motor Rust desde la API de Python)

Este ejemplo llama al motor Rust de Zeus mediante la API `zeus.engine`.

```python
from zeus.engine import Resistor, VoltageSource, MNASolver

solver = MNASolver()
circuit = [
    VoltageSource("V1", "in", "0", 10.0),
    Resistor("R1", "in", "out", 1000.0),
    Resistor("R2", "out", "0", 1000.0),
]
result = solver.solve_dc(circuit)
print(result["voltages"]["out"])  # 5.0 V
```

---

## Estructura del proyecto

```
Zeus-EDA/
├── main.py                  # Entrypoint (lanza la ventana principal)
├── zeus/                  # Paquete principal
│   ├── circuit_analyzer.py  # Clasificación del modo y detección de fronteras mixtas
│   ├── spice.py             # Importación/exportación SPICE básica
│   ├── theme_manager.py     # Carga y persistencia de temas
│   ├── engine/
│   │   ├── mna.py           # Solver MNA (DC, AC, transitorio)
│   │   ├── components.py    # Modelos de componentes analógicos
│   │   ├── digital_engine.py# Simulador digital a eventos
│   │   ├── bridges.py       # Conversores analógico ↔ digital
│   │   └── mixed_signal.py  # Coordinador de simulación mixta
│   └── ui/
│       ├── scene.py         # Escena QGraphics y construcción del netlist
│       ├── items/           # ComponentItem, WireItem
│       ├── dialogs/         # Instrumentos y diálogos de configuración
│       └── style.py         # Tema, fuentes y constantes visuales
├── themes/                  # Temas JSON (datos)
├── examples/                # Circuitos .csin listos para abrir
├── firmware/                # Protocolo y ejemplos de firmware para sonda física
└── tests/                   # Suite pytest (motor, editor, SPICE y E/S de proyectos)
```

---

## Tests

```bash
pip install -r requirements-dev.txt
python scripts/build_native.py
pytest -v
```

Los pushes a `main` y los pull requests ejecutan la suite contra Python 3.10, 3.11 y 3.12 en GitHub Actions (ver `.github/workflows/ci.yml`).

---

## Roadmap

Consulta el [registro de cambios](../CHANGELOG.md) para ver las modificaciones de la versión de trabajo.

- [x] Migración de tests a `pytest` + CI en GitHub Actions.
- [x] Diagramas de Bode (magnitud y fase) sobre el análisis AC existente.
- [ ] FFT en el osciloscopio.
- [x] Importación/exportación SPICE básica (R, C, L, V, I, D).
- [x] Subcircuitos reutilizables (encapsulado de selección).
- [x] Undo de cambios mediante snapshots.
- [x] Redo, duplicado, alineación/distribución, snap y codos manuales en cables.
- [ ] Migración opcional de snapshots a `QUndoStack`.
- [ ] Sondas persistentes en el esquemático.

Para guardar un bloque reutilizable, selecciona sus componentes y pulsa
**＋ Crear Subckt**. Las redes compartidas con el resto de la hoja se convierten
en pines bidireccionales. Incluye etiquetas de red de entrada o salida
conectadas para nombrar los pines y definir sus direcciones. La tierra sigue
siendo global. Sin una selección se empaqueta toda la hoja mediante sus
etiquetas. Coloca el bloque guardado desde **⊞ Subcircuitos**.

---

## Contribuciones

Las contribuciones son bienvenidas. Antes de abrir un PR:

1. Lee [`docs/architecture.md`](architecture.md) para entender la separación entre motores y las convenciones globales (signos, unidades, nombres de nodos).
2. Ejecuta los tests existentes y añade los que correspondan al cambio.
3. Para cambios en el motor, incluye un caso de validación contra una solución analítica conocida.
4. Para cambios visuales, adjunta una captura antes/después.

Mapas rápidos por paquete:

- [`zeus/engine/README.md`](../zeus/engine/README.md) — qué hace cada archivo del motor.
- [`zeus/ui/README.md`](../zeus/ui/README.md) — qué hace cada archivo de la UI.
- [`themes/README.md`](../themes/README.md) — formato JSON de los temas y cómo crear el tuyo.
- [`firmware/README.md`](../firmware/README.md) — protocolo binario para la sonda física del osciloscopio.

---

## Licencia

Distribuido bajo la [licencia MIT](../LICENSE).
