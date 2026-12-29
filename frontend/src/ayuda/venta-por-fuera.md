# Venta por fuera

Área: CRM
Ruta: CRM → Venta por fuera
Permiso: Pedile a un administrador permiso para cargar ventas por fuera. Facturar y hacer notas de crédito es otro permiso. Mientras está en pruebas los tienen solo los administradores.

## Para qué sirve

Sirve para cargar una venta por fuera con su cliente, su vendedor, sus productos y sus precios, y facturarla.

**Está en pruebas:** las facturas salen de la homologación de ARCA y dicen **PRUEBA**: no tienen validez fiscal. No se descuenta stock. Las ventas de verdad se siguen cargando como hasta ahora: no factures acá una venta real.

## Cómo se usa

Tocá **Nueva venta** y:

1. En **Cliente**, buscá por nombre, CUIT o DNI, dirección o número de cliente, y elegilo. Si no existe y tenés permiso, tocá **Crear cliente**: se abre la misma ventana que en Clientes y al terminar queda elegido.
2. Elegí el **Vendedor**. Si tu usuario tiene un vendedor propio, ya viene puesto.
3. En **Productos**, buscá por código o descripción y elegí el producto para agregarlo.
4. En cada producto poné la **Cantidad** y el **precio**. Los botones **Gremio** y **Sugerido** ponen el precio que muestra Tienda hoy; también podés escribirlo, con hasta dos decimales. Ningún precio viene puesto.
5. Revisá el **Neto**, el **IVA** y el **Total**, y tocá **Guardar borrador**.

## Productos de prueba

Sirven para practicar una venta completa sin tocar un producto de verdad ni su stock. Los ve y los usa solo quien tiene ese permiso; por ahora, los administradores.

- Buscá **prueba** en **Productos**, o pistoleá su EAN. Dicen **Producto de prueba** en la búsqueda y en la venta.
- Hay con serie, sin serie, con IVA 10,5 % y una PC armada con partes. El botón **Gremio** pone su precio; no tienen **Sugerido**.
- No se mezclan con productos de verdad en la misma venta. El envío sí se puede agregar.
- Nunca salen en una factura de verdad: solo en las de prueba.

## Con IVA, sin IVA o por markup

Arriba de los productos elegís cómo cargar los precios: **Con IVA**, **Sin IVA** o **Markup %**. La pantalla abre en **Con IVA** y recuerda lo último que elegiste. Cambiar de forma no cambia el precio: debajo de cada campo se ven los otros valores.

Lo que escribís manda: $ 1.000 con IVA por 10 unidades da un total de $ 10.000,00 justos, acá y en la factura.

El **markup** es el mismo de las ventas por fuera: el precio sin IVA contra el Costo D. Lo ven y lo usan solo quienes tienen permiso para ver markups. Si el producto no tiene costo no se puede usar. Si el precio queda por debajo del costo, te avisa, pero te deja guardar. Una vez guardada la venta, el precio no cambia aunque después cambie el costo.

## Precio o markup de todo el pedido

Junto a los totales podés escribir el **total del pedido** (con o sin IVA) o su **markup** y tocar **Aplicar al pedido**:

- El **total** se reparte entre las líneas en proporción a lo que vale cada una. El pedido queda exactamente en lo que escribiste; si sobra algún centavo, va a la línea más grande. Si alguna línea todavía no tiene precio: quien ve los markups parte del mismo markup sobre el costo en todas; el resto parte del precio Gremio de hoy en las que faltan. Si alguna tampoco tiene Gremio, te dice cuál, para que le pongas un precio primero.
- El **markup** pone el mismo en todas las líneas. Las que no tienen costo no se tocan, y te dice cuáles son.
- El **candado** de una línea la deja fija: el precio del pedido no la cambia y se ajusta el resto.
- **Deshacer** vuelve atrás lo último que aplicaste, mientras no guardes. Si después corregís una línea, los totales se recalculan, pero no se vuelve a repartir.

## Facturar

Al abrir una venta guardada aparece la caja **Factura** (al costado en la computadora, debajo de la venta en el celular):

1. Revisá el cliente, su documento, su condición de IVA y el total. Si algo impide facturar, ahí dice qué es.
2. Tocá **Facturar (prueba)** y confirmá. Desde ese momento la venta no se puede cambiar.
3. Esperá el **CAE**, el número con el que ARCA aprueba la factura. Podés salir de la página: sigue igual.
4. Cuando está **Emitida** se ven el número, la fecha, el CAE y su vencimiento, y **Ver PDF**.

- **Emitida:** aparece sola en **Reportes → Operaciones por Fuera** y en Métricas, con el costo del envío. No hay que cargarla en otro lado. Las de prueba no aparecen.
- **Rechazada:** dice el motivo que dio ARCA u Odoo. Tocá **Corregir la venta** para que vuelva a ser un borrador, o **Facturar de nuevo** si no había nada que corregir en la venta.
- **Sin respuesta:** todavía no se sabe si se emitió. Se sigue preguntando sola; si hace falta, le avisa a un administrador. **No la factures en otro lado**, porque podría quedar dos veces.
- **La revisa un administrador:** quien administra Odoo tiene ahí dos botones. **Preguntar de nuevo** le vuelve a preguntar a Odoo en el momento. **Cerrar sin factura** pide una nota con lo que se encontró y la cierra también en Odoo, para que no se pueda emitir más; después la venta se puede facturar otra vez. Si en Odoo ya estaba emitida, la muestra como emitida en lugar de cerrarla. Si Odoo la está mandando en ese momento, no la cierra: esperá unos minutos. Si puede haberse emitido, tampoco: **avisale a Sistemas**, con el número de la venta y lo que encontraste en ARCA. Ellos lo resuelven en Odoo y, cuando te confirmen que no se emitió (o que se anuló), la cerrás. Si te dicen que se emitió, tocá **Preguntar de nuevo** y queda como **Emitida**, con su número y su PDF. En una nota de crédito el botón dice **Cerrar sin nota de crédito**. **Cerrala solo si ya se comprobó en ARCA que no se emitió, o que se anuló allá.**
- **Apareció emitida:** si una factura rechazada o cerrada termina emitida, pasa sola a **Emitida**, queda en el historial y le llega un aviso a quien la pidió y a los administradores. Revisá que la venta siga siendo la misma; si no va, hacé la nota de crédito.
- **Nota de crédito:** anula la factura completa y pide el motivo. Después la caja dice **Esta venta quedó sin factura** y hay que elegir cómo sigue:
  - **Corregir los datos y volver a facturar**, si la venta sigue y lo que estaba mal era el cliente, el CUIT, un producto o un precio. Vuelve a ser un borrador con el mismo número: corregila, guardala y tocá **Facturar**.
  - **Anular la venta**, si ya no hay venta.

## Pistolear antes de facturar

> Está apagado hasta que se decida usarlo. Mientras tanto esto no aparece y la venta se factura como siempre.

Al abrir una venta guardada, arriba de los productos dice cuántas unidades faltan y cuáles. **No se puede facturar hasta que estén todas**: la caja **Factura** dice qué falta de cada producto y, cuando está completa, **Lista para facturar**. Se puede dejar por la mitad y seguir después, y varias personas pueden pistolear la misma venta. El depósito también la puede pistolear, sin ver los precios, en **Operaciones → Seriar productos → Ventas**.

- **Lleva serie:** pistoleá la serie de cada caja. Una unidad va en una sola venta. Si nadie la cargó en Pricing, se le pregunta a GBP en el momento: entra solo si está libre, es de ese producto y está en un depósito de venta. Si no, dice por qué.
- **No lleva serie:** pistoleá el EAN de una y, si hay más iguales, escribí cuántas quedan y tocá **Sumar iguales**.
- **PC o combo:** se pistolea cada parte. Si ya está armado en **Prearmado**, pistoleá su código (PRE-2026-7) y entran todas las partes juntas. Una unidad que está en un prearmado no se vende suelta.
- **GBP no contestó:** no se sabe si la unidad está libre y no se suma nada. Probá de nuevo en un minuto.
- **La caja no tiene EAN:** tocá **No tiene EAN**, elegí el producto y contá. Queda anotado quién lo hizo a mano.
- **Te equivocaste:** la cruz saca una serie, o vuelve a cero lo contado de ese producto.
- **Cambiaste la venta después de pistolear:** guardala. Si ahora lleva menos, te dice qué sobra: sacalo con la cruz.
- **Anulás la venta:** sus unidades quedan libres para otra, salvo que el envío ya haya salido.

Una vez facturada, sus unidades no se cambian. **La nota de crédito no las libera:** si el cliente devuelve una, se puede vender de nuevo cuando el depósito la pistolea en **Control Depósito** y RMA la marcó apta para la venta (Nuevo, Sí pero con detalles, Outlet o Full). En la venta queda como **devuelta**. Si la unidad es de GBP, también tiene que volver en GBP.

## Envío

Si está habilitado, al abrir una venta guardada aparece la caja **Envío**, debajo de **Factura**. El envío se puede cargar **antes de facturar**. Mientras la página está en pruebas, viene apagado: los envíos son de verdad y los vería Preparación.

1. Tocá **Cargar envío**. Se abre la misma ventana que en **Preparación → Pedidos Pendientes**, con el nombre, el teléfono y la dirección del cliente ya puestos.
2. Revisá la dirección, elegí la **Logística** y, si va al interior, el **Transporte**. Tocá **Crear envío**. Si esa logística no hace la zona del destino, la app te avisa: tocá **Asignar igual** para cargarlo así o **Elegir otra** para cambiarla.
3. El envío queda en **Preparación → Envíos Flex**, como cualquier otro. Desde la caja, tocá su número para verlo ahí o **Imprimir etiqueta** para imprimir una por bulto: sale con los productos de la venta.

### Lo que se le cobra al cliente

Al cargar el envío, la venta suma sola una línea **Gastos de envío**, con el precio de la tabla según la **zona** y el **tamaño**. La zona sale del código postal; con **Transporte**, sale de la dirección del transporte, porque solo se cobra el viaje hasta ahí. El tamaño sale de las medidas de todos los productos de la venta. La tabla está en **Config Operaciones → Precios Envío**.

- **Bonificar:** un toque en la línea, y **Guardar borrador**. No se le cobra, y queda anotado quién lo bonificó, cuándo y cuánto valía. En la factura sale con su precio y 100 % de descuento. **Volver a cobrar** lo deshace.
- **Otro precio:** escribilo en la línea. Queda ese aunque cambie la dirección, y al lado aparece **Usar el de la tabla** para volver.
- **Si cambian la dirección, el transporte o los productos**, el precio de la tabla se calcula de nuevo. Si la dirección o el transporte se cambian en Envíos Flex, el precio se actualiza recién cuando abrís la venta y la guardás: hacelo antes de facturar. Si cambia la tabla, las ventas ya cargadas no se mueven.
- **Si falta algo** (el código postal no tiene zona, un producto no tiene medidas o no hay un precio cargado), la ventana lo pide. Nunca se cobra $ 0 sin que alguien lo decida.
- **Un segundo envío** no se cobra solo: marcá **Cobrarle también este envío al cliente** en la ventana, o tocá **Cobrar este envío** en la caja. Corregir un envío que no se cobra no cambia lo que paga el cliente, tampoco si el primero se canceló.
- **Si el envío se cancela o se borra**, acá o en Envíos Flex, la línea se va sola mientras la venta no esté facturada.
- **Con la venta ya facturada**, el envío se carga igual, la factura no cambia y la caja dice **No se le cobra**.
- **El precio del pedido** no toca el envío: la diferencia la toman los productos.

### Después de cargarlo

- **Corregir:** se puede hasta que se pistolea o sale. Después, se corrige en Envíos Flex.
- **Cargar otro envío:** solo si la venta sale en dos envíos. Los dos se pagan.
- **Si cambia el cliente de la venta**, el envío no cambia solo: la caja avisa a nombre de quién quedó. Si va a otro lado, tocá **Corregir**. Si está bien, tocá **Corregir** y **Guardar** sin cambiar nada, y el aviso se va.
- **La nota de crédito no toca el envío.** Al volver a facturar, la venta sigue con el mismo.
- **Costo y markup:** quien puede ver costos de envíos ve cuánto cobra el transporte y de dónde sale: **Envío real**, **Envío estimado** o **Envío sin costo**. Quien además ve markups tiene el **Markup con el envío**: cuenta siempre ese costo, lo pague el cliente o lo paguemos nosotros. Los precios se siguen poniendo con el markup de los productos.

En Envíos Flex, el envío de una venta dice **Sin facturar** hasta que la venta tiene su factura emitida.

## Anular una venta

Tocá **Anular la venta** (al lado de **Guardar borrador**, o en la caja **Factura** después de una nota de crédito) y escribí el motivo. No se puede deshacer.

- Si la venta está facturada, primero hay que hacer la nota de crédito.
- Si tiene un envío que todavía no se pistoleó ni salió, también se cancela: Preparación deja de verlo y no lo puede pistolear. Si ya se pistoleó o salió, **no se cancela solo**: la caja **Envío** lo dice, y hay que avisarle a Preparación. Los bultos que faltaban pistolear ya no se pueden pistolear.

## La lista de ventas

La página se abre en la lista de las ventas cargadas, de la más nueva a la más vieja: número, fecha, cliente, vendedor, factura, envío y total. Tocá una para abrirla, o **Nueva venta** para cargar otra. Un borrador se puede corregir; una ya facturada se ve como quedó.

- **Un filtro por estado**, cada uno con su cantidad. Cada venta está en uno solo:
  - **Borradores:** todavía no se mandaron a facturar.
  - **Enviando**, **Sin respuesta** y **En revisión:** la factura va en camino, no hubo respuesta todavía o la revisa un administrador.
  - **Rechazadas** y **Cerradas sin emitir:** la factura no salió. Siguen ahí mientras las corregís, hasta que las mandás de nuevo.
  - **Facturadas:** tienen su factura emitida.
  - **Con nota de crédito:** quedaron sin factura. Hay que volver a facturarlas o anularlas.
  - **Anuladas:** ya no hay venta.
- **Buscar:** por nombre del cliente, CUIT o DNI, número de venta o número de factura.
- **Fecha** y **Vendedor:** en el celular están en **Filtros**. La fecha es la del día en que se cargó.
- **Sin envío:** solo las que no tienen un envío en curso. Se combina con los otros filtros. Aparece cuando la carga de envíos está habilitada.

**Volver a la lista**, arriba de la venta, te deja donde estabas, con los mismos filtros. Si tenés cambios sin guardar, primero te pregunta si querés descartarlos.

Quien tiene un vendedor propio y no puede asignar otros ve solo sus ventas.

## Mensajes e historial

Al abrir una venta guardada aparece su chat, con lo más nuevo arriba. **Es interno: no le llega al cliente ni se manda por mail.** Lo ve quien puede ver la venta. Cuando la venta tiene su factura, los mensajes se copian solos a esa factura en Odoo como notas internas. El historial automático no se copia.

- **Escribir:** poné el mensaje y tocá **Enviar** (o Ctrl + Enter).
- **Mencionar a alguien:** escribí **@** y elegí su nombre. Le llega un aviso a la campana que abre esa venta. Se ofrecen solo personas que pueden ver la venta y tienen la campana de notificaciones.
- **Adjuntar:** PDF, imágenes (JPG, PNG, WebP), Word o Excel, hasta 10 archivos y 14 MB en total por mensaje.
- **Editar o eliminar:** solo tus mensajes. Queda la marca **editado** o **Mensaje eliminado**; al eliminarlo se borran también sus archivos. El aviso que ya le llegó a alguien por una mención no se borra.
- **Historial:** se escribe solo y nadie lo puede cambiar. Dice quién creó, corrigió, confirmó o anuló la venta y qué pasó con su envío, y en cada corrección el valor anterior y el nuevo del cliente, el vendedor, los productos, las cantidades y los precios.

## Preguntas frecuentes

**¿Por qué un cliente guardado dice "Está inactivo"?** Porque lo desactivaron después de cargar la venta. Para volver a guardarla hay que elegir otro.

**¿Qué quiere decir "Pasando a Odoo…"?** Que ese cliente o producto todavía no estaba en Odoo y está pasando solo, porque lo elegiste. No hace falta esperar: seguí cargando la venta y guardala. Cuando termina, el aviso desaparece. Solo para facturar tiene que estar en Odoo.

**Dice "Todavía no está en Odoo".** Al lado está el motivo. La venta se guarda igual:

- **El pase a Odoo está apagado:** queda esperando y pasa solo cuando se encienda.
- **Odoo no contesta, o no lo aceptó:** se vuelve a intentar solo.
- **Ya hay un contacto con su documento:** alguien tiene que vincularlo en Odoo. Avisale a un administrador.
- **Al producto le falta un dato:** hay que corregirlo en GBP.
- **Es un producto de prueba:** todavía no se pasan a Odoo. La venta se guarda, pero para facturarla (prueba) hay que esperar a que se habiliten.

**¿Por qué no puedo elegir un cliente o un producto?** Debajo del nombre está el motivo: el cliente está inactivo o es nuestra propia empresa, o el IVA del producto no se puede facturar.

**Dice que los productos de prueba y los de verdad no van en la misma venta.** Quitá unos u otros. Si estabas practicando, dejá solo los de prueba.

**¿Por qué el botón Gremio o Sugerido está apagado?** Porque ese producto no tiene ese precio en Tienda. Escribí el precio a mano.

**Dice que no se puede llegar al total del pedido.** Pasa cuando todas las líneas están fijas o cuando a las demás no les quedaría importe. Soltá alguna con el candado.

**Dice que los importes cambiaron.** Cambió algo del producto mientras cargabas la venta, por ejemplo su costo o su IVA. Revisá los importes y volvé a guardar.

**Dice que alguien cambió la venta.** Otra persona la guardó mientras la tenías abierta y tus cambios no se guardaron. Volvé a abrirla desde la lista para ver cómo quedó.

**Dice "Guardá los cambios antes de facturar".** Se factura lo que está guardado. Tocá **Guardar borrador** y después **Facturar**.

**¿Por qué no puedo quitar la línea Gastos de envío?** Porque va con el envío. Si no se lo querés cobrar, tocá **Bonificar**. Si el envío no va, cancelalo en Envíos Flex y la línea se va sola.

**¿Por qué no aparece el botón Cargar envío?** Porque todavía no está habilitado, porque tu usuario no tiene ese permiso o porque la venta está anulada.

**¿Por qué no aparece el botón Facturar?** Porque tu usuario no tiene ese permiso, porque la venta ya tiene una factura emitida o en camino, o porque está anulada.

**¿Por qué dice "La revisa un administrador"?** Porque no se pudo saber si la factura se emitió y tiene que mirarlo una persona. Ya se le avisó.

**Dice que no tengo una clave de Odoo activa.** Cuando cada uno factura en Odoo a su nombre, hace falta tener la clave propia. No se guardó ni se mandó nada: pedile a sistemas que te la habilite.

**Una factura quedó sin respuesta porque quien la pidió ya no tiene clave de Odoo.** Alguien que pueda facturar y tenga clave abre la venta y toca **Preguntar de nuevo**: es la misma factura, sigue a su nombre y no se emite dos veces.

**Dice que la clave de Odoo de quien creó el cliente dejó de funcionar.** El cliente pasa solo a Odoo, a nombre de esa persona, cuando tenga una clave nueva. No hace falta cargarlo de nuevo.

**¿Por qué no puedo mencionar a una persona?** Porque no puede ver esa venta o no tiene permiso para ver las notificaciones.
