# ALU serie de 8 bits en NODALAB

Fuente de dgarciag44, [revisión f16b721](https://github.com/dgarciag44/ttihp-verilog-ALU/tree/f16b721dd9a04deb83a1848d20bc76e64e359baa), Apache 2.0. Los cuatro Verilog de original permanecen intactos. corrected modifica el acarreo de grupo de cla4.v. physical añade al módulo superior nueve diodos de antena para conservar los puertos sin uso en la comparación física. Los cambios son locales.

## Cómo repetir la prueba

1. En Silicio, ejecuta como bancos SystemVerilog original-core.json y corrected-core.json. El primero debe fallar. Los proyectos original-serial.json y corrected-serial.json prueban la interfaz serie. Se necesita Icarus Verilog.
2. En esta carpeta ejecuta `yosys prove.ys` para comprobar por SAT la salida y las banderas combinacionales del núcleo corregido. La referencia conserva Overflow solo en suma y devuelve cero en los códigos 6 y 7. La resta usa Carry como ausencia de préstamo.
3. En colocación y ruteo abre ppa.json para comparar cuatro perfiles, physical.json para implementar el diseño IHP con las protecciones o sky130hd.json para el segundo proceso. Los JSON usan la instalación local de ORFS en ~/.nodalab/eda y el lanzador ~/.nodalab/bin/nodalab-orfs-make. Se requiere la revisión indicada en los proyectos y las plataformas correspondientes, incluido sky130hs/rcx_patterns.rules para sky130hd. Revisa los Makefiles antes de ejecutarlos.
4. Para IHP, asigna PHYS al directorio de resultados ihp-sg13g2/alu/base y PL al de la plataforma. Con el Python de KLayout ejecuta `python finish.py "$PHYS/6_final.gds" alu.gds` en una carpeta sin ese archivo de salida. El ajuste está limitado a este diseño. Ejecuta `openroad -exit reference.tcl` con PHYS y PL exportadas y concatena physical.cdl con "$PL/cdl/sg13g2_stdcell.cdl" en physical-ref.cdl. Repite DRC y LVS con ambos archivos nuevos.
5. Para medir cada modo ejecuta `MODE=data CORNER_LIB="$PL/lib/sg13g2_stdcell_typ_1p20V_25C.lib" openroad -exit corners.tcl` con PHYS exportada. Repite con flags y shift y las bibliotecas fast_1p32V_m40C y slow_1p08V_125C. Se usa el mismo SPEF nominal para las tres esquinas.

## Alcance

El ruteo interactivo procesa primero las celdas hijas si se activa «Incluir celdas referenciadas». Las etiquetas de cada celda tienen ámbito local. Para conectar instancias hay que etiquetar el metal de sus terminales en la celda padre. Cada definición compartida se modifica una sola vez. Los reintentos priorizan la red bloqueada, con hasta cuatro reordenamientos dentro del presupuesto de búsqueda. Límite por celda analizada de 3000 conductores expandidos y 256 terminales. Este ruteador es distinto del flujo digital ORFS, cuyo ruteo final es plano.

El selector Rust descarta perfiles sin resultados completos, con infracciones de ruteo o márgenes negativos. Minimiza área/área mínima + potencia/potencia mínima − margen de preparación/período. La estimación de potencia depende de la actividad asumida. El período de normalización en el JSON debe coincidir con el SDC.
