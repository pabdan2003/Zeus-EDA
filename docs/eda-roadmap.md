# Hoja de ruta de NODALAB para PCB, simulación y diseño de chips

**Propuesta · 10 de diciembre de 2026**

NODALAB ya tiene simulación DC, AC, transitoria, digital y mixta, más un editor PCB de dos caras con ruteo manual y automático, vías, ancho editable, pares diferenciales y DRC básico. También tiene importación STEP, vista 3D, impresión 1:1 con espejo, BOM y exportación CNC con SVG y taladros Excellon. El backend opcional RP2040 ejecuta un subconjunto de MicroPython en un entorno cooperativo. La ruta amplía esos flujos hasta cubrir las funciones identificadas en Proteus, Multisim/Ultiboard y Synopsys. [Arquitectura actual](architecture.md) · [Backend RP2040](../backends/nodalab-rp2040-backend/README.md)

## Lenguajes y reparto de responsabilidades

| Área | Primera opción | Implementación |
|---|---|---|
| Núcleo numérico, campañas y señales | **Rust** | Extender MNA y la álgebra dispersa de `native/`. Reutilizar factorizaciones cuando la estructura lo permita, limitar paralelismo según memoria y procesar muestras en bloques. |
| PCB, modelos y formatos | **Rust** | Geometría con unidades enteras y una precisión fijada por formato, conectividad, DRC, ruteo, polígonos, reglas, analizadores de archivos y exportadores. Qt consume los resultados. |
| Firmware y co-simulación | **Rust** para reloj, señales y periféricos propios. **C#** o **C/C++** en adaptadores de emuladores | Mantener un proceso por backend cuando convenga para aislarlo. El firmware del usuario puede seguir en C/C++, Rust o MicroPython según la familia. |
| HDL y modelos compactos | **SystemVerilog** para diseños, aserciones y testbenches. **Verilog-A** para modelos analógicos. **Rust** para integración | Usar compiladores y simuladores compatibles como backend. Los formatos HDL siguen siendo parte de la interfaz del producto. |
| ECAD–MCAD y verificación de silicio | **Rust** para el modelo de datos, los flujos y la validación. **C++** en las bibliotecas geométricas existentes | Usar Open CASCADE para sólidos y ensamblajes STEP. Integrar KLayout y herramientas de PEX mediante archivos y procesos. Los decks conservan el lenguaje del PDK, por ejemplo Ruby en KLayout. |
| Interfaz y herramientas de prueba | **Python/PyQt6** para edición y configuración. **Swift/AppKit** para funciones nativas de macOS. **Python** para automatización y referencia | Mantener la interfaz multiplataforma y el puente nativo de impresión. Enviar lotes grandes entre Python y Rust mediante la ABI C existente. |
| Instrumentos de NI | **LabVIEW G** para el VI y **Rust** para el puente | El conector opcional consume y produce muestras con tiempo simulado y unidades. Se valida con el runtime de NI en los sistemas soportados por esa integración. |

Rust es la opción por defecto para código nuevo que se ejecuta por elemento, evento o muestra. Mantener un motor canónico de NODALAB y un modelo físico de PCB. Los solucionadores externos sirven como referencia en CI y se ofrecen como adaptadores explícitos para las capacidades externas. Para una dependencia externa, registrar versión, plataforma, necesidad de instalación y coste de arranque en la matriz de soporte. La aplicación base debe arrancar con sus funciones actuales sin cargar emuladores, herramientas ASIC ni el runtime de NI. Mover trabajo desde Python sólo con pruebas de paridad y mediciones de tiempo, memoria pico y respuesta de la interfaz. [Soporte de plataformas de Rust](https://doc.rust-lang.org/rustc/platform-support.html)

## Fase 0 · Contratos y medición

- Fijar cuatro casos de referencia versionados que incluyan una fuente de alimentación con PCB de dos caras, una PCB de cuatro capas con BGA y pares diferenciales, un circuito mixto con firmware y un chip de prueba con modelos de PDK. Añadir un amplificador, un oscilador y un circuito con tolerancias para los análisis numéricos.
- Identificadores estables de componentes y redes, tiempo simulado explícito, unidades SI y archivos versionados. Mantener lectura de `.csin` y `.kpcb` actuales con migraciones probadas. Definir un contrato común de señales y resultados que sirva al osciloscopio, al analizador lógico y al visor HDL.
- Medir compilaciones equivalentes en macOS Apple Silicon, Windows x86-64 y Linux x86-64. Incorporar pruebas de arranque, importación, guardado, cancelación y recuperación. Para módulos opcionales, publicar sus plataformas probadas por separado.
- **Salida.** Reproducir los resultados actuales con la misma semilla y tolerancias por circuito. Registrar mediana, p95 y memoria pico del flujo completo. Fijar presupuestos tras medir en el hardware de referencia. Medir por separado importación, cálculo, renderizado y salida a disco.

## Fase 1 · PCB fabricable y biblioteca de componentes

**Implementado.** En PCB, **Archivo → Exportar Gerber y Excellon** escribe las nueve capas de una placa de dos caras y separa los taladros PTH y NPTH cuando existen. **Placa → Reglas por red** guarda los mínimos de ancho, separación y taladro en el proyecto. El DRC y el ruteo aplican la regla más restrictiva para cada contacto. Validamos el paquete de referencia con Gerbonara.

**Implementado.** Las zonas de cobre calculan el relleno en Rust a partir de la red, los obstáculos, las prioridades y la separación. Tienen alivios térmicos, descarte opcional de islas aisladas y zonas de exclusión. El cobre resultante se usa en la conectividad, el DRC, las vistas 2D y 3D, la impresión y las exportaciones. **Archivo → Exportar ODB++** empaqueta el perfil, las capas de fabricación, las redes, los taladros y los componentes de ambas caras en ODB++Design 8.1. La validación con un fabricante sigue pendiente. **Archivo → Exportar DXF mecánico** guarda el contorno y los taladros en milímetros, separados por metalización.

**Implementado.** La pila física admite de 2 a 16 capas de cobre con materiales y espesores por capa. Las capas internas participan en el ruteo, el DRC y los planos de cobre. Los taladros y vías pasantes abarcan la pila completa. Gerber numera las capas físicas y ODB++ añade el orden y los materiales en la matriz y en `stackup.xml`. **Archivo → Exportar IPC-D-356A** genera los puntos de prueba de un diseño individual, con acceso por capa y distinción entre PTH y NPTH. **Archivo → Exportar ensamblaje STEP** incluye el contorno de la placa, su espesor, los taladros y los modelos asignados en ambas caras. Los modelos de componentes se exportan a partir de la malla guardada en el proyecto.

**Rust para el modelo, la validación y los formatos. C++/Open CASCADE para el ensamblaje STEP. Python/Qt para la edición.**

- Modelar capas, materiales, grosor del dieléctrico, cobre interno y contornos con arcos y recortes. Añadir zonas y planos de cobre por red, relleno automático, antipads, alivios térmicos, prioridades, regeneración y zonas de exclusión. Mantener las reglas globales como valores iniciales de las placas existentes.
- Añadir clases de red con anchos, separaciones y tipos de vía. Implementar DRC incremental con índice espacial, reglas por capa y clase, comprobación de conectividad y navegación al fallo. Añadir selección cruzada entre PCB y esquemático por identificador y anotación bidireccional de cambios eléctricos con confirmación. Incorporar variantes de montaje, referencias DNP, BOM por variante y archivos de colocación.
- Exportar Gerber X2 de cobre, máscara, pasta, serigrafía y contorno. Separar taladros metalizados y no metalizados en Excellon. Añadir ODB++ con pila, capas, redes, componentes y taladros. Mantener un origen y orientación comunes entre exportación, CNC e impresión. Añadir IPC-D-356A para prueba eléctrica y DXF para intercambio mecánico plano.
- Exportar el ensamblaje completo en STEP, con el contorno y el espesor reales, posición, rotación y cara de cada componente. Usar los modelos asignados. Añadir IDF e IGES como formatos secundarios de intercambio mecánico.
- Ampliar el catálogo con importación de símbolo, huella, modelo SPICE y STEP como datos relacionados, con mapeo de pines verificable. Añadir un asistente de creación de huellas, biblioteca por proyecto y búsqueda en proveedores con integración opcional. Separar la información suministrada por terceros de los modelos mantenidos por NODALAB.
- **Salida.** Un visor independiente abre Gerber/Excellon y ODB++. Comparar capas, taladros, redes, contorno y origen con el diseño. Verificar una placa de cada caso con un fabricante, y comparar el ensamblaje STEP en un CAD mecánico externo, incluidas las piezas de la cara inferior. [Gerber de Ucamco](https://www.ucamco.com/en/guest/downloads/gerber-format) · [ODB++Design](https://odbplusplus.com/design/odb-design-format-specification/) · [STEP en Open CASCADE](https://occt3d.com/dev/doc/overview/html/occt_user_guides__step.html)

## Fase 2 · PCB de alta velocidad

**Implementado.** El cálculo de las trayectorias en paralelo y la diferencia de longitud de un par diferencial se ejecutan en Rust. La herramienta puede operar sobre las capas internas de la pila.

**Implementado.** Las vías ciegas y enterradas guardan el tramo de cobre y se pueden colocar, cambiar de tramo o usar mientras se rutea. El autorouter reutiliza vías donde las capas se solapan y permite elegir el tramo para las nuevas. Excellon, ODB++ e IPC-D-356A preservan el inicio y el final del taladro. El DXF separa tramos y el STEP representa sus profundidades. La sintonización genera serpentinas de 45° para una pista o iguala dos pistas seleccionadas, con comprobaciones de conectividad y DRC. La calculadora toma los espesores y εr de la pila y estima impedancia simple y diferencial para microstrip y stripline simétrica según AN-905. [Modelo AN-905 de Texas Instruments](https://www.ti.com/lit/an/snla035/snla035.pdf)

**Implementado.** El editor coloca microvías láser entre capas adyacentes y verifica diámetro, anillo y profundidad antes de colocarlas. Excellon y ODB++ separan el proceso láser. Se pueden importar bolas BGA con un CSV `ball,x_mm,y_mm,net` y sacar pistas con dogbone y vía mecánica o láser. Un BGA de 4 × 4 bolas a 0,8 mm escapó a la primera capa interna sin errores DRC. El empuje local previsualiza desplazamientos de pistas y vías, conserva los contactos eléctricos, y aplica el conjunto como una sola operación deshacible. El escape con vía en pad coloca una microvía láser rellena y tapada por cada tramo entre capas adyacentes. En dos pruebas de 4 × 4 bolas a 0,5 mm, una por cada cara, las 16 bolas escaparon a través de dos tramos sin errores de DRC. Excellon y ODB++ conservan la cara de entrada y las instrucciones de relleno y tapado. Falta confirmar la secuencia de laminación y la fiabilidad con un fabricante. [Guía de escape BGA de Texas Instruments](https://www.ti.com/lit/an/spma056/spma056.pdf)

**Rust para geometría, ruteo e integridad de señal. Python/Qt para maniobras interactivas e informes.**

- Ruteo `push-and-shove` con previsualización, empuje de pistas y vías, reglas de exclusión, retroceso y deshacer atómico. El autorouter reutiliza la geometría y el DRC del ruteo manual. Añadir paso entre capas según reglas, vías ciegas, enterradas y microvías, y escape de BGA acorde al proceso de fabricación.
- Clases y restricciones para pares y grupos de redes, impedancia objetivo, separación, longitud máxima y tolerancia de desfase. Añadir sintonización con serpentinas dentro de un par y entre pares o buses, edición posterior y comprobación en vivo con informe de incumplimientos.
- Calculadora de impedancia simple y diferencial para microstrip y stripline a partir de la pila y materiales. Validar contra un solucionador externo y, para fabricación, contra la pila y los cupones del proveedor. Incorporar aviso sobre el modelo empleado y sus límites.
- **Salida.** Un BGA de referencia escapa con las vías autorizadas, el ruteo manual desplaza cobre sin romper conectividad, y varios pares quedan dentro de sus tolerancias con un informe reproducible. [Proteus, ajuste de longitudes](https://www.labcenter.com/documentation/mergedProjects/PCB%20Layout%20Manual/HIGH_SPEED_ROUTING/Length_Matching.htm) · [Ultiboard, ruteo y capas](https://www.ni.com/en/support/documentation/supplemental/12/ni-multisim-and-ni-ultiboard-professional-product-features.html)

## Fase 3 · SPICE, análisis y convergencia

**Implementado.** El evaluador SPICE en Rust admite `.PARAM` global, referencias adelantadas, expresiones aritméticas y sufijos de ingeniería en los elementos que ya importa NODALAB. Informa parámetros indefinidos, ciclos y resultados no finitos.

**Implementado.** **Herramientas → Barrido DC de fuente** barre una fuente independiente de tensión o corriente y mide un nodo del circuito analógico. Rust programa las muestras y el motor nativo resuelve el punto de trabajo. La tabla permite cancelar y exportar CSV.

**Implementado.** La importación SPICE admite `.MODEL … D(...)` para corriente de saturación, idealidad y resistencia serie. El evaluador de Rust resuelve expresiones y parámetros globales de los tres campos. NODALAB conserva el modelo en el esquema y avisa sobre parámetros del modelo sin equivalencia, como la capacitancia de juntura o la ruptura SPICE.

**Implementado.** Rust carga `.INCLUDE` y `.INC`, selecciona secciones mediante `.LIB archivo sección` y acepta `.LIB archivo` para bibliotecas planas estilo PSpice. Resuelve las rutas relativas desde el archivo que declara la referencia. Los fallos de archivo, sección y ciclos se indican antes de modificar el esquema. [Sintaxis de bibliotecas de ngspice](https://nmg.gitlab.io/ngspice-manual/circuitdescription/lib.html)

**Implementado.** Rust expande instancias `X` anidadas para las primitivas R/C/L/V/I/D. Admite valores por defecto en `.SUBCKT`, el marcador `PARAMS:`, overrides por nombre, `.PARAM` local y `.MODEL D` local con IS/N/RS. Los valores locales ocultan sus homónimos externos, y las expresiones de argumentos se evalúan donde se hace la llamada. La importación materializa las instancias en el esquema. Quedan las declaraciones de subcircuitos dentro de otros subcircuitos y las expresiones comportamentales. [Parámetros de subcircuitos](https://nmg.gitlab.io/ngspice-manual/circuitdescription/paramparametricnetlists/subcircuitparameters.html)

**Implementado.** El importador SPICE lee tarjetas `Q` con modelos NPN/PNP (Ebers–Moll con efecto Early directo, `IS/BF/BR/NF/NR/VAF`) y tarjetas `M` con modelos NMOS/PMOS de nivel 1 (`VTO/KP/LAMBDA` y geometría `W/L`). Los modelos globales y locales se guardan en el esquema y se pueden reexportar. Los MOSFET admitidos tienen el cuerpo conectado a la fuente. El subconjunto MOS3 agrega degradación de movilidad y saturación de velocidad (`THETA`, `VMAX`, `U0`) con cuerpo unido a la fuente. Quedan el MOS3 completo, BSIM, el sustrato independiente y los efectos de alta inyección. [Parámetros BJT](https://nmg.gitlab.io/ngspice-manual/bjts/bjtmodels_npn_pnp.html) · [Parámetros MOS](https://nmg.gitlab.io/ngspice-manual/mosfets/mosfetmodels_nmos_pmos/ngspicelevel1%2C2%2C3and6parameters.html)

**Implementado.** El Bode linealiza diodos y transistores en el punto de operación DC del esquema. El análisis de pequeña señal calcula en Rust el ruido térmico de resistencias, el ruido de disparo de diodos y BJT, el ruido térmico de canal de MOSFET y el ruido `1/f` para BJT/MOSFET con `KF/AF`. El MOSFET usa `TOX` para la densidad de ruido `1/f`. Una solución adjunta por frecuencia da las densidades referidas a entrada y salida. Se pueden exportar en CSV y consultar el ruido RMS en la banda del barrido. La temperatura seleccionada escala las fuentes térmicas. Quedan el ruido de avalancha, las fuentes de ruido correlacionadas y el ajuste de parámetros eléctricos con la temperatura. [Convenciones del análisis de ruido](https://nmg.gitlab.io/ngspice-manual/analysesandoutputcontrol_batchmode/analyses/noise_noiseanalysis.html)

**Implementado.** Los BJT importados admiten capacitancia de juntura CJE/CJC, potencial y graduación VJE/VJC/MJE/MJC, continuación directa FC y tiempo de tránsito directo TF. Los MOSFET de nivel 1 admiten las capacitancias de solapamiento CGSO/CGDO/CGBO escaladas por W/L y la juntura drenador-cuerpo CBD/PB/MJ/FC con cuerpo unido a fuente. Rust calcula la carga y su derivada en AC y transitorio. La simulación conserva el estado de las junturas al reanudar un transitorio.

**Implementado.** En Bode, selecciona una resistencia serie de la fuente para calcular la figura de ruido. La referencia térmica se calcula para esa resistencia a 290 K usando la transferencia al nodo medido. Opcionalmente, se excluye el ruido de la resistencia de carga del cálculo de figura. La carga permanece conectada y ambas resistencias siguen contribuyendo a las curvas de densidad total. [Definición y referencia de 290 K](https://helpfiles.keysight.com/csg/pxivna/Applications/Noise_Figure.htm)

**Rust para el motor de producción. ngspice como referencia independiente. Verilog-A y OSDI para modelos compactos cuando el contrato esté validado.**

- **Importación.** Lectura estructurada de `.SUBCKT`, `.MODEL`, `.PARAM`, `.INCLUDE`, `.LIB`, expresiones, fuentes comportamentales y unidades. Publicar una matriz de sintaxis SPICE y PSpice con casos soportados y errores precisos. Incorporar macromodelos de fabricantes por familias y pruebas contra curvas de referencia. Añadir modelos de dispositivo de RF y potencia conforme los requieran los casos de prueba.
- **Análisis lineales y espectrales.** Polos y ceros, función de transferencia, ruido referido a entrada y salida, figura de ruido, Fourier con condiciones de muestreo explícitas y distorsión armónica. Distinguir el análisis de pequeña señal de la distorsión medida sobre un transitorio.
- **Análisis paramétricos y estadísticos.** Barridos DC, de parámetros y temperatura, anidados y por lotes. Sensibilidad, Monte Carlo con semillas y correlaciones, y peor caso con método documentado. Añadir puntos de proceso, tensión y temperatura donde existan modelos de esquina. El informe conserva tolerancias, semilla y parámetros del modelo.
- **Operación diaria.** Perfiles persistentes con instrumentos, sondas, expresiones, marcadores y resultados; visor/postprocesador con trazas, comparación de ejecuciones y exportación tabular. Asistente de convergencia con causas visibles, componentes o nodos problemáticos, residuales, métodos de continuación y pasos sugeridos. Preservar las opciones originales y registrar los ajustes usados.
- **Salida.** Cada análisis tiene un circuito analítico o una simulación de referencia y un caso adverso. Comparar frecuencias, fases, amplitudes, densidad espectral, residuales y distribución de resultados con tolerancias por métrica. Los cambios incompatibles en semántica SPICE se informan antes de simular. [Análisis de ngspice](https://nmg.gitlab.io/ngspice-manual/introduction/supportedanalyses.html) · [OpenVAF y OSDI](https://openvaf.semimod.de/docs/getting-started/usage/) · [Análisis de Multisim](https://www.ni.com/en/support/documentation/supplemental/10/ni-multisim-and-ultiboard-academic-features.html)

## Fase 4 · Instrumentación, fallos y LabVIEW

**Implementado.** El osciloscopio calcula Fourier, RMS por armónico, fase y THD en Rust sobre períodos completos de la captura. Admite pasos variables y avisa cuando el muestreo resulta insuficiente para el orden solicitado.

**Implementado.** El osciloscopio decodifica UART en Rust sobre la captura visible de un canal. Admite de cinco a nueve bits, paridad, uno o dos bits de parada y polaridad invertida. Muestra tiempos, datos y errores de paridad, trama o captura incompleta, y permite guardar las tramas como CSV. Las pruebas incluyen transmisiones consecutivas con pasos de muestreo variables. [Formato de trama USART](https://onlinedocs.microchip.com/oxy/GUID-A299F4E7-F38C-4DF5-96C0-A87B9F519156-en-US-4/GUID-1CA22AB3-4034-427F-8627-A05F698053AF.html)

**Implementado.** Los dos canales del osciloscopio decodifican I²C y SPI en Rust y exportan eventos con tiempos a CSV. I²C muestra inicio, inicio repetido, parada, direcciones de 7 y 10 bits y ACK/NACK. SPI admite los modos 0–3, palabras de 4–32 bits y orden configurable. El osciloscopio también abre una captura de cuatro redes (`SCK`, `MOSI`, `MISO`, `CS`) con palabras emparejadas, polaridad de selección configurable y marcas de tramas incompletas. [I²C UM10204](https://www.nxp.com/docs/en/user-guide/UM10204.pdf) · [Modos SPI](https://onlinedocs.microchip.com/oxy/GUID-22527069-B4D6-49B9-BACC-3AF1C52EB48C-en-US-21/GUID-0E901CC4-8D8D-458D-8FF5-8898F0C41259.html)

**Rust para adquisición, decodificación y fallos. Python/Qt para visualización. LabVIEW G para VIs.**

- Añadir analizador lógico multicanal con disparos, cursores, memoria de captura y visor de buses. Sumar terminal serie, sondas permanentes, instrumentos de espectro y FFT, y disparos que correlacionen señales digitales y analógicas.
- Insertar fallos reproducibles de circuito abierto, corto, deriva paramétrica y fallos digitales temporales o persistentes. Programar el tiempo de inyección, registrar el estado y vincularlo al perfil del experimento.
- Integrar VIs personalizados de LabVIEW como instrumentos **y fuentes** de simulación mediante un adaptador de NI, con contrato de unidades, canales, bloques de muestras y sincronización. La ruta se valida primero con una combinación concreta de LabVIEW/runtime y sistema operativo. Publicar soporte adicional sólo tras probarlo.
- **Salida.** Ejemplos analógico y digital disparan, decodifican y exportan la misma captura al reabrir el proyecto. Un VI mide una señal y otro genera una señal consumida por el motor. Una campaña de fallos reproduce sus resultados. [Instrumentos de Multisim](https://www.ni.com/en/support/documentation/supplemental/07/explore-circuit-behavior-using-simulation-driven-instruments-in-.html) · [Interoperabilidad de LabVIEW](https://www.ni.com/en/shop/labview/using-python-matlab-and-c-with-labview.html)

## Fase 5 · Microcontroladores con firmware real

**Implementado.** El backend AVR puede detener la ejecución entre instrucciones y marca cada avance con el contador del emulador. Un circuito DC intercambia GPIO y ADC en esos límites.

**Implementado.** Se incorporaron cuatro perfiles AVR (dos ATmega328P, ATmega2560 y ATmega32U4) y se amplió el backend RP2040. En macOS Apple Silicon y Debian se ejecutaron los HEX de prueba con simavr, con GPIO nominal de 5 V para AVR y 3,3 V para RP2040. Se comprobó además la entrada digital del ATmega328P y el ADC virtual del RP2040. El puente AVR actualiza GPIO en tramos de 5 ms emulados. Quedan la sincronización a nivel de ciclo, periféricos temporizados y depuración. [Guía y matriz de soporte](microcontroller-simulation.md)

**Rust para el reloj de co-simulación y el intercambio GPIO. C# o C/C++ sólo en adaptadores a emuladores ya disponibles.**

- Definir intercambio de eventos entre la CPU, los periféricos y la simulación eléctrica con límites de tiempo, interrupciones y estados de pin. Mantener el backend RP2040 actual para proyectos que usan su API cooperativa. Añadir ejecución de firmware compilado con un backend que demuestre el soporte del dispositivo y periféricos concretos.
- Cubrir en entregas sucesivas RP2040, un microcontrolador Cortex-M como STM32, AVR y PIC. Seleccionar partes exactas por disponibilidad de modelos y pruebas, y publicar una matriz por modelo de interrupciones, GPIO, temporizadores, PWM, ADC, UART, I²C y SPI. Elegir Renode u otro emulador por su soporte verificable para cada familia. Tratar PIC como integración propia si la herramienta disponible requiere un adaptador diferente.
- Cargar ELF con símbolos y los formatos binarios admitidos por cada placa, incluidos HEX y UF2 cuando corresponda. Desde el depurador, abrir fuente, poner breakpoints, avanzar instrucción o línea, ver variables, registros, memoria, watchpoints y correlacionarlos con transiciones del circuito.
- **Salida.** Probar en cada familia al menos arranque, interrupciones, periféricos anunciados, depuración por código fuente y co-simulación con un circuito real de ejemplo. Comparar temporización y resultados con trazas de hardware en los periféricos declarados. Explicitar qué modelos son funcionales y cuáles validan tiempos de ciclo. [Renode y depuración GDB](https://renode.readthedocs.io/) · [Proteus VSM y depuración](https://www.labcenter.com/documentation/mergedProjects/VSM%20Studio/Content/Testing_and_Debugging.htm)

## Fase 6 · SystemVerilog y verificación RTL

**Implementado.** Rust ejecuta bancos SystemVerilog con Icarus, recoge el estado y abre sus VCD de cuatro estados. El puente RTL agrupa flancos simultáneos de varios relojes, preserva X/Z y sincroniza el esquema DC con los límites de instrucción de una placa AVR. Verilator ejecuta aserciones y combina la cobertura por semillas. [Guía y ejemplo](rtl-asic.md)

**SystemVerilog para RTL, aserciones y bancos de prueba. Rust para lanzar trabajos, sincronizar señales, indexar trazas y presentar resultados. C++/Verilator y Python/cocotb donde corresponda.**

- Importar proyectos HDL con módulos, paquetes, parámetros y buses. Integrar un backend compilado para el subconjunto soportado por Verilator y una ruta de cuatro estados comprobada para los diseños que lo requieran. Hacer explícita la semántica de X/Z en fronteras entre el HDL, la lógica de NODALAB y el motor analógico.
- Ejecutar testbenches nativos de SystemVerilog y cocotb, con regresiones por semilla, aserciones SVA, informes de cobertura de código y funcional, y depuración mediante fuente, jerarquía y formas de onda. Añadir UVM con un perfil de pruebas propio y publicar las clases, la cobertura y las construcciones soportadas por cada backend.
- Conectar un módulo HDL a señales del esquemático y al backend de firmware. Permitir pausar, continuar y correlacionar eventos en un único eje de tiempo. Separar esta verificación de la síntesis y la implementación física.
- **Salida.** Un periférico RTL y su banco de prueba pasan tanto en ejecución sin interfaz como en la aplicación. Hay casos de aserción fallida, cobertura parcial, estados X/Z y relojes múltiples. La tabla de compatibilidad identifica las construcciones que requieren otro backend. [Lenguajes de Verilator](https://verilator.org/guide/latest/languages.html) · [Simuladores de cocotb](https://docs.cocotb.org/en/stable/simulator_support.html) · [VCS de Synopsys](https://www.synopsys.com/verification/simulation/vcs.html)

## Fase 7 · Diseño físico y verificación de chips

**Implementado.** El inspector GDSII lee unidades, capas y jerarquías. El coordinador Rust comprueba el commit del PDK IHP SG13G2 y ejecuta los decks KLayout de DRC y LVS, y KPEX para exportar un subcircuito SPICE con R/C. Yosys mapea RTL contra una Liberty del PDK. El coordinador ejecutó la colocación, el ruteo y la extracción SPEF de un registro en IHP SG13G2 mediante ORFS y OpenROAD. [Configuración y artefactos](rtl-asic.md)

**Rust para modelo de proyecto, importación, resultados y coordinación. KLayout para DRC/LVS y edición de geometría durante el piloto. Herramientas PEX especializadas.**

- Crear un flujo ASIC con PDK versionado, celdas, capas de proceso, dispositivos y modelos de simulación. Usar un PDK abierto para el piloto, como IHP SG13G2, con el estado de validación que declare el proyecto. Mantener separados los datos físicos del chip y los de la PCB. Habilitar captura y edición de layout por celdas, pines y jerarquías.
- Añadir visualización de fallos DRC por regla, LVS con correspondencia de redes y dispositivos, y extracción de parásitos R/C con mapeo al esquemático. Ejecutar simulación poslayout y comparar contra el original. Usar formatos estándar para intercambiar redes y parásitos.
- Generar GDSII jerárquico con capas, unidades y referencias correctas. Para lógica digital sintetizable, añadir una ruta opcional de síntesis, colocación y ruteo hasta GDSII mediante herramientas del ecosistema OpenROAD. Hacer explícitos la versión del PDK, los decks, las reglas omitidas y los informes de cada ejecución.
- **Salida.** Un bloque analógico y un bloque digital de prueba generan GDSII reabierto en un visor independiente. Los casos válidos pasan los decks de referencia y los casos con errores diagnósticos fallan. Extraer parásitos y verificar el efecto poslayout. La aprobación de fabricación se registra por proceso y deck cualificado. [KLayout LVS](https://www.klayout.org/downloads/master/doc-qt5/manual/lvs_overview.html) · [OpenROAD y OpenRCX](https://github.com/The-OpenROAD-Project/OpenROAD) · [Estado del PDK de IHP](https://github.com/IHP-GmbH/IHP-Open-PDK/blob/main/README.md)

## Fase 8 · Fiabilidad de silicio

**Piloto implementado.** El solver disperso de Rust calcula caída IR estática, corriente por tramo y densidad cuando hay sección transversal. El análisis comparte el grafo de resistencias con la extracción de R/C mediante un subcircuito KPEX plano. En la red VDD del registro ruteado, calculó 9,92689 µV de caída máxima sobre los mismos 2075 segmentos que PDNSim usó para calcular 9,92648 µV. [Formato y ejemplo](rtl-asic.md)

**Rust para paralelismo controlado, métricas y orquestación. Modelos de proceso y solucionadores de referencia para calibración.**

- Calcular caída IR estática y dinámica y densidad de corriente sobre redes extraídas. Añadir electromigración y límites dependientes del proceso y la temperatura. Incorporar autocalentamiento, acoplamiento electrotérmico y modelos de envejecimiento como BTI/HCI cuando el PDK los suministre.
- Añadir reglas eléctricas de chip, rutas ESD y simulación de fallos analógicos. Extender Monte Carlo a eventos raros y alto sigma, con estimadores, intervalos de confianza y manejo reproducible de semillas. Comparar primero el estimador contra distribuciones conocidas y Monte Carlo directo en regímenes que lo permitan.
- **Salida.** Correlacionar informes de caída IR, electromigración, variabilidad y respuesta térmica con casos de referencia del proceso. Publicar métricas, tolerancias, versiones y límites de validación. La calificación para aprobar un diseño de producción requiere los datos y la aceptación del proceso de fabricación. [PrimeSim Reliability Analysis](https://www.synopsys.com/content/dam/synopsys/implementation%26signoff/datasheets/primesim-reliability-analysis-ds.pdf#page=1)

## Orden de entrega

| Entrega | Depende de | Demostración |
|---|---|---|
| 1. PCB fabricable | Fase 0 | Paquete Gerber/Excellon, zonas, DRC por red, variantes y STEP. |
| 2. Simulación de laboratorio | Fase 0, luego análisis de fase 3 antes de instrumentos que los consumen | SPICE importable, análisis reproducibles, captura y protocolos. |
| 3. PCB rápida | Fase 1 | BGA, microvías, ruteo con empuje y pares sintonizados. |
| 4. Co-simulación | Contrato de señales y tiempos de fase 0, instrumentos de fase 4 | Firmware depurable y SystemVerilog conectados al circuito, con cobertura. |
| 5. ASIC verificable | Modelos y análisis de fase 3. HDL de fase 6 para el flujo digital | GDSII, DRC/LVS, PEX y simulación poslayout. |
| 6. Fiabilidad ASIC | Fases 3 y 7 | IR, electromigración, térmica, envejecimiento y variabilidad de alto sigma. |

La primera entrega empieza por la geometría PCB y el paquete Gerber/Excellon. El trabajo de SPICE puede avanzar en paralelo después de fijar las referencias. Las variantes de PCB se prueban en un mismo caso de fabricación y las de silicio en circuitos de referencia distintos. Cada entrega publica pruebas cruzadas, formatos, plataformas y límites. El tiempo de desarrollo se estima con el alcance técnico de cada piloto y sus mediciones.

## Estado verificado de la entrega

| Fase y entrega | Alcance comprobado | Para cerrar |
|---|---|---|
| Fases 5 y 6 · Entrega 4, cosimulación | AVR real y dos relojes RTL con GPIO y DC. Verilator fusionó cobertura de dos semillas y una aserción negativa hizo fallar la simulación. | Validación por familia, depuración por código fuente, cocotb/UVM y simulación transitoria acoplada. |
| Fase 7 · Entrega 5, ASIC verificable | Registro de referencia SG13G2 cerrado. El GDSII con relleno pasó los cuatro decks DRC, LVS y PEX. OpenSTA confirmó setup y hold en fast, típico y slow usando el SPEF de OpenROAD. | Para calificación de fabricación, repetir en otros bloques, usar modelos RC de esquina y anotar en STA el acoplamiento del relleno separado que se extrajo con KPEX. |
| Fase 8 · Entrega 6, fiabilidad ASIC | Rust calcula caída IR dinámica en una red R/C, autocalentamiento transitorio por tramo, límites de corriente SG13G2 a 105 °C y vida estimada por electromigración con parámetros de entrada. El pulso sobre la red VDD de KPEX coincidió con un solver disperso independiente. | Calibrar parámetros térmicos y de vida con referencias del proceso, caracterizar cargas reales, validar acoplamiento térmico del encapsulado y cubrir el resto de la fase de fiabilidad. |
