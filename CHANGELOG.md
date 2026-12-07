# Registro de cambios

## Sin publicar

- **Zeus.** Nuevo nombre e icono de la aplicación. Se conservan los formatos .csin y .kpcb.

- **Iconos de la interfaz.** Los controles conservan sus símbolos como trazos monocromos, con el mismo aspecto en Kubuntu independientemente de la fuente de emojis instalada.

- **Moon.** Nuevo nombre para el simulador, con el logo de luna llena en Windows, Linux y la documentación. Los archivos de proyecto siguen usando las extensiones .csin y .kpcb.

- **Icono de macOS.** Luna llena ilustrada, rótulo geométrico y acabado de vidrio violeta. El paquete de la app incluye el icono Liquid Glass nativo por capas al compilar con Xcode. El instalador conserva la versión estática.

- **Modo táctil.** Vista → Modo táctil muestra una barra inferior con controles grandes y permite plegar el inspector. En el esquemático y la PCB, un toque selecciona y dos dedos desplazan o amplían el lienzo. La barra da acceso a cableado, ruteo y colocación de vías sin teclado.

- **Biblioteca analógica.** Se incorporaron LM741, TL081, LM321, 2N3904, 2N3906, MMBT3904, MMBT3906 y 2N7002 en **Semiconductores**. El simulador usa modelos nominales de ganancia, saturación y conmutación.
- **Sensores.** La categoría **Sensores** incluye PT100 de dos hilos, LM35 y TMP36, con temperatura editable en °C. El PT100 aplica la curva nominal IEC 60751. El LM35 modela el circuito con alimentación simple. Los encapsulados SMD del TMP36 asignan el pin de apagado a la red de alimentación.
- **Huellas PCB.** Los componentes nuevos asignan cada terminal a su pad físico en DIP-8, SOIC-8, TO-92 y SOT-23, según el modelo. El cambio de huella conserva las redes aunque cambien los números de pad.
- **Simulación PNP.** Se corrigió el signo en el modelo de corriente de los transistores PNP.

- **Autoroute PCB.** Las conexiones con espacio libre usan una recta o un giro de 45°, con preferencia por la capa activa cuando ambos pads la admiten.
- **Editor PCB.** Barra compacta con selección, ruteo, capa y ancho de pista. El menú **Placa** reúne las demás acciones. **Vista** permite ajustar el paso de cuadrícula y las unidades por separado.
- **Conexiones pendientes.** El contador abre una lista por red y par de pads. Seleccionar una entrada centra ambos extremos y destaca la red. El inspector muestra el resumen de la placa cuando no hay selección y las redes de los pads al elegir una huella.
- **Deshacer y rehacer.** El historial del esquemático conserva la apariencia y los pines de los subcircuitos, las huellas, el estado de los interruptores y las posiciones exactas. Seleccionar un objeto o intentar un ruteo fallido conserva la opción de rehacer.
- **Subcircuitos.** Se puede guardar una selección como bloque reutilizable. Las redes compartidas se convierten en pines y las etiquetas de red permiten definir su nombre y dirección.
- **Archivos de proyecto.** Guardar como crea una PCB independiente. Si un archivo inválido falla al abrirse, el proyecto activo sigue disponible.
