# Métricas ML

Área: Reportes
Ruta: Reportes → Métricas (el selector **Canal** elige ML, Por fuera o Todo). La dirección vieja `/dashboard-metricas-ml` abre esta pantalla en el canal ML.
Permiso: Pedile a un administrador acceso a Métricas ML (ml_metricas.ver; ver ganancias pide ml_metricas.ver_ganancia). Quien tenía el tablero anterior de ML (ventas_ml.ver_dashboard) también ve el canal ML, con ganancias si además tenía ventas_ml.ver_ganancia. Las ventas por fuera piden ventas_fuera.ver_metricas_pdf (las de todos los vendedores, ventas_fuera.ver_todos_vendedores: sin él se ven solo las del vendedor de GBP del usuario); su costo, su Total Gauss y su markup piden cada uno su permiso (ventas_fuera.ver_costo, ventas_fuera.ver_ganancia y ventas_fuera.ver_markup). La entrada **Métricas** se ve con cualquiera de ellos; Todo pide el canal ML y el de por fuera.

## Para qué sirve

Es el tablero de rendimiento y rentabilidad por producto y publicación en Mercado Libre: ventas, margen, publicidad (ads), envíos, ageing y alertas. Permite agrupar por producto, publicación o agrupado, comparar con período anterior o mismo período del año pasado, y exportar. Con el selector **Canal** también muestra las ventas por fuera de Mercado Libre, cargadas desde los PDF de GBP.

## Canal: ML, Por fuera y Todo

Arriba de los filtros, **Canal** elige qué ventas se ven:

- **ML**: las ventas de Mercado Libre, como siempre. Es el valor por defecto.
- **Por fuera**: las ventas por fuera de Mercado Libre, cargadas desde los PDF de GBP. Total Gauss = venta − costo (sin comisión), y resta también el costo real de los envíos que la venta no cobró, en la fila **Gastos de envío**. Ver la ayuda de **Ventas por Fuera**.
- **Todo**: las dos sumadas. Cada venta usa su regla (ML descuenta comisión y envío; por fuera, solo el costo real de los envíos nuestros) y después se suman. Las tarjetas separan ML de Por fuera, **Ventas por día** apila los dos canales y la tabla suma la columna **Canal** (ML, Por fuera o ML + fuera).

Solo ves los canales que tu permiso deja ver. Con acceso solo a ventas por fuera, el tablero queda en **Por fuera**. **Todo** pide los dos accesos.

Las ventas de ML se limitan a las marcas que tenés asignadas como PM (todas, con el permiso de ver todas las marcas). Las ventas por fuera no dependen de las marcas: se ven según los permisos de ventas por fuera (de qué vendedores y qué cifras). En **Todo** ves todas tus ventas por fuera y, de ML, solo las de tus marcas.

Con **Por fuera** o **Todo** aparecen:

- **Costo por fuera**: **Costo D** (por defecto, Precio Costo × (1 + Costo D %), con el % vigente a la fecha de cada venta que se carga con fecha en **Admin → Constantes Pricing**) o **Costo** (el Precio Costo del PDF). Cambia el costo, el Total Gauss y el markup de las ventas por fuera. ML usa su costo de siempre.
- **Empresa** y **Vendedor**: filtran las ventas por fuera. En **Todo** no filtran las de ML. **Vendedor** funciona igual que **Marca**, en **Por fuera** y en **Todo**: el botón abre la lista de vendedores (con la cantidad de comprobantes de cada uno) y un buscador; se tildan uno o varios, el botón muestra cuántos hay elegidos y **Limpiar filtros** vuelve a todos.
- **Con IVA** (solo en **Por fuera**): por defecto **Facturado** (tarjeta, ticket promedio y columna), **Ventas por día** y las líneas sin producto se ven **sin IVA**; con el botón prendido, con IVA. Queda guardado para tu usuario. **Exportar CSV** y **Exportar a Sheets** siguen al botón: la columna dice **Facturado sin IVA** o **Facturado con IVA**. Total Gauss, costos y markup son siempre sin IVA y no cambian. **Todo** no tiene el botón y muestra el Facturado de ML con IVA, como siempre (ML no tiene un Facturado sin IVA).
- **Vista** (solo en **Por fuera**): **Detalle** muestra la tabla de productos de siempre; **Por vendedor** muestra el **Resumen por vendedor**: una fila por vendedor con los mismos filtros de la página (período, empresa, vendedores, producto, alertas): **Operaciones**, **Unidades**, **Clientes**, **Venta** (sin o con IVA, según el botón **Con IVA**) y, con el permiso de ganancia de ventas por fuera, **Costo**, **Total Gauss** y **Markup** sobre el costo elegido en **Costo por fuera** (Costo D por defecto). Tocá el título de una columna para ordenar. La última fila, **Total**, da los mismos totales que las tarjetas de arriba.
  - **Clientes** cuenta clientes distintos: un cliente que le compró a dos vendedores suma 1 en cada vendedor y 1 en el **Total** (por eso el total puede ser menor que la suma). El cliente se reconoce por su código de cliente de GBP (o por su nombre si el comprobante no lo trae). Los comprobantes a **consumidor final** no cuentan como clientes: si hay, el número aparece subrayado y al pasar el mouse dice cuántos son.
  - Tocá la fila de un vendedor para ver sus clientes (abre la vista **Clientes** filtrada por ese vendedor).
- **Vista → Clientes** (solo en **Por fuera**): una fila por cliente con los mismos filtros de la página. Por defecto muestra **Cliente**, **Vendedor**, **Unidades** (descontadas las devoluciones), **Venta** (sin IVA, o con IVA con el botón **Con IVA**), **Compras**, **Ticket prom.** (promedio por compra), **Última compra**, **Sin comprar** (días desde la última compra; en rojo si está atrasado) y **Variación** contra el período anterior. Arriba de la tabla están los totales: cuántos clientes, la venta y las unidades.
  - **Ranking de clientes**: el número a la izquierda del nombre es el puesto del cliente por **Venta** (sin o con IVA, según el botón **Con IVA**); si ordenás por **Unidades**, el puesto pasa a ser por unidades (descontadas las devoluciones) hasta que vuelvas a ordenar por **Venta**. El puesto y el **% del total** no cambian aunque ordenes la tabla por otra columna.
  - Al lado del nombre: el ícono de **WhatsApp** abre el chat del cliente en la bandeja de WhatsApp (aparece solo si el cliente tiene un chat vinculado que podés leer, con el permiso de la bandeja); el ícono de **ficha** abre la ficha del cliente en **Clientes** (con el permiso de Clientes). Tocar el resto de la fila sigue abriendo el detalle de abajo.
  - **Ancho de las columnas**: arrastrá el borde derecho del título de una columna para hacerla más ancha o más angosta (con el teclado, las flechas izquierda y derecha); doble clic vuelve al ancho original. La tabla mide lo que suman sus columnas (no se estira hasta el borde), así que también se puede achicar la última; en una pantalla ancha puede quedar lugar libre a la derecha. El ancho queda guardado para tu usuario, como en las demás tablas.
  - **Columnas** suma las demás: **% del total** (la parte de la venta del período que hizo ese cliente), **Atrasado**, CUIT, condición IVA, razón social, localidad, provincia, teléfono, email y lista de precios (de los datos del cliente en GBP), **Condición de venta** (la de su última compra; al pasar el mouse, todas las que usó), **Frecuencia**, top marcas y rubros, **Devoluciones**, **Primera compra** y, con el permiso de ganancia de ventas por fuera, **Costo**, **Total Gauss** y **Markup**.
  - **Primera compra**, **Frecuencia**, **Sin comprar** y **Atrasado** miran toda la historia cargada, no solo el período: al pasar el mouse por **Primera compra** o **Devoluciones** dice desde qué fecha hay datos. Un cliente está **atrasado** cuando pasaron más días sin comprar que su frecuencia habitual: **Sin comprar** se ve en rojo y al pasar el mouse dice cada cuántos días suele comprar.
  - **Variación** compara la venta del cliente con el período anterior de igual largo; si el cliente no compró en ese período (o el período anterior es previo al primer dato cargado) se ve **—**. Al pasar el mouse por el título dice desde qué fecha hay datos.
  - El nombre del cliente y el vendedor se cortan para que entren en una línea: al pasar el mouse se ven completos.
  - Tocá un cliente para ver su ficha: arriba sus marcas y rubros principales, cifras, ritmo de compra y datos de GBP; abajo **Compras del período**, cada comprobante (fecha, documento, vendedor) con sus productos, marca, unidades e importe (sin o con IVA según el botón **Con IVA**). Las devoluciones (notas de crédito) aparecen como **Devolución**, en negativo. Los comprobantes a **consumidor final** no son clientes: se cuentan aparte en los totales.
  - Al final de la ficha, **Llamadas y último contacto**: el **Último contacto** con el cliente (por llamada o por WhatsApp, lo más reciente) y los **Días sin contacto**, y cada llamada de la central telefónica (Anura), la más reciente arriba: fecha y hora, **Entrante** o **Saliente**, si fue **Atendida**, cuánto se habló (**Hablado**), **Quién** atendió o llamó y si quedó **Grabada**. Cada llamada es una sola fila, igual que en CRM → Llamadas: el menú del preatendedor no figura como atendida. Las llamadas se reconocen por los teléfonos del cliente (los de GBP y los cargados en Pricing) y miran toda la historia, no solo el período. Con el permiso **Escuchar grabaciones de llamadas de clientes** (de entrada, solo administradores), una llamada grabada tiene al lado el botón de reproducir: la grabación se escucha ahí mismo, no se guarda en Pricing, y cada reproducción queda en la auditoría con quién, cuándo y qué llamada.
  - **Ranking de clientes por marca**: arriba de la tabla, al lado de **Mis clientes**, está el botón **Marca**: elegí una o varias marcas y el ranking cuenta solo las compras de esas marcas (unidades y venta, descontadas sus devoluciones). Ordenando por **Venta** o **Unidades** tenés qué clientes más compran esas marcas; los totales dicen **Solo compras de** y las marcas elegidas. Es el mismo filtro **Marca** de la página: cambiarlo en un lugar lo cambia en el otro. Para un rubro, usá **Categoría** en los filtros de la página.
  - **Devoluciones** muestra unidades e importe, que también sigue al botón **Con IVA**.
  - **Teléfonos, emails y vendedor del cliente** (en la ficha): primero los de GBP, que mandan; después los que se cargaron en Pricing (**Manual**) o vinieron de un chat de WhatsApp (**WhatsApp**), cada uno con su origen. Si el dato de Pricing es distinto al de GBP se ven los dos. Con el permiso **Agregar teléfonos y emails de clientes** se agrega uno (elegí **Teléfono** o **Email**, escribilo y tocá **Agregar**) o se quita uno de Pricing con la **X**; los de GBP no se tocan desde acá. Nada de esto se escribe en GBP y cada cambio queda auditado (quién, cuándo, valor anterior y nuevo).
  - **Vendedor del cliente**: el asignado en Pricing, si tiene uno; si no, el de GBP cuando es una persona (no uno genérico como **Vendedor ML**, **Vendedor Web** o **VENDEDOR TN**). Con el permiso **Asignar o cambiar el vendedor de clientes** se elige el de cualquier cliente en la ficha, aunque GBP tenga otro (por ejemplo, los clientes de vendedores que ya no están), o **Sin asignar** para volver al de GBP. El vendedor del cliente también puede pasárselo a otro vendedor, sin ese permiso. Se muestra junto al de GBP y cada cambio queda auditado. Nunca se escribe en GBP. La columna **Vendedor del cliente** (en **Columnas**) muestra este vendedor; **Vendedor** sigue siendo quién hizo las ventas del período. Con el permiso para gestionar empleados, el nombre del vendedor es un enlace a su legajo en **RRHH → Empleados** cuando el vendedor está asignado a un legajo (pestaña **Vínculos**).
  - **Mis clientes** (casilla arriba de la tabla): deja solo los clientes cuyo **Vendedor del cliente** es tu vendedor de GBP, el que tu usuario tiene vinculado en **Admin → Usuarios**. Si tu usuario no tiene un vendedor vinculado, no aparece ninguno.
  - **Vincular un chat de WhatsApp** (en la ficha, con el permiso **Vincular chats de WhatsApp a clientes**): escribí parte del número o el nombre con el que figura en WhatsApp; aparecen los números de los chats que todavía no tienen cliente. Tocá **Vincular** y el chat queda de este cliente: su teléfono se suma a los contactos con origen **WhatsApp**. Los números ya vinculados, descartados o internos no aparecen. Para ir al revés (de un número a su cliente) está **CRM → Números para vincular**.
- La alerta **Sin producto**: las líneas del PDF cuyo artículo no está en el catálogo. Suman a la venta, pero no tienen marca, PM ni markup.

Con **Por fuera** se ocultan Tienda ML, Publicación, Publicidad, Costos TP, Por tipo de envío y Agrupar por Publicación, porque no existen fuera de Mercado Libre. En **Todo** siguen a la vista y filtran solo las ventas de ML.

**Subir PDF de ventas** (arriba, con el permiso ventas_fuera.subir_pdf) carga un PDF nuevo, y **Cargas de PDF** muestra el historial de cargas. Ver la ayuda de **Ventas por Fuera**.

## Cómo se usa

Arriba dice **Métricas ML** y aclara que muestra rendimiento y rentabilidad por producto y publicación en Mercado Libre Argentina. El encabezado muestra cuándo se actualizó por última vez. Los botones son **Preset**, el selector de columnas, **Exportar CSV** y **Exportar a Sheets** (si está habilitado).

Arriba de todo, siempre a la vista, está la barra del **rango de fechas** (máx. 1 año) y la **búsqueda** (título, MLA, SKU/EAN o producto, con los mismos operadores que Publicaciones ML; ver **Operadores de búsqueda** abajo), con el buscador resaltado en azul. Esa barra no se mueve ni se oculta. Debajo está el panel **Filtros**: agrupar por (Producto/Publicación/Agrupado), comparar con (Período anterior/Mismo período año pasado), tienda, publicidad (si tenés permiso de ganancia), costos TP (si tenés permiso), solo con ventas en el período, stock, ageing, alertas (Sin ventas 30d, Ageing > 60d, Markup cayendo y, con los costos de la tienda TP-Link prendidos, **Sin costo**), producto (marca/categoría/subcategoría/PM), estado y tipo de publicación. En **Stock**, **Con stock**, **Sin stock** y **Sin dato** miran el ERP (depósito 1), sin Full; **Con stock, esté donde esté** deja los productos con stock en el ERP o en Full, contando sus variantes y packs. Los filtros de producto funcionan como en Productos: al abrir uno, el cursor queda en la búsqueda (✕ la borra); en **Subcategoría**, tildar una categoría marca todas sus subcategorías a la vista (a medias muestra cuántas, por ejemplo 1/2), buscar el nombre de una categoría muestra todas sus subcategorías, cada subcategoría muestra su grupo de comisión (G1, G2…) y cada PM su email.

Al elegir un filtro, la pantalla se actualiza enseguida. Si tildás varios seguidos (por ejemplo, tres vendedores), espera a que termines y se actualiza una sola vez.

### Operadores de búsqueda

La búsqueda funciona igual que la de **Publicaciones ML**, en la computadora y en el celular. Se aplica a las filas, a las tarjetas KPI y a las opciones de los filtros, y queda en el link de la pantalla.

| Escribís | Encuentra |
|---|---|
| `MLA123456` o `mla:MLA123456` | Una publicación por su número (exacto) |
| `ean:123456` | EAN exacto |
| `codigo:ABC123` | Código exacto |
| `marca:Samsung` | Marca exacta |
| `desc:texto` o `descripcion:texto` | La descripción contiene el texto (sin guiones ni espacios) |
| `promo:DEAL` o `promo:texto` | Publicaciones con una promoción activa de ese tipo (DEAL, SMART…) o cuyo nombre contiene el texto |
| `*123` | Termina en 123 (título, descripción, marca o código) |
| `123*` | Empieza con 123 (título, descripción, marca o código) |
| `123` (solo números) | La publicación MLA123, o el SKU o código exactamente 123 |
| `texto` | Título y SKU, o descripción, marca y código (sin guiones ni espacios) |

Con `promo:` las filas suman solo las ventas de las publicaciones que hoy tienen esa promoción, en todo el período elegido.

Las tarjetas KPI muestran los totales del conjunto filtrado. El sell out de la tarjeta **Total Gauss** también suma, una sola vez por campaña, lo que una campaña de **Monto total** no le dio a ningún producto (**Sin asignar** y **Asignado sin ventas**), en la fecha de fin de la campaña: entra cuando el período elegido incluye esa fecha, y con filtros de producto solo si la campaña alcanza alguno de los productos filtrados. Un PM ve solo lo **Asignado sin ventas** de los productos de sus marcas, y lo **Sin asignar** solo si ve todos los productos que alcanza la campaña (si no, ese monto es también de otras marcas). Ese monto no aparece en la fila de ningún producto. El gráfico muestra ventas por día. El panel de envíos muestra métricas de envíos. Si la publicidad está activa, se muestra el bloque de ads y las no atribuidas.

Con publicidad restada, arriba de las tarjetas aparece **Publicidad restada**: lo que se le restó al Total Gauss y al markup, línea por línea y sin IVA. Primero los **Product Ads de publicaciones** y, sin filtros, los **Product Ads sin producto**; después, en verde, los **Aportes de marcas (Product Ads)** que las marcas nos devuelven, y el subtotal **Product Ads neto**. Sin filtros también se ven **Display** (menos sus aportes de marcas) y **Brand Ads**: con **Restar toda la publicidad** dicen **Restado** y suman al total; con **Restar Ads de publicaciones** dicen **No restado** y no suman. Abajo, **= Publicidad restada** es el total que se restó. Si parte de los Product Ads es de anuncios sin campaña, la tarjeta lo dice: ningún aporte puede cubrirlos. **Ver aportes** abre la página de aportes. En el bloque de ads, **Inversión (bruta)** es lo gastado antes de restar aportes; la columna **Publicidad restada (neta de aportes)** muestra lo que se le restó a cada fila.

**Costo y sell out (c/ SO).** El costo de cada venta es el **costo SI** vigente el día de la venta, que ya tiene descontado el sell in: por eso no hay columna de sell in ni de costo con sell in. El sell out se **suma a la ganancia**, nunca se resta del costo: si de ganancia tenés $ 1.000 y el sell out suma 10 %, tenés $ 1.100. Con permiso de ganancia, el grupo de columnas **Sell out** muestra **Costo**, **Costo SI unit.**, **Sell out**, **Total c/ SO** (Total Gauss + sell out) y **Markup c/ SO** ((ganancia + sell out) / costo); en las tarjetas **Total Gauss** y **Markup promedio** el número grande es el que tiene **sell out y aportes de cupón** (lo marca la etiqueta **c/ SO y cupones**), con su comparación contra ese mismo número del período anterior; debajo, en chico, van **c/ SO** y **Sin SO**. Si en el período no hay cupones, o con el canal **Por fuera**, el grande es el **c/ SO** y debajo va el **Sin SO** con su comparación; si tampoco hay sell out, muestran su número de siempre. Si hay aportes de cupón pero no sell out, la etiqueta dice **c/ cupones** y debajo va **Sin aportes de cupón**. En **Total Gauss**, al lado de **c/ SO**, un recuadro gris chico dice cuánto sell out suma el período, y ahí mismo van los avisos de ventas sin tipo de cambio (⚠) o con tipo de cambio estimado (≈). Donde una fila no tiene sell out, esas celdas quedan vacías. Con **Costos TP** no hay Markup c/ SO (el costo es el de TP). Con el canal **Por fuera** o **Todo**, las ventas por fuera también muestran su sell out (cada línea del PDF el que le dio la campaña); está explicado en la ayuda de **Ventas por Fuera**.

**Cupones (Total y Markup c/ SO y cupones).** Están en los canales **ML** y **Todo**: con **Por fuera** no hay tarjeta, columnas ni orden de cupones, porque los cupones son solo de Mercado Libre. Las columnas vienen ocultas: se prenden desde **Columnas** (grupo **Cupones**) o con un preset. El **Total Gauss** ya tiene descontado, en cada venta, el cupón que paga el vendedor: no se resta otra vez. Lo que se suma son los **aportes** que las marcas pagan por las campañas de cupón (se cargan en **ML Ads → Aportes**, canal Cupón): cada aporte de una campaña se reparte entre las ventas del período que esa campaña tomó, en proporción a lo que el cupón le costó a cada venta. Una venta en la que coinciden varias campañas toma el aporte de la que indican los cupones usados que informa ML (o de la más antigua, si ML no los informa), o de la que se eligió en **ML Ads → Cupones → Elegir campaña**. Las ventas sin campaña (**Sin asignar**) y los cupones que paga Mercado Libre no reciben aporte. Con permiso de ganancia, el grupo de columnas **Cupones** muestra **Total c/ SO y cupones** (Total Gauss + sell out + aportes de cupón) y **Markup c/ SO y cupones** (ese total sobre el costo); en una fila sin aportes muestran lo mismo que **Total c/ SO** y **Markup c/ SO**, y sin sell out tampoco, lo mismo que Total Gauss y Markup. Las dos se pueden ordenar, ocultar y guardar en un preset, y siguen a **Publicidad** y a **Costos TP** como el Total Gauss. El total y el markup con cupones del período son los números grandes de **Total Gauss** y **Markup promedio**. La tarjeta **Cupones** dice solo quién los paga, y cada línea aparece si tiene monto: **Aportes**, lo que pagan las marcas, y **A cargo nuestro**, la parte de los cupones que no cubrió ningún aporte; lo que paga Mercado Libre no entra. Ese monto es informativo: ya está descontado en el Total Gauss y no se resta otra vez. El total de las tarjetas incluye el sell out de montos totales sin producto; las filas no lo llevan, así que en esos períodos suman menos que las tarjetas.

**Costo SI unit.** es informativa: el costo SI **actual** del producto, por unidad y en su moneda (no cambia ningún otro número; **Costo** sigue siendo el total congelado de las ventas del período). Al pasar el mouse dice desde cuándo rige y, si está en dólares, cuánto es en pesos y con qué tipo de cambio. Un producto sin costo dice **sin costo**, nunca 0; si no tiene costo SI y se usa el costo de lista, la celda dice **lista**. El título de la columna lo explica al pasar el mouse. Las filas de grupo y las ventas sin producto muestran "—". No se puede ordenar por ella.

**Costo TP unit.** y **Costo TP del período** aparecen con **Costos TP** activado, al lado de **Costo SI unit.**, para quien ve los costos. **Costo TP unit.** es el costo TP **actual** del producto, por unidad y en la moneda en que está cargado; es informativa y se ve aunque la fila no tenga ventas en la tienda TP-Link. Si el producto no está en la lista de TP-Link y se toma el costo de lista de GBP, la celda dice **lista GBP**; si no tiene ninguno, **sin costo TP**. **Costo TP del período** es el total, en pesos, de las ventas del período en la tienda TP-Link: es el que usa el markup para esas ventas. Si la fila también vendió en otras tiendas, dice qué parte es, por ejemplo **100 de 342 u. en tienda TP**; si alguna venta no tiene costo TP, dice cuántas (**2 ventas sin costo TP**). Las filas de grupo muestran solo el del período. Ninguna de las dos cambia un total ni se puede ordenar.

**Cobertura y Veces 30D a hoy (Rotación).** Son las mismas columnas de la pantalla **Auditoría de stock** (Reportes → Auditoría de stock), con sus mismos números. Vienen ocultas: se prenden desde **Columnas**, en el grupo **Rotación**. Solo están en el canal **ML** y para quien tiene el permiso de ver Métricas ML.
- **Cobertura 30D a hoy**: los días que alcanza el stock al ritmo de venta de los últimos 30 días: stock ÷ (vendidas en 30 días ÷ 30). **∞** quiere decir que hay stock y no hubo ventas.
- **Veces 30D a hoy**: cuántas veces se vendió el stock en 30 días: vendidas en 30 días ÷ stock promedio de los días con foto del stock. **≈** quiere decir que todavía no hay fotos y se usó el stock actual.
- Son del **producto completo**: stock de ERP + Full, ventas de todas sus publicaciones de los últimos 30 días **hasta hoy**, sin importar el período ni los filtros del tablero. Por eso pueden no coincidir con las columnas de ventas o de **Stock** (que es solo ERP).
- Una fila agrupada (marca, categoría…) o sin producto muestra **—**. Al pasar el mouse por un número se ve la cuenta.

La tabla lista los productos/publicaciones con sus métricas; al expandir una fila se ven sus publicaciones o el siguiente nivel (en vista agrupada). Al bajar por la tabla, las cabeceras de columnas quedan fijas dentro del tablero (los filtros y los indicadores de arriba pueden ocultarse). La paginación está abajo.

Si un filtro es rechazado por el tablero, aparece un aviso con el motivo.

## En el celular

En una pantalla angosta (celular, hasta 768 px de ancho) Métricas ML tiene su propia vista, con los mismos datos y los mismos filtros que en la computadora:

- Arriba: el título, cuándo se actualizó y **⋯** con **Exportar CSV** y **Exportar a Sheets** (si está habilitado). Debajo, la búsqueda y los períodos (**Hoy**, **7d**, **Mes actual**, **30d**, **3m** y **Rango…** para elegir fechas); los períodos se deslizan de costado.
- **Filtros** abre los filtros desde abajo: Agrupar por, Tienda, Stock y ventas, Ageing y Alertas a la vista, y **Producto**, **Publicación** y **Cálculo** (Publicidad, Costos TP, Comparar con) plegados, se abren con un toque. Cada filtro se aplica al tocarlo; **Ver N productos** cierra la hoja y **Limpiar** vuelve a los valores por defecto. El número de **Filtros** dice cuántos hay activos, y debajo se ven como etiquetas.
- El botón de orden (por ejemplo **Facturado ↓**) elige por qué ordenar y en qué sentido.
- Las tarjetas KPI van de a dos por fila.
- Cada producto es una tarjeta: nombre, SKU · marca · publicaciones, **Unid. período**, **Markup** y **Facturado**, y al pie stock, ageing, última venta y la tendencia (o **Sin stock**). Al tocarla se abre con las ventas de 24H a 30D, el markup (vs anterior, mín / máx 90D, c/ SO), Total Gauss, **Total c/ SO y cupones** y su markup, **Costo del período** (el costo de lo vendido en el período, en pesos, como la columna Costo de la computadora; no es el costo unitario), con **Costos TP** activado **Costo TP unit.** y **Costo TP del período**, stock, ageing y última venta; **Ver sus n publicaciones** las lista debajo y **Menos datos** la cierra.
- Se muestran 20 tarjetas; **Cargar 20 más** trae las siguientes con los mismos filtros.

## Paneles

Todo lo que está debajo de la barra de fechas y búsqueda es un **panel**: **Filtros**, **Resumen** (las tarjetas de KPI), **Ranking de marcas**, **Ventas por día**, **Envíos**, **Publicidad**, **Tablero** y los de publicidad cuando están prendidos. Cada panel tiene arriba su nombre y cuatro botones:

- **↑** y **↓**: lo suben o lo bajan un lugar.
- **Ocultar**: lo pliega y queda solo su nombre; **Mostrar** lo abre de nuevo.
- **✕ Quitar**: lo saca de la pantalla. Vuelve desde el botón **Paneles**.

El botón **Paneles** (arriba, junto a **Indicadores**) lista todos los paneles: el tilde muestra o quita cada uno, y arrastrándolos se ordenan. **Restablecer** vuelve al orden original, con todos abiertos. Cómo dejás los paneles queda guardado para tu usuario: se mantiene al recargar y en otra computadora. Ocultar o quitar un panel no cambia ningún número de los demás.

## Ranking de marcas

El panel **Ranking de marcas** muestra las 5 marcas primeras del período, cada una con todas sus cifras a la vez, con los mismos filtros que el resto de la página: fechas, búsqueda, canal, tienda, producto, etc. Las cifras son **Ventas** (la cantidad de ventas: cada carrito o venta suelta cuenta una vez, igual que la tarjeta **Operaciones**), **Monto** (el monto facturado, con o sin IVA según el interruptor de la página), **Unidades**, **Ganancia** y **Markup** (estas dos solo con permiso de ganancia). **Ordenar por**, arriba a la derecha, solo cambia el orden: por defecto van por **Ventas**, y la cifra que ordena se ve resaltada. Al cambiarlo pueden entrar otras marcas entre las 5. Con sell out, **Ganancia** y **Markup** se ordenan y se muestran con el sell out sumado, y debajo, en chico, la cifra sin sell out.

## Filtros y columnas

Filtros: fecha, búsqueda, tienda, producto, publicación (estado/tipo), stock, ageing, alertas, solo con ventas, agrupación, dimensión (en agrupado), publicidad, costos TP, comparación.

En el filtro de **Marca** una marca sin ningún producto en stock solo aparece si vendió en el período y con los filtros que estás viendo, o si está en **Admin → Marcas sin stock**. Lo ya tildado sigue a la vista.

Columnas: definidas por el selector de columnas (incluye métricas de ventas, margen, ads, etc.; las de margen solo si tenés permiso de ganancia). Las columnas que ocultás, su orden y sus anchos quedan guardados para tu usuario: se mantienen al recargar y en otra computadora.

Orden de columnas: en el selector de columnas, arrastrá el ícono de la izquierda de una columna para llevarla a cualquier lugar, también fuera de su grupo (por ejemplo **Costo** justo después del producto); al lado de cada columna, en gris, figura su grupo. Si un grupo queda partido, su título se repite arriba de cada parte. Con el teclado, **Espacio** levanta, las flechas mueven y **Espacio** suelta. La columna de producto queda siempre primera y fija. **Restablecer** vuelve al orden, las columnas y los anchos originales.

Ancho de columnas: pasá el mouse por el borde derecho del título de una columna y arrastralo; con el teclado, tabulá hasta ese borde y usá **←** y **→**. Doble clic en el borde la devuelve a su ancho original. La columna de producto no baja de 200 px; si se achica, sus datos (SKU, marca, publicaciones) se cortan con "…" y se ven completos al pasar el mouse. La tabla mide lo que suman sus columnas: en una pantalla ancha sobra lugar a la derecha, y al achicar cualquier columna (también la última) la tabla se achica lo mismo. Si no entra en la pantalla, se desplaza de costado.

### Presets

Un preset guarda el tablero entero para volver a él con un clic: qué columnas se ven, en qué orden y con qué ancho, y los parámetros del tablero (período, comparación, agrupación, dimensión, canal, costo, búsqueda, tienda, filtros y orden).

- El botón **Preset** dice qué preset está activo. Si después de aplicarlo cambiás columnas, su orden, anchos o filtros, aparece la marca **modificado**. Un preset guardado antes de poder mover columnas se ve con el orden de siempre.
- Al abrirlo se listan **Predeterminado** (las columnas de siempre y sin filtros), los presets **compartidos** y los tuyos. Un clic en uno lo aplica.
- **Guardar cambios en <preset>** sobrescribe el preset activo con lo que ves; pide confirmación. **Guardar como nuevo** crea otro.
- Los presets compartidos los crea, edita y borra quien tiene el permiso **Gestionar presets compartidos de Métricas ML**; el resto los puede aplicar y guardar como propios.
- Al entrar se aplica el último preset que usaste, salvo que abras un link con filtros: ahí manda el link.

## Botones y acciones

- **Exportar CSV**: descarga el tablero filtrado; con permiso de ganancia trae **Sell out**, **Sell out pendientes**, **Total Gauss c/ SO** y **Markup c/ SO %** (no hay columna de sell in), y **Total Gauss c/ SO y cupones** y **Markup c/ SO y cupones %** (estas dos, no con el canal **Por fuera**). Con **Costos TP** activado también trae el costo TP de cada fila: unitario, su moneda, de qué lista sale (o **Sin costo TP**, o **No leído** si no se pudo leer), el del período y las unidades vendidas en la tienda TP-Link. Si alguna campaña de **Monto total** termina en el período, el archivo cierra con una línea **Sell out de montos totales sin producto (Sin asignar y Asignado sin ventas)** con ese monto en la columna **Sell out**.
- **Exportar a Sheets**: crea una hoja de Google Sheets (si está habilitado).
- **Preset**: aplica, guarda, sobrescribe, renombra o borra presets (ver **Presets**).
- Selector de columnas: elige qué columnas mostrar y en qué orden (arrastrando cada columna a cualquier lugar); **Restablecer** vuelve a las originales.
- **Paneles**: muestra, quita y ordena los paneles de la página; **Restablecer** vuelve al orden original (ver **Paneles**).
- **Indicadores**: elige qué tarjetas de KPI mostrar (todas visibles por defecto). Lista solo las que se ven en la pantalla; ocultar una no cambia ningún número. La elección queda guardada en este navegador.
- **Filas finas**: muestra la tabla con filas más bajas, al estilo de una planilla, para ver muchos productos a la vez. Cada fila queda en una sola línea: el nombre del producto o de la publicación y sus datos (SKU, marca, cantidad de publicaciones, tipo y estado) se cortan con "…" si no entran y se ven completos al pasar el mouse sobre ellos. Se apaga con el mismo botón y la elección queda guardada en este navegador.
- **Limpiar filtros**: vuelve a los valores por defecto.
- **Buscar en la tabla** (arriba de la tabla, o **Ctrl+F** / **Cmd+F**): busca un producto en **todo** el tablero, no solo en las filas que se ven (el Ctrl+F del navegador solo encuentra lo que está dibujado). Escribí nombre, EAN, código, MLA o marca (con los mismos operadores de búsqueda) y apretá **Enter**: la página va a la página o la parte de **Todos** donde está, la trae a la vista y marca la fila en amarillo. Al lado dice en cuál vas (por ejemplo **2 de 7**). **Enter** va a la siguiente, **Shift+Enter** a la anterior, **Esc** cierra. No filtra: el tablero sigue igual, con sus filtros y su orden. Un segundo **Ctrl+F** dentro del buscador abre el del navegador. No está en la vista **Agrupado** ni en el celular. Si hay más de 500 coincidencias se recorren las primeras 500.
- **Filas por página** (abajo de la tabla): 25, 50, 100, 200 o **Todos**. **Todos** muestra todas las filas del tablero en una sola página, sin tope de cantidad: las filas llegan de a 2000 a medida que se baja por el tablero (el scroll es el de la tabla, no el de toda la página), y la tabla dibuja solo las que se ven para que la pantalla no se trabe. Si una parte no llega, abajo de la tabla aparece el aviso con **Reintentar**.
- Expandir fila: muestra publicaciones o siguiente nivel. Las publicaciones de un producto salen ordenadas por tipo: primero las **Clásicas**, después las de **3 cuotas**, **6**, **9** y **12 cuotas**, y al final cualquier otro tipo. Dentro de cada tipo van de mayor a menor facturación.
- Tipo de publicación: cada publicación muestra una etiqueta con su tipo (**Clásica**, **3 cuotas**, **6 cuotas**, **9 cuotas**, **12 cuotas**). Una Clásica con cuotas cofinanciadas por Mercado Libre dice **Clásica**; al pasar el mouse se aclara. Otros tipos muestran su nombre (por ejemplo, **Gratuita**).
- Agrupar por **Publicación**: las filas arrancan ordenadas por tipo, en el mismo orden que arriba. Al hacer clic en el título de otra columna, manda esa columna. Agrupar por **Producto** sigue ordenando por facturación.

## Preguntas frecuentes

**¿Por qué no veo las columnas de margen/ganancia?**
Piden el permiso ml_metricas.ver_ganancia.

**¿Cuál es el período máximo?**
1 año.

**¿Qué hace "Costos TP"?**
En las operaciones de la tienda TP-Link usa el costo TP: el **Total Gauss**, el **markup** y el **markup c/ SO** de esas operaciones se calculan con el costo TP. Las demás tiendas no cambian. El **Total TP** se sigue mostrando aparte: si sus ventas tienen aportes de cupón, el número grande los incluye (**c/ cupones**) y debajo va **Sin aportes de cupón**. Nunca suma el sell out, y la tarjeta lo dice (**Sin SO**). Las columnas **Costo TP unit.** y **Costo TP del período** muestran qué costo TP tiene cada fila.

**¿Qué ve un usuario con Acceso solo TP-Link?**
Solo las ventas de la tienda TP-Link, con el costo de lista 8. Para él las tarjetas y columnas dicen **Total**, **Markup**, **Costo** e **Incompleto** (sin "TP"), y no tiene los filtros de tienda ni de marca. No ve el sell out. Si además tiene el permiso de ver cupones, **Total** y **Markup** suman los aportes de cupón de esas ventas (**c/ cupones**, con **Sin aportes de cupón** debajo) y aparece la tarjeta **Cupones** con **Aportes** y **A cargo nuestro**.

**¿Y si el producto no tiene costo TP?**
En una venta de la tienda TP-Link cuyo producto no está en la lista de TP-Link, el costo TP es el costo de lista de GBP vigente el día de la venta, tal cual está cargado (sin costo SI ni ningún ajuste), pasado a pesos con el tipo de cambio de esa misma venta. Si después se carga en la lista de TP-Link, ese costo lo reemplaza. Sin ninguno de los dos, la venta sigue como **Total TP incompleto**.

**¿Cómo veo las ventas que no tienen costo?**
Hacé clic en **N sin costo** de la tarjeta del total: el tablero queda filtrado (mismas fechas y demás filtros) en las filas con ventas sin costo, y se prende la alerta **Sin costo** del panel Filtros. La suma de esas filas da el mismo número de la tarjeta. Para sacarlo, otro clic en el número, en la alerta o **Limpiar filtros**. Queda en el link, así que se puede compartir.

**¿Dónde quedó el sell in?**
Adentro del costo: el costo de cada venta es el **costo SI**, que ya tiene descontado el sell in. Por eso no se muestra aparte ni se resta otra vez. El sell out sí se ve aparte y se suma a la ganancia (**c/ SO**).

**¿Por qué el Sell out del KPI no coincide con la suma de las filas?**
Porque también suma lo que una campaña de **Monto total** dejó sin asignar a un producto, o asignó a productos sin ventas, en la fecha de fin de la campaña. Ese monto no es de ningún producto, por eso no está en las filas.

**¿De dónde sale el "Facturado ML Hoy" de la barra de arriba?**
De este tablero: es el **Facturado bruto** de hoy, sin ningún filtro elegido. Tocarlo abre Métricas ML. Lo ve quien tiene acceso a Métricas ML; si no tenés acceso o hoy todavía no hay ventas, la barra muestra el clima.
