# SystemVerilog, cosimulación RTL y verificación ASIC

En **Tools** se abren proyectos JSON. Las rutas relativas se resuelven desde el archivo JSON. Los procesos usan carpetas de trabajo independientes y guardan sus archivos de salida allí. Ejecuta bancos de prueba y decks que conozcas.

## Banco de prueba SystemVerilog

Usa **Run SystemVerilog testbench…** y abre [testbench.json](../examples/rtl-cosimulation/testbench.json). El proyecto identifica el módulo `top` y la lista ordenada de `sources`. Opcionalmente admite directorios `includes`, argumentos `args` de VVP y `timeout` en segundos por proceso. Icarus compila en modo SystemVerilog y VVP informa fallos de compilación, `$fatal`, `$stop` y tiempo agotado. El visor abre los VCD generados directamente en la carpeta de salida. Para vectores de estímulo durante la simulación, usa rutas absolutas pasadas como plusargs a tu banco de prueba. [Opciones de Icarus](https://steveicarus.github.io/iverilog/usage/command_line_flags.html) · [Opciones de VVP](https://steveicarus.github.io/iverilog/usage/vvp_flags.html)

Instala `iverilog` y `vvp` o indica sus rutas con esas claves en el proyecto. Para cobertura y aserciones concurrentes, selecciona `"backend": "verilator"` y abre [coverage.json](../examples/rtl-cosimulation/coverage.json). `seeds` ejecuta cada semilla en una carpeta diferente. Verilator instrumenta cobertura y habilita su subconjunto de SVA. NODALAB conserva los datos por ejecución, fusiona los resultados a LCOV (`coverage.info`) y reporta cada fallo. Icarus conserva la lógica de cuatro estados y ejecuta aserciones inmediatas. Pendientes cocotb, UVM y las construcciones SVA fuera del subconjunto de Verilator. [Cobertura de Verilator](https://verilator.org/guide/latest/exe_verilator_coverage.html)

## Cosimulación RTL

Abre [register.csin](../examples/rtl-cosimulation/register.csin) y, desde **RTL schematic co-simulation…**, selecciona [schematic-rtl.json](../examples/rtl-cosimulation/schematic-rtl.json). Cambia el estado lógico `DIN` y pulsa **Advance one clock cycle**. `DOUT` muestra el dato capturado por el registro. La sesión conserva estado, así que puedes cambiar el estímulo entre avances sin reiniciar el módulo.

El puente de Rust resuelve DC, toma las entradas por umbral y avanza el reloj del módulo. Vuelve a resolver DC con sus salidas después de las asignaciones no bloqueantes. Cada salida 0/1 maneja la red con 1 Ω de impedancia y el nivel alto configurado. Las salidas X/Z se conservan en los resultados digitales y liberan el driver analógico. Una entrada sin voltaje conocido llega a RTL como X. `nets` va del bit menos significativo al más significativo. El reloj de la sesión se define con `clock` y `half_period_ns`. El periodo completo es dos veces el semiperiodo, con una muestra 1 ps después de cada flanco de bajada.

[multi-clock.json](../examples/rtl-cosimulation/multi-clock.json) configura varios puertos de reloj con `half_period_ps` y un primer flanco opcional `first_edge_ps`. Rust agrupa flancos simultáneos y resuelve las redes DC en cada evento. Con `"firmware": "MCU1"` también se avanza el Intel HEX de esa placa AVR desde el mismo diálogo. Los flancos anteriores al fin de la instrucción ven los GPIO previos. Si el flanco coincide con el fin de la instrucción, se aplica primero la salida AVR. Se conserva el cálculo DC y el paso AVR por instrucción. Quedan la dinámica analógica dentro de un paso, el estado de CPU dentro de cada instrucción y el soporte de otras familias.

## Verificación ASIC con IHP SG13G2

Usa **Run ASIC verification…** con KLayout de consola y un checkout de [IHP Open PDK](https://github.com/IHP-GmbH/IHP-Open-PDK). Para PEX se requiere también KPEX con el subcomando `extract`. Rust comprueba que el checkout y los decks de KLayout coincidan con el commit de `revision`. La extracción usa los coeficientes de SG13G2 de la instalación de KPEX.

```json
{
  "pdk": "/ruta/IHP-Open-PDK/ihp-sg13g2",
  "revision": "COMMIT_COMPLETO_DE_40_CARACTERES",
  "layout": "layout.gds",
  "schematic": "layout.cdl",
  "top": "my_cell",
  "stage": "all",
  "drc": "full"
}
```

Puedes indicar explícitamente los ejecutables `klayout` y `kpex`. El campo `stage` admite `drc`, `lvs`, `pex` o `all`. El modo `full` ejecuta los decks base, máximo, densidad y antena. El modo `core` ejecuta el base. Los marcadores `.lyrdb` y la comparación `.lvsdb` se abren en KLayout. La extracción 2.5D con `RC` escribe `parasitics.spice`. En la etapa `pex` puedes indicar `pex_lvsdb` con una base generada por el deck de extracción de KPEX. Esa opción permite calcular R/C sin volver a abrir el GDS ni ejecutar KLayout. `flow.json` registra el PDK, la celda, la versión de KLayout y el resultado de cada etapa.

El flujo verifica un layout existente. La cobertura de los decks y el cierre de fabricación se documentan por separado en la [ruta de NODALAB](eda-roadmap.md). [Modo por lotes de KLayout](https://www.klayout.de/command_args.html) · [Extracción con KPEX](https://iic-jku.github.io/kpex-website/doc/doc.html)

Para automatizar los trabajos, ejecuta `python -m nodalab.engine.native_eda_jobs testbench testbench.json resultados` o usa `asic`, `synthesis`, `physical` o `power` con el proyecto correspondiente. El comando devuelve 1 si falla una comprobación o existe una infracción de DRC, y 2 si falla la configuración.

### Validación del piloto SG13G2

En macOS, el deck base aceptó una traza Metal1 de 1 µm y marcó una infracción al reducirla a 0,02 µm. El inversor de referencia `sg13g2_inv_1` pasó el LVS estricto. Al duplicar el ancho del NMOS en el esquemático, el LVS indicó una discrepancia. En el inversor aislado, los decks base, máximo y antena reportaron cero infracciones. Densidad reportó nueve marcadores. KPEX extrajo 25 resistencias y 57 capacitancias a partir del GDS. El meandro de referencia de Metal1 también se importó como subcircuito SPICE y, con una carga de 100 Ω y una entrada de 1 V, el resultado DC fue 0,708646 V, acorde con la resistencia extraída de 41,114 Ω. [PDK IHP SG13G2](https://github.com/IHP-GmbH/IHP-Open-PDK/tree/e73adb4045731ddec21634146d536380057f6a26/ihp-sg13g2)


## Síntesis y flujo físico

**Run RTL synthesis…** usa Yosys para mapear `top` y `sources` contra una `liberty` explícita. Guarda `mapped.v`, estadísticas de celdas y el registro del trabajo. El registro RTL del ejemplo se verificó en 12 flancos contra la netlist mapeada con la biblioteca IHP SG13G2 a 1,20 V y 25 °C. [Mapeo tecnológico en Yosys](https://yosyshq.readthedocs.io/projects/yosys/en/latest/using_yosys/synthesis/techmap_synth.html)

**Run ASIC placement and routing…** llama al objetivo `finish` de un OpenROAD Flow Scripts configurado. Especifica el checkout en `orfs`, el SHA completo en `revision`, la ruta `design_config`, el nombre de plataforma en `platform` y `DESIGN_NICKNAME` en `design`. Puedes elegir `make` explícitamente. El proyecto guarda el resultado en una carpeta nueva y recoge DEF, GDSII, Verilog, SPEF y métricas cuando el backend los escribe. [Configuración inicial para SG13G2](../examples/asic/register/config.mk) · [OpenROAD Flow Scripts](https://openroad-flow-scripts.readthedocs.io/en/latest/)

## Caída IR estática

**Analyze power-grid reliability…** resuelve un grafo resistivo en Rust a partir del voltaje de alimentación `supply_v`, los pads de tensión fija `pads`, las corrientes de carga en amperios `loads_a` y las resistencias de `segments`. Cada tramo puede indicar `area_um2` y un límite de densidad `max_a_per_cm2`. El informe lista caídas por nodo, corrientes por tramo y excesos de los límites proporcionados. También puedes dar `extracted_spice` y `subcircuit` para leer resistencias de un subcircuito plano de R/C de KPEX. El netlist extraído proporciona resistencias, mientras que límites y secciones físicas se suministran con la lista de tramos. [Ejemplo de red estática](../examples/asic/power-grid.json)

El meandro Metal1 extraído también se simuló en transitorio con 100 fF de carga. La constante de tiempo medida fue 4,1829 ps frente a 4,1879 ps calculados con la resistencia y capacitancia extraídas.

### Validación del registro ruteado en macOS Apple Silicon

El ejemplo IHP SG13G2 usa 20 µm de margen entre el núcleo y el borde para alojar la red de alimentación, y activa relleno metálico. OpenROAD `d7da51f` y ORFS `122fe36e0a435d654791eea9ac736360b24ab3b3` generaron GDSII, DEF, Verilog y SPEF. El ruteador detallado registró cero infracciones. KLayout reabrió el GDSII, confirmó LVS con el CDL del registro y la biblioteca de celdas y encontró siete infracciones de densidad. Los decks base, máximo y antena registraron cero infracciones. OpenSTA anotó todos los drivers del SPEF y obtuvo holguras mínimas de 8,791 ns en setup y 1,0837 ns en hold a 1,20 V y 25 °C. La netlist poslayout coincidió con el RTL en 12 flancos. Icarus anotó los retardos SDF y avisó que no admite las comprobaciones `TIMINGCHECK`.

Para el piloto de fiabilidad se exportó la red VDD de PDNSim, con 2075 resistencias, las fuentes en los puntos de alimentación y las cargas en los pines de las celdas. Con esos datos, el solver Rust obtuvo 9,92689 µV de caída máxima, frente a 9,92648 µV de PDNSim. La comparación cubre caída estática en esa red y esa esquina.

### Cierre del registro de referencia SG13G2

El [ejemplo de acabado](../examples/asic/register/finish_fill.py) añade geometría de relleno en Activ, GatPoly y Metal1–5 al GDSII del registro de 100 × 100 µm. Pasa DRC base, máximo, antena y densidad con cero infracciones. LVS coincide con el CDL y la biblioteca de celdas. KPEX extrae 15 189 resistencias y 90 204 capacitancias del GDSII corregido. La verificación conserva los límites de densidad del deck de IHP. [Guía de relleno de IHP](https://ihp-open-pdk-docs.readthedocs.io/en/latest/finishing/filler.html)

El [script de esquinas](../examples/asic/register/check_corner.tcl) recibe `PHYS` con el directorio de OpenROAD que contiene ODB, SDC y SPEF finales, y `CORNER_LIB` con una Liberty del PDK. Usa el SPEF de OpenROAD para las tres esquinas de celdas. KPEX se ejecutó de forma independiente sobre el GDSII acabado. Para calificación de fabricación queda integrar en STA ese acoplamiento de relleno y la extracción RC de esquina.

| Esquina de celdas | Setup (ns) | Hold (ns) |
|---|---:|---:|
| Fast, 1,32 V, −40 °C | +8,859 | +1,056 |
| Típico, 1,20 V, 25 °C | +8,791 | +1,084 |
| Slow, 1,08 V, 125 °C | +8,671 | +1,128 |

### Caída IR dinámica, corrientes y temperatura

El trabajo de fiabilidad admite un bloque opcional `transient`. `step_s` fija el paso. Cada entrada de `frames` mantiene sus `loads_a` absolutas durante `steps` pasos. Una carga omitida vale cero en ese tramo. El circuito eléctrico parte de la solución DC de `loads_a` del nivel superior. `probes` recoge las caídas por muestra y `capacitors` añade capacitores entre nodos o respecto a `0`. Con un subcircuito R/C plano `extracted_spice`, la simulación también lee las capacitancias extraídas. En la red VDD del registro se mantuvieron quietas las redes externas al calcular el efecto de su acoplamiento. Un pulso de 100 µA produjo 0,538 mV de caída máxima. La comparación con SciPy utilizó el mismo paso de 1 ps.

Un tramo puede declarar `sg13g2` con `layer` y, para metal, `width_um`. En vías y contactos cada tramo representa un corte. El informe contrasta la corriente con los límites publicados por IHP para 11 años a 105 °C y marca una temperatura por encima de esa referencia. Los segmentos sin geometría quedan sin calificación de proceso. [Especificaciones de proceso de IHP](https://ihp-open-pdk-docs.readthedocs.io/en/latest/process_specs/02_process_control_params.html#maximum-current-densities)

`thermal` define un modelo RC independiente por tramo con `resistance_k_per_w` y `capacitance_j_per_k`. Parte a `ambient_k` y responde al calor Joule. La temperatura alimenta la estimación de electromigración por Black con los parámetros de referencia suministrados por el usuario. El modelo usa la resistencia eléctrica fija, supone una forma de onda repetida al extrapolar vida y requiere calibración para cada proceso y encapsulado. [Ejemplo con parámetros ilustrativos](../examples/asic/power-reliability.json)
