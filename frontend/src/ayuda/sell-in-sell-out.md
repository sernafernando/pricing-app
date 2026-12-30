# Sell in / Sell out

Área: Productos
Ruta: Productos → Sell in / Sell out
Permiso: Pedile a un administrador acceso a Sell in / Sell out (sell_in.ver; la pestaña Grupos pide además grupos.ver; crear, editar y borrar grupos pide además el permiso de edición de constantes: config.editar_constantes).

## Para qué sirve

Gestiona las promociones de compra (sell in) que bajan el costo de una compra, los bonos de marca y las campañas de sell out que suman ganancia por campaña. Tiene dos pestañas: **Tacticals** (los acuerdos con las marcas, de sell in y de sell out, en una sola lista) y **Grupos** (los grupos de productos que alcanzan las campañas). Se abre en **Tacticals**. Las pestañas **Sell in** y **Sell out** ya no están: todo lo que mostraban se ve en **Tacticals**, y un link viejo a una de ellas abre **Tacticals** con ese tipo elegido. La pestaña **Programas** tampoco está: el tactical es el programa de la marca, y un link viejo a Programas abre **Tacticals**.

## Cómo se usa

Cada sell in y cada campaña de sell out se carga como un tactical, con **Nuevo tactical** en la pestaña **Tacticals** (ver más abajo). Lo que tomó cada línea se ve con **Ver ventas**.

El botón **Actualizar** recarga todo.

### Nuevo tactical

Un tactical es un acuerdo con una marca: sus datos y todas sus líneas se cargan en una sola pantalla y se crean juntos con **Crear tactical**.

1. **Tipo**: **Sell out** (la marca te paga por cada unidad vendida en el rango) o **Sell in** (baja el costo de lo que vendés en el rango). Solo se puede elegir el tipo que tu permiso deja gestionar.
2. **Datos del tactical**: nombre, marcas (una o varias: cada marca elegida queda como etiqueta con su cruz para quitarla, y el desplegable ofrece las que faltan; sirven para filtrar los tacticals por marca), referencia de la marca (opcional), vigencia **Desde**/**Hasta** (en la misma línea que la referencia), moneda (**USD** o **ARS**, con el tipo de cambio al lado) y condiciones. Sell out arranca en USD y sell in en ARS. En USD aparece **Tipo de cambio**: **Al cobro**, **Fijo** (pide el valor) o **Día de la venta**. **Los montos incluyen IVA** y **Se acumula con otras campañas** (marcado de entrada) son las condiciones. La nota es opcional.
   - **Tiendas donde aplica** (solo en sell out): tres casillas, todas tildadas de entrada: **Mercado Libre**, **Web (Tienda Nube)** y **Por fuera**. Destildar una deja afuera las ventas de ese canal: por ejemplo, con **Mercado Libre** y **Web (Tienda Nube)** tildados y **Por fuera** destildado, las ventas por fuera no acreditan. Debajo de **Mercado Libre** está **Todas las tiendas oficiales** (tildada de entrada): cuenta todas las ventas de Mercado Libre, también las de publicaciones sin tienda oficial. Al destildarla aparecen las tiendas oficiales para elegir: entonces solo cuentan las ventas de publicaciones de las tiendas tildadas (las de Mercado Libre sin tienda oficial quedan afuera). Si **Mercado Libre** queda tildado sin **Todas las tiendas oficiales** ni ninguna tienda, el recuadro del tope lo muestra como «Mercado Libre (ninguna tienda elegida)» y no se puede guardar: el aviso dice «Mercado Libre está tildado sin ninguna tienda: tildá Todas las tiendas oficiales o al menos una tienda.». La tienda de una venta es la tienda oficial de su publicación. Con las tres casillas y todas las tiendas tildadas, el tactical alcanza todas las ventas del producto, también las de cualquier canal que se sume más adelante. Un tactical de sell in no elige tiendas: baja el costo de todas las ventas del producto (cualquier tienda, por fuera y Tienda Nube) con un solo tope.
   - **Por factura**: una línea por factura no tiene fechas. Su reintegro aplica a las unidades que entraron en esa factura hasta que se vendan, cuando sea que se vendan; después, las ventas siguientes del producto ya no lo toman. Se puede agregar una factura de cualquier fecha. Si todas las líneas de un sell in son por factura, **Vigencia** dice «Por factura» y no pide fechas. Si el tactical mezcla líneas por factura con otras, las fechas siguen siendo obligatorias y valen solo para las otras líneas. Si en Compras corrigen la fecha de la factura, el reintegro sigue aplicando. Una línea se puede cargar antes de que llegue la factura, con monto total, % o monto por unidad: en **+ Factura** la operación dice «Esperando factura»; la línea no aplica nada hasta que Compras vincula la factura de esa operación, y desde ahí aplica igual que si se hubiera cargado con la factura (un monto total se reparte recién entonces sobre lo facturado). Mientras espera, una línea de monto total no tiene **Ver ventas**. Si se anula o se edita el tactical antes de que llegue la factura, la línea que espera se anula o se cambia como cualquier otra.
   - **Pedidos cancelados o rechazados**: no llevan sell in. **+ Factura** y el buscador de pedidos no los ofrecen, y el sistema no deja guardar ni aprobar un sell in sobre uno: el mensaje nombra cada pedido y su estado y, si el pedido se corrigió, el que lo reemplaza (el sell in va en ese). Si son varios, los nombra todos y no se guarda nada. Una línea con monto total que espera su factura tampoco aplica mientras el pedido esté cancelado o rechazado. Si un pedido que ya tiene sell in **se cancela o se elimina**, su sell in **se anula** en el mismo momento, con el costo SI y lo que debe el proveedor recalculados; un tactical que cubre otros pedidos conserva las demás líneas y, si se queda sin ninguna, se anula. Lo que ya está **cobrado** no se toca: queda **a revisar** en el detalle del pedido. Lo mismo pasa con una compra de sell in que también cubre otro pedido vigente. Un pedido con sell in cobrado o compartido no se puede eliminar. Antes de confirmar, la ventana de **Compras** muestra qué sell in se anulan, con sus montos, y cuáles quedan a revisar.
   - **Pedidos devueltos a borrador para corregir**: conservan su sell in **en pausa**. Hasta que el pedido se apruebe de nuevo no baja el costo SI, no suma a lo que debe el proveedor y no se puede aprobar su carga. Al **aprobar** el pedido, cada sell in se actualiza con los productos, unidades, precios, proveedor y fecha que tiene ahora, y se revisa con las mismas reglas que una carga nueva. Una compra de sell in cargada a mano por menos unidades que las facturadas no suma unidades. Antes de aprobar, la ventana dice qué pasa con cada uno: **aplica** con el monto recalculado, **aplica en parte** con los productos que quedan, **espera la factura**, o **ya no aplica** y se anula, con el motivo. Si algo cambia entre que lo leés y aprobás (por ejemplo, su factura), no se aprueba: la ventana muestra de nuevo qué pasa con cada uno. Lo que ya está cobrado queda como está; si la corrección lo cambia, queda a revisar. Con **Corregir** pasa lo mismo sobre el pedido nuevo: si tiene que aprobarse, el sell in queda en pausa hasta entonces.
   - **Tope compartido entre las tiendas elegidas**: tildado (de entrada), todas las tiendas y canales elegidos restan de un solo tope, como hasta ahora; destildado, cada tienda o canal tiene su propio contador con el mismo tope. Debajo, un recuadro explica qué hace el tope con las tiendas elegidas, usando el primer tope de unidades de las líneas (por ejemplo 100 u.): tildado se titula «Un solo tope entre todas» y dice que «cuando se vendan 100 u. en total, deja de acreditar en todas»; destildado se titula «Un tope para cada tienda o canal», muestra las 100 u. de cada una y dice que cuando una llega a 100 u. vendidas deja de acreditar solo en esa y las demás siguen. Si ninguna línea tiene tope de unidades, habla del «tope de la línea». Con dos líneas o más, cada línea tiene su propio tope: las filas hablan del «tope de cada línea» y debajo se listan todas las líneas, cada una con su alcance y su tope (por ejemplo «Línea 1 · TL-WR840N» con «4 u.» y «Línea 2 · TL-WR940N» con «40 u.»; una línea sin topes dice «sin tope»). Con un tope por tienda, **Todas las tiendas oficiales** da un tope a cada tienda oficial, otro a las ventas sin tienda oficial y uno a cada canal (**Por fuera** y **Tienda Nube**), y el **Máximo a cobrar** de cada línea y del resumen suma un tope por cada tienda o canal (un monto total no se multiplica). En la campaña o el bono, el tope dice «por tienda» y lo que «quedan» suma lo que todavía puede acreditar cada tienda o canal, «entre todas las tiendas»; una tienda que ya llegó a su tope suma cero.
   - Los tacticals que ya existían antes de que estuviera esta opción siguen acreditando igual que siempre: quedaron con **Todas las tiendas oficiales**, **Por fuera**, **Tienda Nube** y **Tope compartido** tildados. **Renovar** los abre así. **Editar** o **Renovar** un tactical muestra tildado exactamente lo que alcanza hoy, y no cambia nada hasta que destildes algo.
3. **Líneas**: cada línea tiene un alcance y un monto con sus topes.
   - Alcance: **Productos** (uno o varios: **+ Producto** abre el buscador, se tildan los que van y **Agregar a la línea**; cada uno queda como etiqueta con su cruz para quitarlo), **Marca** (con una **Categoría** opcional al lado: solo ofrece las categorías en las que la marca tiene productos; con **Todas las categorías** alcanza toda la marca, y elegir una, por ejemplo TP-LINK y Routers, alcanza solo los routers de TP-LINK; al cambiar la marca, la categoría vuelve a **Todas las categorías**), **Categoría** y, solo en sell in, **Factura** (**+ Factura** busca las compras por número, proveedor o fecha; se pueden tildar varias). Cada pedido de la línea aplica por defecto a **Todas las facturas** que tenga, también a las que Compras vincule después; si tiene varias, debajo del pedido se tildan las que van y la línea aplica solo a esas (destildar la última vuelve a **Todas las facturas**). Una nota de crédito imputada al pedido entero se descuenta una sola vez, empezando por la factura más antigua: con la factura A (más antigua) de 10 unidades, la B de 10 y una nota de 4, la A cuenta 6 y la B 10. Con una sola factura no hay nada que elegir. Una línea de factura arranca en **monto total** (se reparte entre los productos de la factura según lo facturado), y también puede ser un **%** o un monto **por unidad** sobre lo facturado. Con **%** o **por unidad**, debajo de la línea aparece **Ítems de la factura** (producto, categoría, cantidad, precio unitario, neto facturado sin IVA, descuento y sell in; sin factura todavía, los ítems de la orden de compra con lo pedido). Con **%**, el monto de la línea es el **Resto de la factura**: lo toma cada ítem que no tenga otro valor. Con **por unidad**, la línea **no pide ningún monto**: se escribe en la fila de cada producto, o en un grupo. El producto que queda vacío **no recibe descuento**; antes de guardar, la pantalla avisa cuáles son y se puede guardar igual. Si ningún producto tiene monto no hay nada que guardar, y la pantalla lo dice. Una línea por unidad cargada antes con un monto propio lo sigue mostrando, dice **Para los productos sin monto** y da los mismos importes; si se borra ese monto, los productos sin monto dejan de recibir descuento. Tildando ítems: **Agrupar…** (nombre y valor por unidad, % o monto total; un monto total se reparte con **Partes iguales por modelo**, **Según unidades facturadas** o **Proporcional al costo**, y con los dos que no dependen de las unidades la parte de cada ítem se fija al guardar), **Poner valor…** (valor propio por unidad o %, marcado **propio**; se pueden mezclar en la misma factura), **Sin descuento** y **Usar el de la línea** (no está cuando la línea no tiene monto). Los grupos se pliegan y su valor se edita en su fila. **Total sell in de la factura (neto sin IVA)** es una vista previa del total y del % del neto; si la operación todavía no tiene tipo de cambio (o un ítem no tiene neto), lo que no se puede calcular dice **sin tipo de cambio** (o **sin neto**) en vez de 0, y se puede guardar igual: se calcula cuando lo tenga. Un ítem que llega en una factura posterior queda sin descuento y marcado **Ítem nuevo sin cargar** hasta que alguien lo cargue; uno con monto que no puede dar un % para el costo SI se marca **Sin % para costo SI** (conserva su monto, no baja el costo SI); en la lista de tacticals la línea dice «N ítems para revisar» y al editar, arriba de las líneas, dice cuántos hay.
   - Monto: **por unidad**, **%** o **monto total**. Los montos se escriben como en Argentina (3,6 o 1.500).
   - **Monto total en sell out**: un importe en la moneda del tactical (USD o ARS) que se reparte entre los productos de la línea en las fechas del tactical, sin cargar el monto de cada producto. Debajo de lo que incluye la línea se elige **cómo repartirlo** (es obligatorio): **Partes iguales por modelo** (el total se reparte en partes iguales entre los productos de la línea que vendieron en el rango: un producto sin ventas no recibe parte, porque lo que no vendió lo vendió otro), **Según unidades vendidas** (cada unidad vendida en el rango recibe la misma parte: el reparto sigue las ventas y las devoluciones de esas fechas, y nunca pasa el total) o **Proporcional al costo** (el total se reparte según el costo de cada producto, también solo entre los que vendieron en el rango). Una línea de monto total no lleva topes ni la pastilla **Por producto**: el total es el tope. Si falta el criterio, el aviso dice «Hay 1 línea sin reparto del monto total. Completala o eliminala.».
   - **Monto total en sell in**: por ahora no se puede cargar uno nuevo en una línea de productos, marca o categoría, así que en esas líneas el selector ofrece solo **por unidad** y **%**. Un monto sobre las ventas es sell out. Una línea de factura sigue igual (ver al final de este punto). Al **Editar** un tactical, una línea que ya era por monto total lo sigue siendo mientras no cambie a qué productos, marca o categoría alcanza; si lo cambia, **monto total** queda apagado y guardar dice «Un bono de sell in por monto total no se puede cargar por ahora: si es sobre las ventas, cargalo como sell out. Cambiá la línea a por unidad o %.». **Renovar** crea un tactical nuevo, así que sus líneas por monto total también hay que pasarlas a por unidad o %. Los que ya estaban cargados se siguen viendo como antes: el total baja el costo de esas ventas y se reparte con el mismo selector (**Partes iguales por modelo**, **Según unidades vendidas** o **Proporcional al costo**; es obligatorio). No lleva topes: el total es el tope. El total queda guardado en pesos (ARS), porque el costo de cada venta está en pesos. En un tactical en USD, **monto total** se puede elegir solo con **Tipo de cambio** **Fijo**: el importe en USD se pasa a pesos a ese tipo de cambio (con otro tipo de cambio el botón aparece apagado y dice «Un monto total en USD necesita tipo de cambio fijo.»). **Partes iguales por modelo** y **Proporcional al costo** (costo de cada producto en pesos, al último tipo de cambio BNA; un producto sin costo no recibe parte) fijan la parte de cada producto al crear, aunque no tenga ventas: en sell in se descuenta el costo igual (a diferencia de sell out). Un combo nunca recibe parte propia, aunque la marca o la categoría lo alcance: sus ventas cuentan en sus componentes, que se llevan todo el total (una PC sí la recibe: es un producto propio); **Según unidades vendidas** reparte el total entre las unidades vendidas en las fechas del tactical. El total tiene que ser mayor que cero: en sell in no se descuenta un monto negativo. Una línea de factura sigue igual que antes: su monto total se reparte según lo facturado y no lleva criterio.
   - **Quién reparte por criterio**: crear un tactical de sell in pide `sell_in.gestionar` (o ser administrador), un permiso sin restricción de marca; por eso el reparto por criterio está disponible para todo el que puede cargar la línea.
   - Topes: **Tope unidades** y **Tope monto**; corta el que se alcance primero.
   - **Sell in en USD**: un monto **por unidad** y el **Tope monto** se cargan en dólares, con cualquier **Tipo de cambio**. El sell in no se aplica a cada venta: baja el costo SI de las facturas de compra de su período. Lo que **Usó** una línea es lo que el costo SI descontó de esas facturas, pasado a la moneda de la línea al tipo de cambio de cada factura (si la factura está en la moneda del producto, el BNA de su fecha). Por eso es exacto, no espera el tipo de cambio del cobro y no se marca como estimado. El tope de monto cuenta dólares: cada factura suma sus USD hasta llegar al tope. Un **%** sin tope de monto no tiene moneda propia: lo que **Usó** se muestra en la moneda del costo de sus productos, sin pasarlo a pesos (por ejemplo, el loyalty de TP-LINK, con productos de costo en dólares, muestra `USD 11.648,08`); si sus productos tienen costos en las dos monedas, muestra un monto por moneda. Su tope de monto, en cambio, se escribe en la moneda del tactical (el campo dice, por ejemplo, **Tope ARS** en un tactical en pesos), aunque lo usado se vea en dólares. Un **monto total** sigue pidiendo tipo de cambio **Fijo**. Con varios productos, la pastilla **Por producto** (cada producto con sus topes) se puede cambiar a **Compartido** (un solo tope para todos).
   - **Máximo a cobrar** es lo más que puede dar la línea: el monto total; con %, el tope de monto; por unidad, monto × tope de unidades (por cada producto si los topes son por producto), sin pasar el tope de monto.
   - Cada línea se puede **duplicar** o **eliminar**. **+ Agregar línea** suma una y abre el buscador de productos.
   - El buscador de productos y la lista de **Categoría** incluyen los productos que no están a la venta, por ejemplo los que en GBP pasaron a **PRODUCCIÓN**: no aparecen en Productos ni en Tienda, pero se compran y se facturan, así que se pueden poner en un tactical. Lo mismo vale para el buscador de **Grupos**.
4. La barra de abajo resume: en sell out, líneas, productos, tope total de unidades y máximo a cobrar; en sell in, líneas, marca (o marcas) y vigencia.

Si falta algo, un aviso arriba dice qué (por ejemplo, «Hay 1 línea sin productos. Completala o eliminala.»). Un tope que no se puede leer como número (o de unidades con decimales) o un porcentaje mayor a 100 también frenan el alta: nunca se manda una línea sin el tope que escribiste. Si el servidor rechaza una línea, el aviso nombra la línea como la ves en pantalla. Al crear, vuelve al listado y muestra «Tactical creado: …». **Cancelar** pregunta antes de descartar lo cargado.

### Grupos de productos

Las campañas de sell out alcanzan productos a través de **grupos**. En la pestaña **Grupos** se listan todos, con su descripción, sus filtros, cuántos productos alcanzan hoy y qué campañas los usan (las anuladas y las pendientes de aprobación se cuentan aparte).

- **Nuevo grupo** pide nombre y descripción; después se le agregan filtros.
- **Editar** abre el panel lateral: ahí se cambia el nombre o la descripción (**Guardar nombre**), se agregan filtros y se quitan.
- Cada **filtro** es una fila con marca, categoría, subcategoría y/o un producto (buscado por código o descripción). Un producto entra en el grupo si cumple **alguna** fila; dentro de una fila tiene que cumplir **todos** los campos elegidos. Un grupo sin filtros no alcanza productos.
- Después de cada cambio se vuelve a contar cuántos productos alcanza el grupo.
- Cambiar los filtros de un grupo cambia los productos que alcanzan las campañas que lo usan (ver abajo: las aprobadas vuelven a pendiente de aprobación).
- Si una campaña **activa** usa el grupo, **Agregar filtro** y **Quitar** no guardan enseguida: primero el panel avisa cuántos productos alcanza el grupo antes y después del cambio (por ejemplo, "Productos alcanzados: 42 → 30."). **Confirmar cambio** lo guarda; **Cancelar** no cambia nada.
- Los filtros de un grupo son el alcance de las campañas y los offsets de ganancia que lo usan, y el alcance es plata: cambiar un filtro (agregarlo, quitarlo o reemplazarlos) vuelve a **Pendiente de aprobación** cada campaña y cada offset **aprobados** que usan el grupo, y dejan de aplicar hasta que los aprueben de nuevo. Si la campaña es una línea de un tactical, vuelve a pendiente el tactical entero. Antes de guardar, el panel avisa cuántos vuelven a pendiente (por ejemplo, "3 campañas aprobadas vuelven a pendiente." o "1 campaña aprobada vuelve a pendiente.", y también los offsets, si hay) y espera **Confirmar cambio**. Mientras estén pendientes no aplican. Lo que ya estaba pendiente queda igual. Reemplazar los filtros por los mismos no cambia nada.
- Sin campañas activas ni cargas aprobadas que usen el grupo, el cambio se guarda enseguida.
- En el panel, cada campaña que usa el grupo dice si está **Activa**, **Pendiente de aprobación** o **Anulada**.
- **Eliminar grupo** no se puede en estos casos, y el mensaje dice por qué:
  - Lo usa una campaña activa: el mensaje la nombra; hay que quitar el grupo de la campaña antes.
  - Solo lo usan campañas anuladas: el mensaje las nombra. El grupo queda guardado porque es parte del historial de esas campañas.
  - Lo usa un offset, o tiene consumo de offsets registrado (lo que esos offsets ya aplicaron en ventas).
- **Borrar seleccionados** borra varios grupos a la vez: marcá la casilla de cada uno (la del encabezado marca todos) y confirmá. Se borran los que se pueden borrar; los demás se quedan, y el aviso dice cuántos se borraron y, para cada uno de los que quedaron, el mismo motivo que daría **Eliminar grupo**.
- Con el permiso para ver grupos (grupos.ver) pero sin el de edición de constantes, la pestaña es de lectura: no aparecen **Nuevo grupo**, **Editar** ni las casillas.

### Bonos de marca: base del bono

Al crear un bono de marca, **Base del bono** define cómo se calcula. Se elige una sola vez: después de guardarlo no se cambia.

- **Sobre facturas**: paga por las unidades facturadas de la marca, en el rango de fechas de factura del proveedor.
- **Sobre el costo de la venta**: para operaciones viejas que no tienen la factura cargada. Va en pesos sobre el costo de cada venta, y alcanza una **Marca**, una **Categoría** o algunos **Modelos**. Las fechas **Venta desde** y **Venta hasta** son fechas de venta, no de factura. En **Forma del monto** se elige **% del costo de la venta** o **Monto total**.
- **Monto total** (solo sobre el costo de la venta): por ahora no se puede cargar uno nuevo. Un bono nuevo sobre el costo de la venta va siempre como **% del costo de la venta**: **Forma del monto** no ofrece **Monto total**, y al editar uno por porcentaje tampoco. Un bono que ya era por monto total se sigue editando como antes: un importe en pesos (ARS) que se reparte entre los productos del bono según **Repartir el monto total**: **Partes iguales por modelo**, **Según unidades vendidas** o **Proporcional al costo**. No lleva topes ni valores propios por modelo: el total es el tope. Si el total es cero o negativo, el bono no se guarda y el panel muestra el motivo. Al abrir el bono, la sección **Reparto del monto total** muestra la parte de cada producto (código, producto y monto) en **Partes iguales por modelo** y **Proporcional al costo**; en **Según unidades vendidas** dice que el total sigue las unidades vendidas en las fechas del bono. Cargar o editar un bono pide `sell_in.gestionar`, sin restricción de marca, así que el criterio está disponible para todo el que puede editarlo.
- **Incluye IVA** (solo sobre el costo): tildado, el porcentaje cargado incluye IVA y se divide por el IVA de cada producto (por ejemplo, 3 % en un producto con IVA 10,5 % queda 2,71 %). Sin tildar, el porcentaje se usa tal cual. En un **Monto total**, tildado significa que el total incluye IVA: a la parte de cada producto se le descuenta su IVA. Esta casilla sí se puede cambiar después.

> Cuando se carga la factura de una operación, el sell in de esa factura toma sus unidades y el bono sobre el costo deja de aplicarse a ellas: no se cuenta dos veces.

**Marca con categoría:** una línea por marca de sell in con categoría, cargada en un tactical, se lista como «Marca TP-LINK · Routers» y alcanza solo los productos de la marca en esa categoría. Al abrirla, debajo de la marca dice «Solo la categoría Routers de la marca (se elige en el tactical).». Editarla desde acá conserva la categoría; la categoría se elige o se cambia solo en el tactical.

### Bonos de marca: acumulables o no

**Acumulable con otros bonos** viene tildada. Tildada, el bono se suma a los otros bonos que cobran sobre la misma unidad. Sin tildar, el bono no cobra sobre las unidades que ya cobró un bono anterior (creado antes), y los bonos posteriores tampoco cobran sobre las suyas. Se puede cambiar al editar el bono.

### Lotes de un producto

Los lotes de sell in se retiraron: el costo es el **costo SI**. El sell in baja el costo SI a través de las facturas de compra de su período y del stock que el producto tenía disponible el primer día del bono (esas unidades cuentan para su tope antes que las facturas, y suman a lo que **Usó**), y las ventas ya no toman unidades de ningún lote. Por eso ya no está la pestaña **Historial de lotes sell in** en la información detallada del producto de **Productos**, ni la tarjeta de lotes en el panel del producto de **Publicaciones ML**.

Para ver el costo de un producto, mirá su costo SI: la columna **Costo SI** de **Productos** (con el mouse encima, desde cuándo rige) y la fila **Costo SI** de la información detallada del producto. Ver **Productos → Filtros y columnas**.

> Un sell in o un sell out se puede dejar afuera para un producto puntual: en **ABM de productos**, en la ficha del producto, **Pisar costo SI** permite destildar una forma de carga o un tipo de campaña entero, o una línea o una campaña en particular. Lo destildado no aplica a ese producto mientras rija el override (un sell in no baja su costo SI; un sell out no cuenta sus ventas ni usa su tope con ellas, y esas ventas no figuran como pendientes de base). Ver **ABM de productos → Pisar el costo SI**.

### Pestaña Productos

La pestaña **Productos** ya no está: listaba los productos con unidades en lotes, con su modo de costo y su sell in por unidad, y los lotes y los modos se retiraron. Un link viejo a esa pestaña abre **Tacticals**. El costo de cada producto es su costo SI (ver **Lotes de un producto**).

### Modo de costo de un producto

Los modos de costo (**FIFO**, **Ponderado (PPP)**, **Último precio** y **Manual**) y el modo por defecto se retiraron con los lotes: el costo es el costo SI, el mismo cálculo para todos los productos. La sección **Modo de costo** ya no se muestra en ninguna pantalla. Para ver el costo de un producto, mirá su costo SI (ver **Lotes de un producto**).

### Compras a revisar

La pestaña **Compras a revisar** lista las compras cuyo precio por unidad parece un error de carga y por eso quedaron **fuera del costo SI**. Una compra queda fuera cuando su precio neto, en la moneda del costo del producto, es menor a 1/10 o mayor a 10 veces la referencia. La referencia es el costo SI del producto justo antes de esa factura, o su costo de lista si todavía no tiene costo SI. El número al lado del nombre de la pestaña cuenta las compras pendientes.

Cada fila muestra:

- el producto y la factura, con su fecha y cantidad;
- el precio por unidad tal como figura en la factura (por ejemplo, ARS 15,14) y, debajo, convertido a la moneda del costo con el tipo de cambio de la factura (USD 0,00971 a TC 1.560);
- la referencia (**costo SI** o **costo de lista**) y, debajo, cuánto se aparta el precio de ella, por ejemplo "1/1.395 de la referencia";
- el **Estado**: **Pendiente**, **Excluida** o **Aceptada**, con quién la revisó y cuándo.

Con **Estado**, arriba de la tabla, se elige qué compras ver: **Pendientes** (por defecto), **Excluidas**, **Aceptadas** o **Todas**.

Mientras una compra está pendiente o excluida, el costo SI sigue con el promedio de antes, como si esa factura no existiera para el costo (el stock sí la cuenta). Para decidir:

- **Aceptar**: el precio es real. La compra entra al promedio y se recalcula la historia del producto desde esa factura, con sus ventas y markups.
- **Mantener excluida**: el precio es un error. La compra sigue fuera del promedio.

Las dos piden confirmar y aceptan una nota opcional. Se puede cambiar de opinión después: una compra aceptada ofrece **Mantener excluida**, y una excluida ofrece **Aceptar**.

Si la factura se corrige en el sistema de gestión, el costo SI la vuelve a evaluar solo en el próximo recálculo. Si el precio nuevo es normal, sale de la lista y entra al promedio. Si sigue fuera de rango, vuelve a **Pendiente** para una nueva revisión.

Permisos: ver la pestaña pide `sell_in.ver`. Aceptar o mantener excluida pide además `costo_si.revisar`; sin ese permiso, la lista se ve sin los botones.

### Detalle de una compra de sell in

Al abrir una compra de sell in, su panel muestra el monto y, debajo, sus líneas.

- **Monto**: se muestra en la moneda en que se cargó. Una compra que sale de un **%** sobre una factura está en la moneda de esa factura (una factura en pesos da una compra en pesos). Si la compra está en pesos, debajo dice su equivalente en dólares y a qué tipo de cambio, por ejemplo `USD 250,62 a TC 1.570`, para que el costo en dólares se vea siempre en dólares.
- **Líneas**: cada producto encabeza su línea, con su código, y debajo van cinco números:
  - **Unid.**: las unidades de la factura.
  - **Costo antes** (tachado): el precio por unidad de la factura.
  - **Sell in unit.**: lo que el sell in descuenta de cada unidad.
  - **Costo después**: el precio de la factura menos el sell in. Con 200 unidades y un 1 %, cada unidad cuesta un 1 % menos que en la factura.
  - **Monto asignado (total línea)**: el sell in de toda la línea (unidades × sell in por unidad). Es el total, no el valor por unidad.
  - En una compra en pesos, cada uno de estos montos (costo antes, sell in unit., costo después y total) lleva debajo su equivalente en dólares al tipo de cambio de la compra, por ejemplo `$ 26.856,90` con `USD 17,00 a TC 1.580` debajo.

Lo que generó un bono (su panel y la columna **Avance** de su tactical) se muestra en cada moneda en que lo generó, unido con «y» si son dos, por ejemplo `USD 11.648,08 y ARS 1.200,00`.

### Bonos de marca: monto a cobrar

El panel de un bono sobre el costo de la venta empieza con la sección **Monto a cobrar**, arriba de la definición, con la tabla **Monto a cobrar del bono**: cuánto compraste en el período y cuánto le corresponde cobrar a la marca. Las columnas son **Moneda**, **Unidades**, **Total comprado** y **Monto a cobrar** (total comprado por el % del bono).

- **Facturas del período**: solo las facturas de compra cuya fecha cae dentro del rango del bono y a las que el bono aplica.
- **Notas de crédito**: las notas de crédito del proveedor del mismo período se restan, por eso salen en negativo (por ejemplo `−USD 720,00`).
- **A cobrar**: facturas menos notas de crédito. Es lo que corresponde que paguen.
- **Stock en depósito al inicio (informativo, no se cobra)**: aparte, con una línea que lo separa, el stock que el producto tenía el primer día del bono, con su total y el monto que daría. No se suma a **A cobrar**: no todo ese stock aplica.
- Cada parte tiene una fila por moneda del producto (por ejemplo **USD**) y una fila **En pesos** con todo pasado a pesos, cada factura a su propio tipo de cambio. Las monedas nunca se suman entre sí. Una parte sin datos muestra «—».
- Los bonos de compras (los que generan compras) no muestran esta tabla.
- Debajo de la tabla, **Efecto en el costo SI (no es lo que nos deben)** dice cuánto bajó el bono el costo de las ventas, separado en lo que vino de las facturas del período y lo que vino del stock al inicio. Una moneda sin monto no aparece (no se ve «$ 0,00»).
- La descripción del bono dice que se aplica a las facturas de compra de la marca (o categoría, o modelos) con fecha dentro del período, que el proveedor paga el porcentaje del total comprado neto de notas de crédito, y que el stock en depósito al inicio se muestra aparte y no se cobra.
- En la lista de **Tacticals**, la fila de un tactical con un bono de % sobre el costo dice **A cobrar** con el neto de arriba (no lo descontado del costo SI), y su línea muestra además el equivalente en pesos y lo comprado. Los indicadores de pendiente y cobrado suman ese mismo neto, por moneda.
- El panel lateral se puede achicar o agrandar arrastrando su borde, como en Publicaciones ML; el ancho queda guardado en el navegador.

### Campañas de sell out: tipos

Al crear o editar una campaña se elige el **Tipo**:

- **Por unidad**: un monto por cada unidad vendida. Puede tener **Montos por producto** y topes de unidades y de monto.
- **Porcentaje**: un porcentaje del costo o del precio neto de cada venta, con topes opcionales.
- **Monto total**: un único importe para toda la campaña, que suma una sola vez al total. No lleva topes: el monto total es el tope. Puede ser **negativo**: en ese caso descuenta de la ganancia y la lista lo muestra resaltado como **Deducción de ganancia**.

**Combos en sell out:** la venta de un combo (por ejemplo una notebook con -WH) cuenta para las campañas de **cada componente**, como si se hubiera vendido cada uno por separado: la cantidad vendida por la cantidad de ese componente en el combo, una fila por componente. En una campaña por **Porcentaje**, a cada componente le toca la parte del precio (o del costo) del combo proporcional a su costo dentro del combo; si algún componente no tiene costo cargado, el combo se reparte en partes iguales por unidad. El combo nunca cuenta como producto propio, aunque un grupo lo alcance. Lo mismo vale para los bonos de marca por % del costo de la venta.

**PCs en sell out:** una PC (un combo de la categoría PC, la misma regla de **Auditoría de stock**) es un producto propio: su venta cuenta para las campañas de sell out que alcanzan a la PC, no para las de sus componentes. Los demás combos siguen como arriba. Una campaña o un producto se recalcula entero (con sus ventas pasadas) cada vez que vuelve a la cola, por ejemplo con cualquier venta nueva de su alcance: desde ese momento las ventas pasadas de las PCs quedan con esta regla. El sell in de una PC no va por venta: está en su costo SI, con las facturas de compra de la PC.

### Reparto del monto total

Una campaña por **Monto total** muestra, al abrirla con **Ver campaña**, la sección **Reparto del monto total**. Ahí se ve cómo se reparte el monto entre los productos de la campaña. **Criterio** dice cómo se repartió:

- **Partes iguales por modelo**: el total se reparte en partes iguales entre los productos que tuvieron ventas en las fechas de la campaña; un producto sin ventas no recibe parte (lo que no vendió lo vendió otro). Mientras el rango no terminó, el reparto es **provisional**: se hace entre los que vendieron hasta hoy y la sección lo avisa. Se recalcula solo con cada venta o devolución de esas fechas, también si llega después de que termine el rango; al terminar queda entre los productos que vendieron. Si ninguno vendió, todo el monto queda **Sin asignar**.
- **Según unidades vendidas**: cada unidad vendida en las fechas de la campaña recibe la misma parte. Es dinámico: el reparto sigue las ventas y las devoluciones que van entrando en esas fechas, y nunca pasa el total.
- **Proporcional al costo**: el total se reparte según el costo de cada producto, solo entre los productos que tuvieron ventas en las fechas de la campaña. Las partes por costo que muestra la tabla se fijan al repartir y son de referencia: la de un producto sin ventas se reparte entre los que vendieron. Igual que en partes iguales, es **provisional** hasta que termina el rango y se recalcula solo con cada venta o devolución de esas fechas.
- **Manual**: quien reparte elige a qué productos y cuánto a cada uno.

Dentro de cada producto, su parte se distribuye entre sus ventas en las fechas de la campaña. Al **Renovar** una campaña repartida por criterio, la copia muestra **Reparto:** con ese criterio y se vuelve a repartir igual al guardarla; una repartida a mano copia sus partes como siempre.

- **Repartir por criterio**: quien gestiona campañas (`sell_out.gestionar`, o un administrador), sin restricción de marca, elige el criterio en **Repartir según** y toca **Ver reparto**. La vista previa muestra cada producto con sus unidades vendidas hasta hoy y su monto, y lo **Sin asignar**. **Aplicar reparto** lo guarda y reemplaza el reparto actual; **Cancelar** no guarda nada. Un PM que solo tiene `sell_out.repartir` no ve esta opción, porque el reparto por criterio alcanza a productos de todas las marcas: sigue repartiendo a mano los productos de sus marcas, salvo en una campaña ya repartida por criterio, que ve solo para consultar.

- **Quién puede repartir a mano**: el PM, sobre los productos de sus marcas, y quien gestiona campañas. Los demás ven el reparto sin poder cambiarlo. En el reparto, un PM ve solo los productos de sus marcas. Lo asignado a productos de otras marcas no se ve ni se cambia, pero se respeta al guardar y cuenta en **Asignado** y **Sin asignar**.
- **Cómo se reparte**: en **Agregar producto** se busca el producto por código o descripción. En su fila se elige **%** (un porcentaje del monto total) o **Monto fijo**, y se escribe el valor. Un monto fijo lleva el mismo signo que el total: en una deducción, también va en negativo. Un **%** siempre se escribe en positivo.
- Debajo de las filas se ven al momento lo **Asignado** y lo **Sin asignar** con los cambios, antes de guardar (marcados **aprox.** cuando incluyen productos de otras marcas que no ves). **Guardar reparto** los guarda y el criterio pasa a **Manual**. Si el reparto supera el monto total, o un monto fijo no tiene el signo del total, el panel lo dice y no guarda.

Arriba de la sección, la campaña muestra:

- **Asignado**: la suma de lo que se le dio a cada producto.
- **Asignado sin ventas**: la parte de lo asignado que fue a productos sin ventas en las fechas de la campaña.
- **Sin asignar**: lo que todavía no se le dio a ningún producto (monto total menos lo asignado, con el mismo signo).
- **Sin asignar (producto excluido)**: aparece solo si un producto del reparto tiene la campaña destildada en su override del costo SI (**ABM de productos → Pisar el costo SI**). Su parte no se le da a nadie: no pasa a los otros productos (sus partes cargadas a mano no cambian) y suma en los totales de Métricas ML igual que **Sin asignar**, en la fecha de fin de la campaña.

Con **Incluye IVA** tildado, el IVA se descuenta con el IVA de cada producto en el momento en que el monto se le asigna: cada producto usa el suyo, aunque sean distintos. Por eso lo asignado a productos sin ventas ya se ve sin IVA, y lo **Sin asignar** se ve tal como se cargó, con IVA, con la aclaración **con IVA: se descuenta al asignarlo a un producto**. Sin tildar, todo se usa tal como se cargó. Al pasar el mouse sobre **Sin asignar** se ve esta regla.

Lo sin asignar (y lo asignado a productos sin ventas) no se pierde: suma en los totales de **Métricas ML** (el sell out que muestra la tarjeta **Total Gauss**, el total c/ SO y una línea final del CSV) cuando el período incluye el día que termina la campaña, no en la fila de ningún producto. Con filtros (marca, categoría, producto, etc.) cuenta solo si la campaña alcanza alguno de los productos filtrados. Si el reparto guardado no se puede calcular, la sección dice por qué y no suma nada.

### Tacticals

Un **tactical** es un programa de una marca: sell in baja el costo, sell out suma a la ganancia. Cada tactical tiene una o varias marcas adjuntas para poder filtrarlo por marca, y una o más líneas (productos, una marca, una categoría o, en sell in, una factura) con su monto y sus topes.

- **Aprobación**: todo tactical nuevo queda **Pendiente de aprobación** y no aplica a ninguna venta (no baja costos ni suma a la ganancia) hasta que alguien con el permiso **Aprobar tacticals** (tacticals.aprobar) lo aprueba. Ese permiso no viene con ningún rol: se da por usuario. Quien lo cargó también lo puede aprobar si tiene el permiso. Al aprobarlo se aplican todas sus líneas juntas, también a lo ya vendido dentro de sus fechas, y queda registrado quién lo aprobó y cuándo.
  - Si editás un tactical aprobado y cambiás montos, porcentajes, topes, fechas, alcance o base, vuelve a **Pendiente de aprobación** y deja de aplicar hasta que lo aprueben de nuevo. Cambiar solo el nombre, la nota o la cobranza no lo saca de aprobado.
  - Los tacticals que ya existían antes de la aprobación quedan aprobados, sin aprobador.
  - Los bonos, compras y campañas que se cargan sueltos (fuera de un tactical) siguen la misma regla. Su panel dice «Pendiente de aprobación» y, con el permiso, tiene **Aprobar**. Una línea de un tactical se aprueba desde su tactical.
  - Con **Estado** en **Pendientes de aprobación**, debajo de los tacticals pendientes aparece **Cargas sueltas pendientes de aprobación**: los bonos, compras y campañas cargados sueltos que esperan aprobación, con su tipo, marca, vigencia, moneda y quién los cargó. **Aprobar** (o **Ver**, sin el permiso) abre su panel, donde se aprueba. Las compras que genera un bono no aparecen: siguen a su bono.
  - Los offsets viejos que se pasan a campañas o bonos con la migración de offsets también quedan **Pendientes de aprobación** y aparecen ahí. Lo que la migración ya había pasado antes no cambia. Si un offset ya está cargado a mano como bono, aunque ese bono esté pendiente de aprobación, la migración no crea otro: lo informa como «ya cargado a mano como bono #N». Un offset que todavía está pendiente de aprobación no se migra: el reporte lo informa como «pendiente de aprobación» y se migra en una corrida posterior, una vez aprobado (si es de un grupo, el grupo entero espera).
  - Los **offsets de ganancia** que se cargan nuevos (desde la pantalla de offsets) también quedan pendientes: no suman a la rentabilidad ni registran consumo de topes hasta que los aprueben, y aparecen ahí como **Offset de ganancia**. No tienen panel: con el permiso, **Aprobar** pide confirmación ahí mismo; sin el permiso no tienen botón. Si a un offset aprobado le cambiás monto, porcentaje, fechas, topes, canales o alcance, vuelve a quedar pendiente; cambiar solo la descripción no. Cambiar los filtros del grupo de un offset (en la pestaña **Grupos**) también lo vuelve a pendiente, igual que a las campañas aprobadas que usan ese grupo. Los offsets que ya existían siguen aplicando. En la pantalla de offsets, un offset pendiente muestra **Pendiente de aprobación** en su fila; al crear uno, un aviso dice que queda pendiente, y al editar uno aprobado, que cambiar lo que aplica lo vuelve a pendiente.
- La pestaña **Tacticals** la ve todo el que entra a la página, salvo que el servidor todavía no tenga tacticals o que no tengas permiso para ver ninguno. Al lado del nombre dice cuántos tacticals vigentes hay.
- **Nuevo tactical** (arriba a la derecha, en la pestaña Tacticals) abre la pantalla **Nuevo tactical**, donde elegís si es sell in o sell out. Aparece si podés gestionar sell in o sell out (sell_in.gestionar o sell_out.gestionar). Al crear o cancelar volvés a la pestaña Tacticals.
- Filtros:
  - **Tipo**: Todos, Sell in o Sell out.
  - **Marca**: muestra los tacticals que tienen esa marca entre las suyas.
  - **Moneda**: ARS o USD, la moneda del tactical.
  - **Contiene**: Todas (al abrir), Productos, Marca, Categoría o Factura. Muestra los tacticals que tienen al menos una línea de ese tipo; un tactical con líneas de varios tipos aparece en cada uno.
  - **Estado**: Vigentes (al abrir), Vencidos, Anulados o **Pendientes de aprobación** (los que esperan que alguien los apruebe). Vigentes no incluye los pendientes.
  - **Cobranza**: Todos (al abrir), Pendientes de cobro (sin cobro cargado) o Cobrados.
  - **Vigencia**: Desde y Hasta.
  - **Buscar**: por nombre o referencia.
  - **Producto**: escribí el código o parte de la descripción (sin importar mayúsculas) y muestra los tacticals con alguna línea que alcance ese producto: porque lo tiene cargado, por su **marca**, por su **categoría** o por una **factura** donde está facturado. Por ejemplo, `RE200` trae también los tacticals cargados solo por la marca TP-Link. Si el texto coincide con varios productos, trae los tacticals de cualquiera de ellos.
  - **Limpiar filtros** vuelve a los vigentes de todas las marcas, con Cobranza en Todos y sin Contiene ni Producto.
- Arriba de la lista, **Pendientes de cobro** y **Cobrados** dicen cuántos tacticals hay de cada uno y su monto por moneda: lo que generaron sus líneas (el mismo monto que muestra **Avance**) **de** su tope, por ejemplo `ARS 4.380.250 de 6.000.000`. El tope es la suma de los topes de monto de las líneas; en una línea de **Monto total**, el total es su tope. Las líneas sin tope de monto no suman al tope; si en una moneda hay líneas con y sin tope, el tope se muestra aparte, por ejemplo `ARS 900 · tope 500 (líneas con tope)`, porque lo generado incluye también las líneas sin tope. Además, **N sin tope** dice cuántos tacticals no tienen tope de monto en ninguna línea. Cuentan todos los tacticals que cumplen los otros filtros (no solo la página que estás viendo); el filtro **Cobranza** no los cambia. No cuentan los tacticals ni las líneas pendientes de aprobación, porque todavía no aplican.
- Al lado, **N pendientes de aprobación** dice cuántas cargas esperan aprobación: los tacticals pendientes que cumplen los otros filtros (con cualquier **Estado**) más los bonos, compras, campañas y offsets de ganancia cargados sueltos. Al tocarlo, **Estado** pasa a **Pendientes de aprobación**.
- Columnas:
  - **Nombre**, con la referencia debajo.
  - **Tipo**, **Marca** (todas las del tactical, separadas por coma), **Vigencia** y **Líneas**.
  - **Avance**: unidades usadas sobre la suma de los topes de unidades de sus líneas, con la barra, y debajo el monto usado. El monto dice «de» el total solo cuando todas las líneas tienen tope de monto.
  - **Estado**: Pendiente de aprobación, Vigente, «Vence en N días» (cuando faltan 7 días o menos), «Vence hoy» (el último día), Vencido o Anulado. Un tactical aprobado dice debajo «Aprobado por … el dd/mm/aaaa».
  - **Cobranza**: «Pendiente», o «Cobrado» con la fecha en que se cobró.
  - Un tactical con todas sus líneas por factura dice «Por factura» en **Vigencia** y queda Vigente hasta que se anule.
  - Un tactical con una línea por factura que todavía espera su factura dice «Esperando factura» en **Estado** hasta que Compras la vincula.
- La flecha de cada fila muestra sus líneas:
  - **Qué incluye**: los productos, o la marca, la categoría o la factura. Una línea de factura dice qué facturas del pedido cubre: «Todas las facturas» o sus números.
  - **Monto**: por unidad, porcentaje o monto total. **Por producto** es una línea de factura por unidad, con el monto en cada producto.
  - **Tope unidades**, **Usadas**, **Tope monto** y **Usado**.
  - **Avance**: la barra del tope de unidades o, si no tiene, del tope de monto. Al llegar al tope dice «Tope alcanzado».
  - **Ver ventas** abre al costado lo que cargó esa línea, solo para mirar. En una línea de sell out es su campaña, con la lista de ventas que acreditó. En sell in es su bono, con las unidades de sus facturas y lo que descontó del costo SI, o su compra, con el costo de cada producto antes y después. Desde ahí no se edita ni se anula: eso se hace con **Editar** o **Anular** en el tactical.
- Si podés gestionar ese tipo de tactical (sell_in.gestionar o sell_out.gestionar), la columna **Cobranza** tiene **Cargar cobro** (o **Editar cobro**, si ya está cobrado). Un tactical **Pendiente de aprobación** muestra el botón deshabilitado, y al pasar el mouse dice «Se aprueba antes de cobrar»: primero hay que aprobarlo. Si volvió a pendiente con un cobro ya cargado, el cobro queda guardado, pero no se puede editar hasta que lo aprueben de nuevo. Abre debajo de la fila el cuadro **Cobranza**:
  - **Fecha de cobro**: el único dato obligatorio.
  - **Medio**: **Nota de crédito** pide el **Número de NC**; **Fondo en distribuidor** pide el **Distribuidor**; **Otro** pide un **Detalle**.
  - **Observaciones**: texto libre.
  - **Documentos**: con cualquier medio (o sin medio), **Subir documentos** adjunta la NC u otro comprobante: imágenes (JPG, PNG, WebP) o PDF, varios a la vez (hasta 10, de hasta 10 MB cada uno). Se suben en el momento, sin esperar a **Guardar**. Cada documento tiene **Ver** (lo abre en otra pestaña), **Descargar** y **Eliminar** (pregunta «¿Eliminar?» en la misma fila: **Sí, eliminar** o **No**). Los archivos se suben de a uno: mientras tanto cada uno dice **Esperando** o **Subiendo…**. Un archivo que no es imagen ni PDF, o que pesa demasiado, queda en la lista con el motivo (la **X** lo quita) y los demás se suben igual. Los documentos son del tactical: **Deshacer cobro** no los borra.
  - **Tipo de cambio del cobro**: ya no se pide. Solo pasaba a pesos el sell in que se descontaba en cada venta, y eso ya no pasa (el sell in baja el costo SI a través de sus facturas). Un tipo de cambio que ya estaba cargado queda guardado y se sigue viendo.
  - **Guardar** lo marca «Cobrado» con esa fecha. **Deshacer cobro** borra el cobro y el tactical vuelve a «Pendiente». **Cancelar** (o Escape) cierra sin guardar.
- **Pago verificado**: un cobro que alguien revisó y dio por bueno se pinta de **verde** en la columna **Cobranza**, y al pasar el mouse dice quién lo verificó y cuándo, por ejemplo «Verificado por Alejandro el 10/11 12:05». Lo ve todo el que ve la lista. Quien tiene el permiso **Verificar pagos de tacticals** (tacticals.verificar_pagos, que viene con el rol ADMIN) ve además el check **Verificado** debajo de cada cobro cargado: marcarlo lo pinta de verde y desmarcarlo lo saca. Cada cambio queda en la auditoría con quién lo hizo y cómo estaba antes. Si alguien **edita** un cobro verificado (cambia la fecha, el medio, el número de NC u otro dato) y guarda, o **sube o borra un documento** del cobro, el cobro deja de estar verificado y hay que volver a verificarlo; queda en la auditoría como desmarcado por edición. **Deshacer cobro** borra también la verificación.
- Con el permiso **Aprobar tacticals**, un tactical pendiente tiene **Aprobar** en el botón de acciones (⋮), aunque no puedas gestionar ese tipo. Pide confirmación y, al aprobarlo, el tactical y todas sus líneas empiezan a aplicar.
- Si podés gestionar ese tipo de tactical (sell_in.gestionar o sell_out.gestionar), cada fila tiene el botón de acciones (⋮) al final:
  - **Editar** (en tacticals no anulados) abre **Editar tactical**: la misma pantalla de **Nuevo tactical**, con todo cargado (tipo, datos, fechas, líneas, montos, topes y facturas). Podés cambiar cualquier cosa, también el tipo: si se cargó un sell out y era sell in, se corrige ahí. **Guardar cambios** pide confirmación: el tactical se vuelve a cargar como si lo crearas de cero y lo que ya aplicó (el cuadro dice cuánto y en cuántas unidades) se recalcula con los datos nuevos, también lo ya vendido. Si cambiás el tipo, la moneda o el tipo de cambio de un sell out con el tipo de cambio al cobro ya cargado, ese tipo de cambio se descarta y hay que cargarlo de nuevo. Una fecha hasta que no cambiás puede quedar en el pasado; si la cambiás, no puede quedar antes de hoy. Una línea de factura con monto total que no cambia conserva su compra; si su compra ya se usó en un modo de costo manual, esa línea no se puede cambiar ni quitar. El cambio queda en la auditoría.
  - En un tactical **Cobrado**, **Editar** cambia solo el nombre, la nota, la fecha hasta y los topes de cada línea (para cambiar montos o líneas, primero **Deshacer cobro**). La fecha hasta no puede quedar antes de hoy ni antes de la fecha desde, y un tope no puede quedar debajo de lo que la línea ya usó (cada línea muestra «Ya usó N u · monto»); con un tope por tienda, debajo de lo que usó la tienda o canal que más usó. Un tope vacío lo saca. Una línea de monto total no lleva topes. Un tactical por factura no tiene fecha hasta para editar, y en uno mixto la fecha hasta no mueve las líneas por factura. El cambio pasa a las campañas y bonos del tactical y queda en la auditoría.
  - **Renovar** abre **Nuevo tactical** con todo lo del tactical cargado: tipo, datos, líneas, montos y topes. Las fechas quedan vacías para que elijas las nuevas. **Crear tactical** crea un tactical NUEVO y el anterior queda como estaba. Una línea por factura vuelve sin la factura, porque esa factura ya tuvo su bono: elegí la nueva o eliminá la línea. Si era por unidad, el monto se carga de nuevo en cada producto de la factura nueva. Una línea de monto total vuelve con su criterio de reparto; en sell in en USD, con el importe en USD que se cargó (no con el total en pesos).
  - **Anular** (en tacticals no anulados) pide confirmación y dice qué se revierte. En sell out, sus campañas dejan de acreditar y se recalculan las ventas que alcanzaban. En sell in, sus bonos dejan de aplicarse y se anulan las compras que generaron: las ventas que tomaban pasan a las compras siguientes. Podés dejar un motivo, que queda en la auditoría. Anula el tactical con todas sus líneas y no se puede deshacer.

## Filtros y columnas

En el **celular**, en **Tacticals** queda a la vista la búsqueda por nombre o referencia y los demás filtros se abren con **Filtros**, que muestra cuántos hay puestos. En las tablas, el nombre queda siempre a la vista mientras las corrés de costado; tocá una fila para verla completa, con sus botones. En **Nuevo tactical**, el buscador de productos ocupa la pantalla, con **Agregar a la línea** a la vista.

Los selectores de marca no ofrecen marcas sin ningún producto en stock, salvo que estén en **Admin → Marcas sin stock**. La marca ya cargada en un registro se sigue viendo al editarlo.

Tacticals: tipo, marca, moneda, contiene (tipo de línea), estado, cobranza, vigencia, búsqueda y producto; columna Cobranza (Pendiente o Cobrado con la fecha). Grupos: nombre, filtros, productos alcanzados y campañas que lo usan.

## Botones y acciones

- **Nuevo tactical** (pestaña Tacticals): abre **Nuevo tactical** (según permiso).
- **Nuevo grupo**: crea un grupo (según permiso).
- **Crear tactical**: crea el tactical con todas sus líneas; **Cancelar** lo descarta después de confirmar.
- **Aprobar** (acciones de una fila pendiente de Tacticals, en el panel de un bono, compra o campaña cargados sueltos, o en la fila de un offset de ganancia en **Cargas sueltas pendientes de aprobación**): después de confirmar, empieza a aplicar (permiso tacticals.aprobar).
- **Editar** (acciones de una fila de Tacticals): abre **Editar tactical** con todo cargado; **Guardar cambios** lo vuelve a cargar con los datos nuevos, después de confirmar. En un tactical cobrado también abre **Editar tactical** con todos los campos, con un aviso arriba: se guardan el nombre, la nota, la fecha hasta y los topes (sin confirmación, no se recalcula nada); para cambiar montos o líneas, primero deshacé el cobro.
- **Renovar** (acciones de una fila de Tacticals): abre **Nuevo tactical** cargado con ese tactical, con fechas nuevas por elegir, sus tiendas y su modo de tope.
- **Anular** (acciones de una fila de Tacticals): anula el tactical con todas sus líneas, después de confirmar.
- **Cargar cobro** / **Editar cobro** (columna Cobranza de una fila de Tacticals): abre el cuadro **Cobranza**; **Guardar** lo marca cobrado y **Deshacer cobro** lo vuelve a pendiente (según permiso).
- **Ver ventas** (en cada línea de un tactical): abre al costado lo que cargó esa línea, solo para mirar.
- **Actualizar**: recarga datos.

## Preguntas frecuentes

**¿Dónde quedaron las pestañas Sell in y Sell out?**
Todo está en **Tacticals**: elegí **Sell in** o **Sell out** en **Tipo**.

**¿Dónde quedó la pestaña Programas?**
Ya no está: el tactical es el programa de la marca, así que todo se ve en **Tacticals**. Las campañas que tenían programa no cambian: siguen acreditando igual.

**¿Por qué no veo la pestaña Grupos?**
Pide el permiso para ver grupos (grupos.ver); el de edición de constantes no alcanza. Pedíselo a un administrador.

**¿Por qué veo la pestaña Grupos pero no puedo crear, editar ni borrar?**
Eso pide además el permiso de edición de constantes (config.editar_constantes), el mismo que gestionar offsets. Pedíselo a un administrador.

**¿Por qué no puedo eliminar un grupo?**
Lo usa una campaña de sell out, un offset, o tiene consumo de offsets registrado. Si lo usa una campaña activa, el mensaje la nombra: quitá el grupo de esa campaña y volvé a intentar. Si solo lo usan campañas anuladas, el grupo queda guardado porque es parte de su historial.

**¿Qué diferencia hay entre sell in y sell out?**
Sell in baja el costo de la compra; sell out suma ganancia por campaña (o la descuenta, si es un monto total negativo).

**¿Por qué no puedo cambiar el reparto de una campaña?**
Repartir pide permiso de reparto (lo tienen los PM y los administradores) o de gestión de campañas, y la campaña tiene que estar activa. Un PM solo puede repartir productos de sus marcas.

**¿Qué monto suman Pendientes y Cobrados?**
Lo que generaron las líneas de esos tacticals aprobados, por moneda (los pendientes de aprobación se cuentan aparte, en **N pendientes de aprobación**): el mismo monto de la columna **Avance**, seguido de **de** y la suma de sus topes de monto en esa moneda. Un % sin tope de monto suma en la moneda del costo de sus productos, y una línea de factura en la moneda de cada factura, así que un tactical puede sumar a ARS, a USD o a las dos, sea cual sea su moneda; una línea de sell in en USD por unidad o con tope de monto suma a USD. Su tope también (un monto total de costo cargado en USD se guarda en pesos al tipo de cambio fijo). Si ninguna línea de una moneda tiene tope, esa moneda muestra solo lo generado.

**¿Un tactical anulado puede marcarse cobrado?**
Sí: la marca pudo haber pagado lo que se generó antes de anularlo. Con **Estado** en Anulados ves sus Pendientes y Cobrados.

**¿Por qué una compra no entró al costo SI?**
Su precio por unidad era menor a 1/10 o mayor a 10 veces el costo SI de ese momento, así que quedó en **Compras a revisar**. Si el precio es real, alguien con `costo_si.revisar` la acepta y entra al promedio.

**Acepté una compra y me apareció otra en Compras a revisar. ¿Por qué?**
Si la compra aceptada tenía un precio muy bajo, el costo SI baja mucho. Entonces la próxima compra, a precio normal, queda más de 10 veces por encima del costo nuevo y también va a revisión.
