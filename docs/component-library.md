# Biblioteca de componentes de NODALAB

## Comparación de cobertura

| Referencia | Qué aporta | Estado en NODALAB |
| --- | --- | --- |
| [LTspice](https://www.analog.com/en/resources/design-tools-and-calculators/LTspice-simulator.html) | Componentes con número de parte y modelos de fabricante para análisis analógico | Catálogo propio de semiconductores y sensores con modelos nominales. Faltan comparadores analógicos, referencias y reguladores modelados por número de parte. |
| [Qucs-S](https://qucs-s-help.readthedocs.io/en/latest/overview/interface-overview.html) y [ngspice](https://ngspice.sourceforge.io/modelparams.html) | Modelos SPICE externos y componentes seleccionados según el motor compatible | Intercambio básico de netlists. NODALAB reconoce los diodos de esta biblioteca por nombre. La carga de modelos externos y subcircuitos SPICE sigue pendiente. |
| [CircuitJS](https://www.falstad.com/circuit/about.html) | Modelos de Zener, termistor, fotoresistor y motor DC | Zener y termistores incorporados. Sensores ópticos y motores siguen pendientes. |

## Modelos añadidos

| Componentes | Huella PCB | Referencia de parámetros y patillaje |
| --- | --- | --- |
| 1N4148 | DO-35 axial | [Vishay 1N4148](https://www.vishay.com/docs/81857/1n4148.pdf) |
| 1N4007 | DO-41 axial | [Vishay 1N4001–1N4007](https://www.vishay.com/docs/88503/1n4001.pdf) |
| BAT54 | SOT-23, pin 2 sin conexión | [Nexperia BAT54](https://assets.nexperia.com/documents/data-sheet/BAT54.pdf) |
| SS14 | SMA / DO-214AC | [Vishay SS14](https://www.vishay.com/docs/88746/ss12.pdf) |
| 1N4728A, 1N4733A, 1N4736A, 1N4742A | DO-41 axial | [onsemi, valores al punto de prueba](https://www.onsemi.com/pdf/datasheet/1n4736at-d.pdf), [Vishay, encapsulado](https://www.vishay.com/docs/85816/1n4728a.pdf) |
| NTCLE100E3103JB0 y NTCLE100E3104JB0 | Radial de 2,54 mm | [Vishay NTCLE100E3](https://www.vishay.com/docs/29049/ntcle100.pdf) |
| BC547B y BC557B | TO-92 | [onsemi NPN](https://www.onsemi.com/download/data-sheet/pdf/bc550-d.pdf), [onsemi PNP](https://www.onsemi.com/pdf/datasheet/bc556b-d.pdf) |
| BC847B y BC857B | SOT-23 | [Nexperia NPN](https://assets.nexperia.com/documents/data-sheet/BC847X_SER.pdf), [Nexperia PNP](https://www.nexperia.com/products/bipolar-transistors/general-purpose-and-low-vcesat-bipolar-transistors/single-bipolar-transistors/single-bipolar-transistors-100-v/serie/bc856-bc857-bc858) |

Los diodos usan ajustes nominales de conducción directa con resistencia serie. Los cuatro Zener también aproximan la ruptura inversa con la tensión, corriente y resistencia dinámica del punto de prueba. Los modelos omiten capacitancia de unión, recuperación inversa, variación con temperatura y límites de potencia. Para un Zener, la exportación SPICE aproxima el punto de prueba con `BV` e `IBV`, por lo que la curva completa puede diferir. [Modelo de diodo de ngspice](https://ngspice.sourceforge.io/docs/ngspice-manual.pdf)

Los NTC usan la ecuación beta con temperatura editable y condición de potencia de medición despreciable. Al exportar a SPICE, se representan por su resistencia a la temperatura configurada. Los BJT reutilizan el modelo de conducción existente con ganancia nominal de grupo B. La ganancia real y el comportamiento dinámico pueden variar con la corriente, la temperatura y el fabricante.
