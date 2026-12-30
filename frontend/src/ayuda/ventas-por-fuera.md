# Ventas por Fuera

Área: Reportes
Ruta: Reportes → Métricas (canal **Por fuera**), Reportes → Operaciones por Fuera y Reportes → Cargas de PDF
Permiso: Pedile a un administrador acceso a las métricas de ventas por fuera (ventas_fuera.ver_metricas_pdf; ver las de todos los vendedores pide ventas_fuera.ver_todos_vendedores (sin él, cada uno ve solo las de su vendedor de GBP); el costo pide ventas_fuera.ver_costo, el Total Gauss ventas_fuera.ver_ganancia y el markup ventas_fuera.ver_markup; subir los PDF y corregir líneas pide ventas_fuera.subir_pdf; cargar, cambiar o quitar un costo a mano pide además ventas.editar_costo y ventas_fuera.ver_costo). Los mismos permisos valen en el dashboard de ventas por fuera y su pestaña de rentabilidad: cada vendedor ve y corrige solo sus ventas, y la cifra que no podés ver aparece como \*\*\*. Quien ve solo sus ventas no ve en la rentabilidad los offsets de monto fijo, con límite o de grupo (son acuerdos sobre el volumen de toda la empresa); los offsets por unidad o por % del costo se calculan sobre sus propias ventas.

## Para qué sirve

Muestra las ventas hechas por fuera de Mercado Libre. Las ventas desde el **1 de octubre de 2026** pasan a salir de GBP cuando se activa la carga desde GBP: desde ese momento llegan solas, se actualizan cada 5 minutos y no hace falta subir nada. Hasta que se activa, y para las fechas anteriores, salen de los reportes PDF de GBP que se subieron. El cambio es de una sola vez: no hay un período en que las métricas queden vacías.

Las ventas de VENDEDOR TN (son de Tienda Nube) no son ventas por fuera y no se cuentan acá. Una factura de las series de Mercado Libre (129 a 132) que ya cuenta en las métricas de Mercado Libre tampoco; si Mercado Libre no la cuenta, es una venta por fuera y se cuenta acá. Ningún comprobante cuenta en dos canales.

Un comprobante es uno solo aunque aparezca con distinta empresa: se identifica por tipo, letra, punto de venta y número. El vendedor se muestra con su nombre de GBP, así que el mismo vendedor no aparece dos veces con nombres cortados distintos.

Las ventas por fuera se ven en la misma pantalla que las de Mercado Libre: **Métricas**, con el selector **Canal** en **Por fuera**. Ahí se ven las unidades, lo facturado, el Total Gauss y el markup por producto, con los mismos filtros, columnas y exportación que Métricas ML. Está explicado en la ayuda de **Métricas ML**.

## Cómo se usa

1. Entrá a **Reportes → Métricas** y elegí el canal **Por fuera** (si solo tenés acceso a ventas por fuera, ya abre ahí).
2. Elegí el período, la **Empresa** y el **Vendedor**.
3. Con **Costo por fuera** elegís el costo del markup y del Total Gauss: **Costo D** (Precio Costo × (1 + Costo D %), con el **Costo D %** vigente a la fecha del comprobante, que se carga con fecha en **Admin → Constantes Pricing**; si no hay otro cargado, 6,5%) o **Costo** (el Precio Costo sin el Costo D).
4. Las ventas desde el 1/10/2026 aparecen solas. **Subir PDF de ventas** (ver abajo) queda para fechas anteriores y para controlar.

Si tenés acceso a Métricas ML también podés pasar a **ML** o a **Todo** (las dos ventas sumadas, cada una con su regla). Si solo tenés acceso a ventas por fuera, la pantalla queda en **Por fuera**.

### De dónde sale el costo

El Precio Costo de cada línea sale del **costo SI** del producto en el día de la venta (el costo promedio que ya descuenta los sell in de cada factura de compra y el loyalty de la marca; si el producto todavía no tiene costo SI, el de la lista de costos del ERP). Si está en dólares, se pasa a pesos con el dólar de la app de ese día; si ese día no hay dólar cargado, la línea queda sin costo. El Costo D es ese Precio Costo × 1,065.

- Cuando cambia el costo SI de un producto (por ejemplo, entra una compra con fecha anterior), el Precio Costo de sus ventas desde esa fecha se recalcula solo. Las líneas con costo manual no se tocan.
- **Combos**: si el comprobante trae el combo y también **todos** sus componentes, el combo va con costo 0 y el costo lo llevan los componentes. Si trae el combo con solo algunos componentes, el combo se costea entero. Esa línea del combo (el PDF la trae en $0 arriba de sus componentes) tampoco cuenta como venta: no suma unidades en Métricas ni en los totales de Operaciones, ni entra en offsets, sell in o sell out, también en una nota de crédito. Sigue apareciendo dentro de su comprobante en Operaciones.

- El "Precio Costo" que trae el PDF ya no se usa como costo: ya venía con un recargo y, con el Costo D encima, el margen quedaba más bajo de lo real. Se guarda solo como referencia.
- Una línea sin producto, o con un producto sin costo, queda sin costo y fuera del markup, como en la pantalla anterior. Para darle costo, corregila (ver abajo).
- **Descuento pago tienda nube** (los ítems 3551, 3540 y 3551-10 de GBP) y **Descuento cupón tienda nube** no son productos: no tienen costo y lo que hacen es bajar el valor de la factura. Su línea se ve **sin costo**, su precio (negativo) resta en la venta y en el Total Gauss del comprobante, y no resta unidades.
- **Envío tienda nube** y **Gastos de Envío** cuestan lo que cobra el transporte por ese envío: el costo real (etiqueta Flex o cargo EnvioPack) o un estimado por envíos anteriores al mismo código postal, cordón o localidad. Ese costo va en una sola línea por comprobante (Envío tienda nube si están las dos) y **no lleva el 6,5% del Costo D**, porque no es mercadería. En la lista, la marca de envío del comprobante y, en el detalle, el tooltip del costo de esa línea dicen si es real, estimado, desconocido o cargado a mano. Si todavía no se sabe, la línea queda sin costo y no entra en el Total Gauss. Cuando aparece el costo real de un envío estimado, se actualiza al recalcular los costos de envío; si un día no se encuentra el costo, queda el que ya tenía. Un costo cargado a mano en cualquier línea de envío es el de todo el envío: no se toca, y las otras líneas de envío del comprobante quedan en 0.
- **Gastos de envío que no se cobraron**: si el comprobante no cobra envío pero la venta se mandó con un envío cargado a mano en Envíos Flex, su costo **real** se cuenta en una fila aparte, **Gastos de envío**, desde el 01/10/2026. Si el envío está cobrado en una línea escrita a mano con costo 0 o 1 peso, esa línea toma el costo real. Lo mismo pasa con un ítem de envío que quedó sin costo. Ver **El costo real del envío**, más abajo.

### Qué cambia en Por fuera

- Total Gauss = venta − costo: por fuera no hay comisión de Mercado Libre. Si la venta tuvo un envío nuestro, su costo real también se resta.
- El markup lo calculamos nosotros (venta / costo − 1). No se usan el Markup % ni el Profit % del PDF.
- Las notas de crédito restan unidades y plata.
- Las líneas sin producto (artículos manuales o códigos que no están en el catálogo) suman a la venta, pero no tienen marca, PM ni markup. Se ven con la etiqueta **Sin producto** y con la alerta **Sin producto**.
- El recargo del 4% de los cheques a 30 días no es venta: se guarda aparte por comprobante y no entra en el markup.
- No aparecen Tienda ML, Publicación, Publicidad, Costos TP ni Por tipo de envío, porque no existen fuera de Mercado Libre.

## Subir los PDF

**Subir PDF de ventas** (en Métricas y en **Cargas de PDF**) abre la carga. Hace falta el **Reporte de Ventas Detalladas** de GBP. El **Reporte de Ventas** (resumen) es opcional y sirve para controlar los totales. Los dos se exportan de GBP con "Con Impuestos: No". Los importes pueden venir con el formato 18,388.00 o con el de castellano 18.388,00: los dos se leen igual. Tienen que ser de la misma empresa y el mismo vendedor (o los dos de Todos). Las fechas del encabezado pueden ser distintas (por ejemplo, el detallado del 01/12 al 31/12 y el resumen del 01/12 al 05/12): alcanza con que los comprobantes de cada uno caigan dentro del rango del otro. Si no, la carga lo rechaza.

1. Elegí o arrastrá los archivos.
2. La pantalla lee el PDF y muestra los vendedores que encontró, con sus comprobantes y su monto. Tildá los que querés importar. Los vendedores de la lista de excluidos (por ejemplo, los que en realidad son ventas de Mercado Libre o de Tienda Nube) aparecen sin tildar.
3. Tocá **Importar**. Solo se guardan los vendedores tildados.

El último PDF manda: lo que ya estaba cargado de esa empresa, de esos vendedores y en ese rango de fechas se reemplaza por lo del PDF nuevo. Así, un comprobante anulado en GBP también desaparece. Se puede subir todos los días sin que nada se duplique.

Una vez activada la carga desde GBP, el PDF de esas fechas solo sirve de control: las métricas las toman de GBP. El PDF se guarda igual (no se borra) y se compara con GBP: el resultado de la carga muestra el **Control GBP de la carga**, con los comprobantes que **faltan** en el PDF (están en GBP), los que **sobran** (están en el PDF pero GBP no los cuenta, con el motivo: por ejemplo, vendedor excluido o borrado en GBP) y los que **difieren** (fecha, cliente, vendedor, líneas, unidades, neto o total; no cuenta como diferencia el redondeo ni el recargo de los cheques).

Si el encabezado del PDF dice otra empresa que la que ya tienen esas facturas, antes de importar aparece el aviso "Este PDF dice <empresa> pero sus facturas ya son de <empresa>" y elegís con qué empresa se guarda. Viene elegida la que ya tenían.

El resultado muestra la empresa, los vendedores, el rango, los comprobantes por tipo, las líneas y unidades, el total, qué se reemplazó, las líneas sin producto y el control con el resumen: si coinciden los comprobantes y los totales, y por qué no (por ejemplo, el recargo de los cheques). Si falta subir el resumen o la detallada de un vendedor y período, lo avisa.

## Operaciones por Fuera

**Operaciones por Fuera** (**Reportes → Operaciones por Fuera**) es la lista de las ventas cargadas desde los PDF, comprobante por comprobante, como la de **Ventas ML**. Pide el mismo permiso que ver las métricas por fuera (ventas_fuera.ver_metricas_pdf).

1. Elegí el período. Podés buscar por cliente, artículo, código o número de comprobante, y filtrar por **Empresa**, **Vendedor**, **Tipo** (Fc, Nc, Nd), **Sin producto**, **Revisar**, **Envío por confirmar** y **¿Refactura de ML?**.
2. Arriba ves los totales de lo filtrado: comprobantes, unidades, venta, costo, Total Gauss, markup, **Sell out**, **Total c/ SO**, **Markup c/ SO**, líneas sin producto y líneas a revisar. Con **Costo D / Costo** elegís qué costo usar, igual que en Métricas.
3. Cada fila es un comprobante, con sus marcas: **Nc**, **Cheque** (con el recargo financiero), cuántas líneas **sin producto** tiene y cuántas **a revisar**. Los pedidos de Tienda Nube suman dos marcas más:
   - el costo del envío: **Envío real** (etiqueta Flex o cargo EnvioPack), **Envío estimado** (por envíos anteriores al mismo código postal, cordón o localidad), **Envío sin costo** (todavía no se sabe cuánto cobra el transporte), **Envío a recalcular** (el costo guardado ya no es el actual) o **Envío manual** (alguien cargó el costo a mano y es el de todo el envío). Con el mouse encima dice de dónde sale;
   - **Cupón**, con lo que descontó el cupón de Tienda Nube. Ya está restado de la venta y no tiene costo.
4. Tocá un comprobante para ver sus líneas al costado: artículo, producto, cantidad, precio, costo, Total Gauss, markup, **Sell out**, **Total c/ SO** y **Markup c/ SO**.

### El costo real del envío

Cuando el comprobante no tiene un costo de envío, Pricing busca el envío de esa venta entre los cargados a mano en Envíos Flex y suma lo que costó:

- **Se ata solo** si el envío tiene cargado el mismo número de pedido y la misma sucursal que la factura, y no dice otro cliente.
- En el detalle aparece la fila **Gastos de envío**, sin precio ni unidades, con el número de envío y su fecha. Resta en el Total Gauss y baja el markup del comprobante, de los totales y de Métricas. **El markup de los productos no cambia.** No lleva Costo D. En la lista, el comprobante lleva la marca **Envío real**.
- Solo cuenta el costo **real**. Si el envío todavía no tiene costo, no suma nada hasta que lo tenga.
- Si un envío lleva varias ventas, se reparte según el importe de cada una. Si una venta tuvo varios envíos, se suman.
- Si el envío se cancela, su costo se va. Si la venta tiene una nota de crédito, el costo queda, porque el envío se pagó igual. Si después el mismo pedido se factura de nuevo, el envío **pasa a la factura nueva**: no queda en la anulada ni se cuenta en las dos.
- Si el envío está cobrado en una **línea escrita a mano** que dice "envío" y tiene costo **0 o 1 peso**, no aparece una fila aparte: esa línea toma el costo real en lugar del 0 o del 1, y muestra el número de envío. Lo que se le cobró al cliente no cambia. Lo mismo vale para **Gastos de Envío** y **Envío tienda nube** cuando están sin costo. Sin costo real, la línea queda como está. Si alguien corrigió el costo de esa línea con **Costo** y puso **más de 1 peso**, vale el corregido; al quitar la corrección vuelve el costo real. Una corrección de 1 peso o menos no frena el costo real: cuenta igual que si lo dijera el comprobante.
- Si el comprobante ya tiene un costo de envío (un ítem de envío con su costo, o una línea escrita a mano con un costo de más de 1 peso), no se agrega nada, para no contarlo dos veces.

**Envío por confirmar**: si el envío no tiene número de pedido pero es del mismo cliente y de una fecha cercana, Pricing no lo cuenta y pregunta.

1. Tocá el filtro **Envío por confirmar** para ver esos comprobantes.
2. Abrí uno y mirá el envío, su fecha y su costo.
3. Tocá **Sí, es de esta venta** para que cuente, o **No es de esta venta** para que no lo vuelva a preguntar. Hacen falta los mismos permisos que para corregir un costo.

Las ventas nuevas se actualizan cada 10 minutos.

### Las ventas cargadas en Pricing

Una venta de **Venta por fuera** aparece acá, y en Métricas, cuando se **emite su factura**. No hay que cargarla en ningún otro lado. Las facturas de prueba no aparecen nunca.

- Es un comprobante más: mismas columnas, mismos filtros y mismos permisos. El costo de cada producto es el del día de la factura.
- Si tu usuario puede ver esa venta, el detalle tiene **Ver el pedido N°**, que la abre.
- Una **nota de crédito** resta en su propia fecha. Si después se factura de nuevo, se ven los tres comprobantes (factura, nota de crédito y factura nueva) y en total queda una sola venta.
- **El envío cuenta una sola vez**, con el costo real de los envíos cargados desde la venta. Si la factura lo cobra, el costo va en esa línea. Si no lo cobra, va en una fila **Gastos de envío**. Mientras no haya un costo real, no suma nada. Se actualiza solo cada 10 minutos, hasta 90 días después de la última factura o envío de la venta. Un costo de envío cargado a mano de **más de 1 peso** es el de todo el envío: no se le suma otro. Uno de 0 o 1 peso no frena el costo real.
- Con una nota de crédito el costo del envío queda, porque se pagó igual. Si la venta se factura de nuevo, **pasa a la factura nueva**.
- Si el mismo comprobante llega también desde GBP o desde un PDF, cuenta una sola vez: el de Pricing.

**Posible doble**: si alguien cargó la misma venta a mano en GBP, tiene otro número y cuentan las dos. Cuando coinciden el cliente, la fecha y el importe, los dos comprobantes llevan la marca **Posible doble** y el detalle dice cuál es el otro. Pricing no quita ninguno: si es la misma venta, hay que hacer la nota de crédito de uno.

### Ventas de Mercado Libre facturadas de nuevo

A veces una venta de Mercado Libre se factura, se le hace la nota de crédito y se factura de nuevo por fuera. Es una sola venta, así que **cuenta una sola vez: la de Mercado Libre**, que tiene la comisión, el envío y los cupones.

- La factura nueva se ve igual en esta lista, con la marca **Ya suma en ML**, pero no suma en los totales, ni en Métricas, ni en el sell in y el sell out. En el detalle está el número de la venta.
- Si la venta de Mercado Libre se cancela o se devuelve (si es un carrito, todas sus órdenes), pasa a sumar la factura nueva, con la marca **Refactura de ML**. Se actualiza solo.
- Pricing lo decide solo cuando es seguro: mismo cliente, CUIT o DNI, mismo importe, hasta 7 días después de la nota de crédito y una sola factura posible.
- Si no es seguro, la factura **sigue sumando** y lleva la marca **¿Refactura de ML?**; el detalle dice por qué. Con el filtro **¿Refactura de ML?** las ves todas juntas.

### Sell out de las ventas por fuera

Con el permiso de ver la ganancia (ventas_fuera.ver_ganancia), el sell out que las campañas le dieron a cada venta por fuera se ve en los dos lados:

- En **Métricas** con el canal **Por fuera** o **Todo**: las columnas **Sell out**, **Total c/ SO** y **Markup c/ SO** y las tarjetas de arriba, igual que para las ventas de Mercado Libre. Con **Por fuera** no están la tarjeta ni las columnas de **Cupones**: son solo de Mercado Libre.
- En **Operaciones por Fuera**: en cada línea, en cada comprobante (la suma de sus líneas con costo, como en Métricas) y en los totales.

Cómo se lee:

- El sell out está en pesos, como en **Ventas ML**. Si lo dio una campaña en dólares, debajo se ve la parte en dólares (por ejemplo `USD 380,00`). Con **≈** adelante, el tipo de cambio de la campaña todavía es estimado; **a definir** quiere decir que la campaña en dólares todavía no tiene tipo de cambio.
- **Total c/ SO** = Total Gauss + sell out. **Markup c/ SO** = (ganancia + sell out) / costo. El sell out se suma a la ganancia, nunca se resta del costo.
- **pendiente**: la línea no tiene costo y una campaña por % del costo lo necesita para calcular el sell out. Nunca se muestra como $ 0. Cuando la línea tiene costo (corregila con **Costo**), el sell out se calcula solo. El comprobante y los totales cuentan cuántas líneas están pendientes.
- Si no se ve nada (—), ninguna campaña le dio sell out a esa línea.

Cómo cuenta el sell out una venta por fuera:

- **El tope de una campaña es uno solo para todos los canales**: se descuenta en el orden de las ventas, sean de Mercado Libre o por fuera. Con un tope de 70 unidades, si primero se venden 70 por Mercado Libre, a las ventas por fuera no les toca ninguna, y al revés.
- **Una nota de crédito por fuera** devuelve las unidades de la factura que anula. Si el cliente tiene varias facturas de ese producto y no se sabe cuál anula, devuelve las de la factura por fuera más reciente de **ese mismo cliente**; nunca las de una venta de Mercado Libre ni las de otro cliente. Si ese cliente no tiene ninguna con sell out, no devuelve nada. Lo que devuelve queda libre para la venta siguiente de cualquier canal.
- **Combos**: si el comprobante trae el combo y también **todos** sus componentes, la línea del combo no cuenta unidades (son las de los componentes), igual que con el costo. Así una notebook facturada como "combo + notebook" cuenta una sola vez.

### Por qué hay líneas sin producto

El recuadro **Por qué hay líneas sin producto** cuenta las líneas y la venta de cada causa:

- **Artículo manual, sin código**: un artículo cargado a mano en GBP (por ejemplo, un envío o un servicio).
- **Sin código en el PDF**: la línea no trae código y el inicio del artículo no coincide con ningún producto.
- **Código que no está en el catálogo**: el código del PDF no existe en los productos.

En cada línea sin producto se ve también su causa.

### Corregir una línea

Con el permiso ventas_fuera.subir_pdf, cada línea tiene sus botones:

- **Costo**: abre la misma ventana de costo de la pantalla anterior (pesos o dólares con el tipo de cambio y la opción de armar el costo sumando productos del ERP). El **Markup Costo (%)** arranca en 0 y es opcional hasta que gerencia decida cómo se sobrescribe el costo: si lo cargás, se suma al costo. Lo que guardás pasa a ser el Precio Costo de la línea y el listado le suma el Costo D encima (el % vigente a la fecha del comprobante, de **Admin → Constantes Pricing**; la ventana muestra el factor, por ejemplo × 1,065). Debajo del campo ves en vivo "Se guarda … · Costo D …". En una línea de envío no hay Costo D, tampoco si está escrita a mano: se ve solo "Se guarda …" y cuenta exactamente lo que cargaste. Si después quitás esa corrección, la línea vuelve al costo real de su envío, si se conoce, o al que tenía.
- **Costo en dólares**: al elegir USD, el **Tipo de Cambio** se completa solo con el dólar BNA venta de la **fecha de la factura** (el mismo de la app). Si ese día no hay dólar cargado, usa el del día anterior más cercano y lo avisa; si no hay ninguno, el campo queda vacío y tenés que cargarlo a mano (no se puede guardar sin tipo de cambio). Siempre lo podés cambiar antes de guardar. Debajo ves el **TC actual** como referencia. Esto vale también en la pantalla anterior.
- **Producto**: buscá el producto real y tocá **Asignar**. Si la línea no tiene costo manual, toma el costo SI de ese producto. Con **Recordar para próximas cargas** tildado, las próximas cargas con el mismo código (o el mismo artículo, si no tiene código) toman ese producto solas.
- **Quitar corrección**: la línea vuelve al producto que encuentra el sistema y al costo SI de ese producto.
- **Confirmar**: aparece en las líneas marcadas **Revisar** (ver abajo) y vuelve a aplicar la corrección.

El costo de una venta es la foto del día en que se vendió, así que cargarlo, cambiarlo o quitarlo a mano pide además el permiso **ventas.editar_costo** (de entrada lo tienen los administradores y quienes ya cargaban costos a mano). Sin ese permiso no ves el botón **Costo**, y en las líneas con costo manual tampoco ves **Producto**, **Quitar corrección** ni **Confirmar** (guardar cualquier cambio en esa corrección vuelve a aplicar su costo). En las líneas sin costo manual, **Producto** sigue disponible. Cada cambio de costo manual queda en la auditoría: quién, cuándo, el comprobante y la línea, el costo anterior y el nuevo, y el motivo si lo cargaron. Lo mismo vale en **Ventas por Fuera (anterior)** y para el costo de las ventas de Tienda Nube: sin el permiso, el costo se ve pero no se puede editar.

Las líneas corregidas se ven con la marca **Manual**. Al guardar, la lista se actualiza y también las métricas, los offsets y el sell in / sell out de esa línea.

### Las correcciones no se pierden al subir el PDF de nuevo

Las correcciones se guardan aparte de lo que trae el PDF. Si volvés a subir un PDF que reemplaza ese período:

- Si la línea es la misma (mismo comprobante, renglón, artículo, cantidad y precio), la corrección se vuelve a aplicar sola.
- Si la línea cambió, la corrección se guarda pero no se aplica, y la línea queda marcada **Revisar**. Revisala y tocá **Confirmar** para aplicarla, o **Quitar corrección**.

Al activarse la carga desde GBP, un costo cargado a mano en una línea del PDF pasa a la línea de GBP del mismo comprobante y el mismo producto. Si el producto está en varias líneas del comprobante GBP, se usa el mismo renglón. Si no se puede (el comprobante no está en GBP, o el producto no está o es ambiguo), la corrección queda guardada en el PDF y se informa.

## Cargas de PDF

**Cargas de PDF** (**Reportes → Cargas de PDF**) lista cada carga: cuándo se subió, quién la subió, empresa, vendedor, rango, comprobantes, líneas, total, cuánto reemplazó, líneas sin producto y el estado del control. Una carga que después se reemplazó se ve en gris con **reemplazada**. Al tocar una carga se ve su detalle: los archivos, los avisos y qué reemplazó. Los PDF no se guardan: solo queda el nombre del archivo.

Ahí también se ve qué falta subir: para cada empresa, vendedor y rango, si falta el resumen o la detallada.

**Vendedores excluidos** (enlace en Cargas de PDF) es la lista de vendedores que no son ventas por fuera. Desde ahí se agregan o se quitan.

## En el celular

- En **Detalle de Operaciones**, la tabla se desliza de costado con el producto fijo. Tocá una fila para verla completa, con sus botones.
- En **Cargas de PDF**, la tabla se desliza con la fecha de carga fija. Tocar una fila sigue mostrando el detalle de esa carga.
- En **Rentabilidad**, **Gestionar Offsets** muestra un campo debajo del otro y la tabla de offsets se desliza dentro de la ventana.

## Preguntas frecuentes

**¿Dónde quedó la pantalla vieja de Ventas por Fuera?**
Volvió por un tiempo como **Reportes → Ventas por Fuera (anterior)** (`/dashboard-ventas-fuera`, pide ventas_fuera.ver_dashboard), con sus pestañas, la edición de costos y las correcciones de producto. Sus datos siguen saliendo del sync de GBP, no de los PDF, y no tiene columnas de sell in / sell out (siempre quedaban vacías; el sell in ya está dentro del costo SI). La lista de operaciones de los PDF ahora está en **Reportes → Operaciones por Fuera**. Arriba queda fija la barra de fechas (y la búsqueda en las operaciones, resaltada en azul); el resto son **paneles** que se suben, bajan, pliegan (**Ocultar**) o quitan (**✕ Quitar**), y el botón **Paneles** los muestra, ordena y **Restablece**; queda guardado para tu usuario. En su pestaña **Rentabilidad**, las ventas de productos sin costo conocido suman al monto vendido pero no al costo, la ganancia ni el markup; cada tarjeta (y el total) avisa cuántas son con «N ventas sin costo». Si ninguna venta de la tarjeta tiene costo, Costo, Ganancia y Markup dicen «Sin costo» en lugar de $0.

**Un comprobante que se borró o se rehizo en GBP, ¿sigue contando?**
No. Cuando en GBP se borra un comprobante (por ejemplo, una factura A que se rehizo como B), nuestra copia queda guardada pero marcada como **borrada en GBP**: deja de contar en Ventas por Fuera (anterior), su Rentabilidad, la búsqueda de productos y los filtros, y tampoco aparece en Tienda Nube. Nunca se borra nada: si el comprobante vuelve a aparecer en GBP, se desmarca solo y vuelve a contar. La marca se pone en la sincronización con GBP de los últimos 7, 30 y 90 días, solo para días en los que GBP devolvió comprobantes; si en un mismo día faltaran más del 20 % de los comprobantes, no se marca nada ese día.

**¿Necesito tener marcas asignadas para ver las ventas por fuera en Métricas?**
No. Las marcas (como PM, o el permiso de ver todas las marcas) solo limitan las ventas de ML. Las ventas por fuera, también sus clientes y llamadas, se ven según los permisos de ventas por fuera.

**¿Por qué veo solo mis ventas, o el aviso "Tu usuario no tiene un vendedor de GBP vinculado"?**
Sin el permiso ventas_fuera.ver_todos_vendedores, cada usuario ve solo las ventas por fuera de su vendedor de GBP: en Métricas (Por fuera, Todo, Por vendedor y Clientes, y las llamadas y grabaciones de sus clientes), en Operaciones por fuera, en el dashboard de ventas por fuera (también la pestaña de rentabilidad), en el CSV y en el MCP, y el filtro de vendedor lo muestra solo a él. Ese vendedor se elige en **Admin > Usuarios**. Si no tiene uno vinculado, no ve ninguna venta por fuera y aparece ese aviso. El historial de cargas de PDF pide subir PDF o ver todos los vendedores.

**¿Por qué no veo el costo, el Total Gauss o el markup?**
Cada uno tiene su permiso: el costo pide ventas_fuera.ver_costo, el Total Gauss ventas_fuera.ver_ganancia y el markup ventas_fuera.ver_markup (y en **Todo**, también ml_metricas.ver_ganancia). Sin el permiso, esa columna queda vacía en la pantalla, el listado de operaciones, el CSV y el MCP, y no se puede ordenar por ella. Quien veía la ganancia antes los tiene a los tres.

**¿Por qué no veo Subir PDF de ventas?**
Pide el permiso ventas_fuera.subir_pdf.

**Subí dos PDF que tienen las mismas operaciones, ¿se duplican?**
No. El último reemplaza lo cargado de esos vendedores en su rango de fechas.

**¿Cómo cuenta una nota de crédito en los offsets de ganancia?**
Resta: descuenta sus unidades y su monto del offset del grupo, también cuando el offset es un monto fijo.

**¿Por qué no veo los botones para corregir una línea?**
Piden el permiso ventas_fuera.subir_pdf.

**¿Cómo se muestra un combo?**
Como una sola fila, con el producto combo, la cantidad de combos y el precio del combo. Su costo es la suma del costo SI de sus componentes. Antes, algunos comprobantes con líneas en $0 (regalos, líneas de texto) mostraban el total del comprobante repetido en cada una de esas líneas. Ahora cada línea muestra solo su propio importe.

**¿Por qué un comprobante no aparece en las métricas?**
Después de calcular las métricas, el sistema controla que las filas de cada comprobante sumen lo mismo que sus líneas en GBP. Si no cuadran, el comprobante queda marcado y no se cuenta en las métricas, la rentabilidad, la búsqueda de productos ni en los filtros, para no mostrar un total equivocado. El comprobante se informa al terminar el cálculo y vuelve a aparecer solo cuando cuadra.
