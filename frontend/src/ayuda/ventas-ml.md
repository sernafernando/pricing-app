# Ventas ML

Área: Reportes
Ruta: Reportes → Ventas ML
Permiso: Pedile a un administrador acceso a Ventas ML (ml_ops.ver).

## Para qué sirve

Muestra todas las ventas de Mercado Libre en un solo lugar: qué se vendió, a quién, en qué estado está el dinero y la mercadería, y cuánto quedó neto. Una fila es un pack (un paquete); si una compra tiene varios productos, es una sola fila que se abre para ver las ventas de adentro.

## Cómo se usa

Entrá a **Reportes → Ventas ML**. Elegí el período arriba a la izquierda (o un rango propio) y, si querés, buscá por texto en el buscador.

Afiná con los filtros:
- **Tienda**: Gauss, TP-Link Oficial u otras tiendas oficiales.
- **Operación** (el dinero) y **Mercadería** (el producto): son dos ejes independientes. Una venta cancelada puede tener la mercadería todavía en el depósito, o ya devuelta.
- **Producto**: marca, categoría, subcategoría y PM. Las opciones se ajustan entre sí. Como en Productos: al abrir uno, el cursor queda en la búsqueda (✕ la borra); en **Subcategoría**, tildar una categoría marca todas sus subcategorías a la vista (a medias muestra cuántas, por ejemplo 1/2), buscar el nombre de una categoría muestra todas sus subcategorías, cada subcategoría muestra su grupo de comisión (G1, G2…) y cada PM su email.
- **Solo con alertas**: deja únicamente las ventas que tienen algo para revisar.
- **Incluir**: tildes para mostrar u ocultar ventas A revisar, En disputa, Mixta, Provisorio y Canceladas. Cuando ocultás una categoría, te dice cuántas está escondiendo.

Con **Acceso solo TP-Link** no aparecen **Tienda** ni **Marca**: siempre se ve la tienda TP-Link. La tabla, las tarjetas, el detalle y el CSV dicen **Total**, **Markup**, **Costo** e **Incompleto**, sin "TP".

Mirá las tarjetas de totales: cantidad de ventas, facturado bruto, neto de ML, Total Gauss, markup promedio y las ventas que todavía no tienen Total Gauss utilizable. Las ventas sin cobro efectivo se cuentan aparte.

En la tabla, cada fila muestra el producto (con SKU y MLA; si hay varios, un cartel +N productos), la orden, el comprador, el estado, el envío, el importe, el neto y el Total Gauss. La columna **Sell out** muestra el sell out que se le asignó a la venta (≈ si el tipo de cambio todavía es estimado, "a definir" si no tiene); en un pack, la suma de sus ventas. No hay columna de sell in: el costo de la venta es el **costo SI**, que ya lo tiene descontado, y el sell out se suma a la ganancia.

En el panel de una venta, el detalle del **costo de mercadería** dice de dónde salió el costo de cada producto: **Costo SI (por publicación)**, **Costo SI (por SKU)** o **Costo SI (combo)** cuando es el costo SI vigente el día de la venta; **ERP** o **Histórico** en las ventas que todavía tienen el costo anterior.

**Ventas con devolución:** lo que ML devolvió al comprador aparece en el desglose de IVA como **Devolución** (en negativo, con el IVA del producto devuelto; si también se devolvió el envío, como **Devolución de envío**), y la venta tiene Total Gauss como cualquier otra. El **costo de mercadería** y el **% de varios** cuentan solo las unidades que se quedó el cliente; si ML devolvió plata sin que volviera ninguna unidad, cuentan todas. El detalle del costo de cada producto lo muestra, por ejemplo **(x2 de 3 · devolvió 1)**, y la cuenta usa esas 2. Una venta **cancelada y devuelta entera que nunca se entregó** tiene Total Gauss **0**, sin costo ni markup: no suma a los totales ni al markup promedio. Si además era **Flex**, su Neto tampoco suma la bonificación de ML ni el envío que pagó el comprador; y si la logística fue hasta la casa del cliente (el tilde de **Preparación → Envíos Flex**), el Total Gauss es el costo de ese envío, en negativo. Solo si la venta tiene varios productos con IVA distinto y no se puede saber cuál volvió, el panel dice **"no se pudo identificar el producto devuelto"** y la venta queda sin Total Gauss.

**Ventas devueltas por un reclamo:** si la venta se entregó y después volvió entera por un reclamo, MercadoLibre también la llama cancelada, pero su Total Gauss es **lo que nos costó**: los cargos que ML no devolvió, nuestra logística si era Flex y el **Envío de la devolución (ML)**, que es lo que ML factura por traer el producto de vuelta, sin IVA y descontado lo que después anuló. Esa línea también aparece en las devoluciones parciales. ML la factura unos días después, así que el Total Gauss puede bajar cuando llega. Estas ventas no llevan markup y no mueven el promedio. Si ML le devolvió la plata al comprador **con su propio dinero**, la venta cuenta como cualquier otra. El costo de un producto que nunca volvió todavía no se resta.

Las ventas costeadas a **costo SI** se ven completas para todos. Las que tienen algún producto con el costo de lista del ERP (**ERP** o **Histórico**) solo se ven completas con el permiso **Ver costos**: sin él, el costo de ese producto, el costo de mercadería, el markup y el Total Gauss de la venta aparecen como «***» en la tabla, en el panel de la venta y en el del pack. Si el conjunto filtrado tiene alguna de esas ventas, las tarjetas **Total Gauss** y **Markup promedio** también muestran «***». Sin ese permiso tampoco se pueden ordenar las ventas por Total Gauss (por ejemplo, desde la API o una integración): ese orden dejaría estimar el costo de lista.

**Limpiar filtros** vuelve al punto de partida.

## Filtros y columnas

En el **celular**, el período, la búsqueda y **Solo con alertas** quedan a la vista, y los demás filtros se abren con **Filtros**, que muestra cuántos hay puestos. La tabla se corre de costado con el producto siempre a la vista; tocá una venta para abrir su detalle.

Filtros: período, tienda, operación, mercadería, producto (marca/categoría/subcategoría/PM), solo con alertas, incluir (A revisar/En disputa/Mixta/Provisorio/Canceladas), búsqueda por texto.

El filtro de **Marca** ofrece las marcas que vendieron en el período y con los filtros que estás viendo, aunque hoy no tengan stock (como en Métricas ML).

Columnas: configurables con el botón de columnas; se pueden redimensionar arrastrando el borde del encabezado y restablecer con **Restablecer columnas**. La elección queda guardada en el navegador.

## Botones y acciones

- Clic en una fila: abre el panel fijo a la derecha con el desglose (pack o venta suelta). Se puede cerrar con la cruz o Esc.
- Dentro de un pack abierto, clic en una de sus ventas para ver el detalle puntual.
- **Ctrl + clic** (o Cmd + clic en Mac) sobre una fila abre esa venta directamente en Mercado Libre.
- **Columnas**: elige qué columnas mostrar.
- **Exportar CSV**: baja las ventas filtradas (no solo la página actual). Sin el permiso **Ver costos**, en las ventas con costo de lista quedan vacíos el costo_unitario de esos productos y el costo_total, el markup_pct y el total_gauss de la venta.
- **% de varios**: muestra el historial del porcentaje de varios que se usa para llegar al Total Gauss. Solo quien tiene permiso puede cargar uno nuevo.
- **Actualizar**: vuelve a cargar la tabla y los totales. Arriba a la derecha ves cuándo se sincronizó por última vez con Mercado Libre.
- Si tenés permiso (ml_ops.resincronizar), el panel de una venta tiene un botón para resincronizarla con Mercado Libre y recalcular sus números.

## Preguntas frecuentes

**¿El día de una venta es el día de la venta o del pago?**
El día en que se acreditó la plata, no cuando se abrió la operación. Las ventas rechazadas o sin plata acreditada no aparecen en ningún día.

**¿Los totales suman lo que veo?**
Sí, los totales siempre suman exactamente lo que ves filtrado.

**¿Qué es un pack?**
Un paquete. Si una compra tiene varios productos, es una sola fila que se abre para ver las ventas de adentro.

**¿Qué aviso puedo ver arriba de la tabla?**
Si el cálculo de métricas está detenido, las tarjetas muestran un aviso de que los totales pueden estar desactualizados.

**¿Qué significa "Costo (precio de lista)" en el detalle de una venta de la tienda TP-Link?**
Que el producto no tiene costo en la lista de TP-Link, así que se usa su costo de lista de GBP vigente el día de la venta, tal cual está cargado (sin costo SI ni ningún ajuste). Si está en dólares, se pasa a pesos con el tipo de cambio de esa misma venta. Si después se carga el costo en la lista de TP-Link, reemplaza a este.
