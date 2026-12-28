# Productos

Área: Productos
Ruta: ya no está en el menú; se abre escribiendo /productos en la dirección del navegador
Permiso: Pedile a un administrador acceso a Productos.

## Para qué sirve

Publicaciones ML reemplaza a esta pantalla en el menú y es la que se abre al entrar. Productos sigue funcionando igual si entrás por su dirección.

Sirve para consultar y gestionar el catálogo de productos: ver precios, stock, costos, markups, asignar colores, filtrar por marca/categoría/PM, editar precios y cuotas en línea, y lanzar acciones masivas sobre el conjunto filtrado.

Los productos que en GBP pasan a la categoría **PRODUCCIÓN** (o a otra que no es para la venta) dejan de aparecer acá, en los exports, en los filtros y en las estadísticas: no se venden. Si en GBP vuelven a una categoría de venta, reaparecen solos en el próximo sync. Sus publicaciones de ML y Tienda Nube no se tocan.

## Cómo se usa

Arriba ves las tarjetas de estadísticas (por ejemplo **📦 Total Productos**, **📊 Stock & Precio**, **✨ Altas (7 días)**, **Sin MLA**, **💎 Oferta sin Rebate**, **📉 Markup Negativo**). Tocando una tarjeta o su sub-ítem se aplica el filtro correspondiente.

**Sin MLA** son los productos sin ninguna publicación en Mercado Libre. Los que tuvieron publicaciones y las tienen todas borradas llevan la etiqueta **Publicaciones borradas** junto al nombre; entran todos los que tienen stock, y hay que publicarlos de nuevo. Uno que estuvo publicado hace mucho puede entrar sin la etiqueta, si ya no tenemos los datos de esa publicación. Si queda al menos una publicación, aunque esté pausada, el producto no es **Sin MLA**. Los números de la tarjeta son los de la lista que abre cada uno, y **Exportar** trabaja sobre los mismos productos.

Debajo está el buscador **Buscar productos...** y la barra de filtros. Podés filtrar por **Stock** y **Precio** con los selectores compactos, y abrir paneles para **Marcas**, **Subcategorías**, **PM** y **Auditoría**. El botón **Avanzados** abre más filtros. **Limpiar** borra todos.

La tabla se puede ordenar haciendo clic en los encabezados. Cada fila se expande con la flecha para ver las publicaciones (MLAs) del producto.

El selector **Vista** cambia las columnas visibles entre **Normal**, **📊 Cuotas** y **💰 PVP**. El selector **Capa** elige la capa de color (Global o un equipo). Con **Equipos** gestionás los equipos de color.

**Exportar** está siempre disponible; **Calcular Web Transf.**, **Calcular PVP** y **Acciones masivas** aparecen según permisos. **Auto-recalcular** activa o desactiva el recálculo automático de cuotas.

## Filtros y columnas

Una marca sin ningún producto en stock no aparece en el filtro de marca, salvo que esté en **Admin → Marcas sin stock**. Si ya la tenías elegida, el filtro sigue funcionando y la marca se ve tildada.

Columnas fijas: **Código**, **Descripción**, **Marca**, **Stock**, **Costo**, y la columna de precio (en vista Normal es **Precio Clásica**; en vista Cuotas son **3 Cuotas**, **6 Cuotas**, **9 Cuotas**, **12 Cuotas**; en vista PVP son **Precio PVP** y **PVP 3/6/9/12 Cuotas**).

La columna **Costo** ocupa una sola línea: el costo en su moneda (por ejemplo `USD $17.04`). Si el ERP no tiene costo para el producto, muestra «—» (nunca 0). Con el mouse encima se ve el PPP (o «sin PPP»). No hay costo «c/ sell in»: el sell in ya está dentro del costo SI (columna **Costo SI**). El costo de lista y el PPP se ven solo con el permiso **Ver costos** (`productos.ver_costos`): sin él, la columna **Costo** muestra `***`, no se puede ordenar por ella, la información detallada del producto muestra `***` en **Costo** y **Costo ARS**, y la exportación de la vista actual deja vacía la columna **Costo**. El **Costo SI** y los markups se ven igual para todos.

La columna **Costo SI**, al lado de **Costo**, muestra el costo SI del producto en su moneda: el costo sobre el que se calculan los markups. Se puede ordenar por ella. Si el producto todavía no tiene costo SI, muestra el costo de lista con **lista** al lado y más chico; sin costo, «—» (nunca 0). El costo de arranque (el del primer día del costo SI, con o sin sell in) es el costo de lista vigente ese día, salvo que esté vencido: si la última factura de compra anterior al arranque es de más de 6 meses después de esa lista, el arranque toma el costo de esa factura (en su moneda pasada con el mismo tipo de cambio que las demás facturas, y descontado su propio sell in). Si la lista y la factura son del mismo día, queda la lista. Si ese día la lista está en 0 o no hay ninguna, toma la factura anterior al arranque; si tampoco hay factura, el primer costo de lista mayor a 0 que se cargue después (nunca 0). Una factura con un precio sospechoso (menos de la décima parte o más de 10 veces la lista) no cuenta y queda registrada para revisarla en Compras. Si una factura anterior al arranque se carga tarde, el producto se recalcula al cargarse. Cada bono de sell in sobre el costo (loyalty, por modelo, por unidad, con o sin tope) también baja el stock que el producto tiene disponible a las 00:00 del primer día del bono, no solo las facturas de compra de su período: si el bono empieza con el producto, baja el costo de arranque; si empieza después, baja el costo SI de ese día. Esas unidades en mano cuentan para el tope del bono antes que cualquier factura. Un bono que todavía no empezó no toca nada hasta su primer día. Un producto que nunca tuvo sell in también tiene costo SI: arranca el 1/11/2026 con el stock disponible de ese momento, y cada factura de compra posterior entra en el promedio sin descuentos. En todo producto, con o sin sell in, cada cambio manual del costo de lista en el ERP resetea el costo SI a ese costo desde el momento del cambio, el mismo día, y las facturas posteriores promedian desde ese valor: si ese día también entró una factura, cuenta el orden por hora (la mercadería que entró antes del cambio queda debajo de él; la que entró después promedia desde el nuevo costo). El producto se recalcula en cuanto se carga el cambio, sin esperar a la pasada de las 6. Resetea aunque repita el costo de lista anterior, y el bono de sell in no se descuenta del costo cargado a mano (sí de las facturas que entren después). No cuenta como cambio manual el costo de lista que GBP reescribe solo al cargar una factura de compra que trae ese producto (mismo usuario, dentro del mismo minuto de la carga, antes o después): esa factura ya está en el promedio. Un costo de lista en 0 no mueve nada. Con el mouse encima se ve desde cuándo rige y, si está en dólares, el costo en pesos con el tipo de cambio y su fecha (o «Sin tipo de cambio: no se sabe en pesos»). El mismo dato aparece como **Costo SI** en la información detallada del producto y en la pestaña de precios del producto. Un producto con precio pero sin costo en pesos (sin costo, o en dólares sin tipo de cambio) muestra «—» como markup debajo del precio: no se calcula, nunca un número viejo. Una **PC** (categoría 47) con lista de materiales vale, como un combo, la suma del costo SI de sus componentes por su cantidad (una PC dentro de otra PC también se cuenta por sus componentes; el producto base usa su propio costo SI); si algún componente no tiene costo, la PC muestra «—». Una PC sin lista de materiales (por ejemplo una AIO HP) tiene su propio costo SI, que sale de sus facturas de compra, como cualquier producto.

Los markups (**Clásica**, **Rebate**, **Oferta**, **Web Transf.**, cuotas y **PVP**) y los precios que la app calcula a partir de un markup se calculan sobre el **costo SI**, en la moneda del producto y pasado a pesos con el dólar del día. Si el producto todavía no tiene costo SI, se usa el costo de lista. Cuando cambia el costo SI de un producto, sus markups guardados (y los de los combos que lo incluyen) se recalculan solos; los precios no se tocan, salvo el precio Web Transferencia, que sigue a la clásica (markup de la clásica + el adicional del producto) si el producto tiene **Auto** tildado. También se recalcula cada vez que cambia el dólar o el precio de la clásica; ver la ayuda de **Tienda**. Cada vez que se escribe un precio del producto (a mano, con una acción masiva, por una promo de MercadoLibre aplicada, por la publicación Clásica más barata o por el alta desde el ERP), todos sus markups guardados se recalculan en ese mismo momento y el precio Web Transferencia sigue a la clásica si tiene **Auto** tildado; una promo que repite el precio guardado no cambia nada. Cuando cambia el dólar, los markups guardados de los productos con costo en dólares también se recalculan solos con el dólar nuevo (los precios no se tocan), así **Publicaciones ML** ordena y filtra por el mismo markup que se ve en Productos. Guardar el precio web desde el producto lo recalcula aunque **Auto** esté destildado (y lo vuelve a tildar). Si el producto no tiene costo en pesos (no tiene costo, o el costo está en dólares y no hay dólar cargado), el markup se ve vacío y la app no calcula precios desde el costo: avisa «Sin costo en pesos (sin costo, o costo USD sin tipo de cambio): no se calcula». El precio que cargues a mano se guarda igual, y las cuotas y el precio web transferencia guardados quedan como estaban.

Un producto **sin IVA cargado** no admite precios nuevos (Clásica, PVP ni cuotas): al guardar, la pantalla avisa que falta el IVA y no se guarda nada. Se carga en el ERP. Borrar un precio sí se puede.

En el modal de precios (el mismo en Productos, Publicaciones ML y Tienda), el costo del encabezado es el costo de lista del ERP: sin el permiso **Ver costos** (`productos.ver_costos`) se muestra «***». Los precios y markups que calcula el modal son los mismos tengas o no ese permiso; sin él, el costo en pesos con el que se calcularon tampoco viene en la respuesta cuando es el costo de lista (un producto sin costo SI). Si es costo SI, se ve igual para todos.

En vista Normal también se ven **Precio Rebate**, **Mejor Oferta** y **Web Transf.**

Junto al stock, un producto con una orden de compra abierta muestra un recuadro verde **+N en OC**: las N unidades que todavía faltan entrar por esa orden. El número de stock no cambia (no las suma); al pasar el mouse dice «N unidades pendientes de ingresar por orden de compra abierta». Sirve para saber si algo que está en 0 va a ingresar.

Filtros avanzados (panel **Filtros Avanzados**): presencia (Rebate, Mejor Oferta, Web Transferencia, Tienda Nube, Out of Cards), markup (Clásica, Rebate, Oferta, Web Transf.), estado (MercadoLibre, Estado MLA, Promos, precios mayoristas, Altas en el ERP, Ingresos, Tienda Oficial) y marcado por color.

**Ingresos** (en **Filtros Avanzados**) muestra lo que entró al depósito en los últimos días: **Nuevos ingresos** son los productos cuyo primer stock de la historia llegó en ese período; **Reingresos** son los productos que estaban en 0 y volvieron a tener stock en ese período. El período se elige en **Período de ingresos** (7, 15, 30, 60 o 90 días; 7 de entrada). Se combina con los demás filtros, queda en el enlace de la página y lo borra **Limpiar**; **Exportar** y los cálculos masivos trabajan sobre los mismos productos. Los combos no aparecen en este filtro porque no tienen movimientos propios en el ERP.

**Altas en el ERP** (antes **Productos Nuevos**) es otro filtro: los productos dados de alta en el ERP en los últimos 7 días, tengan stock o no. La tarjeta **✨ Altas (7 días)** (antes **Nuevos (7 días)**) cuenta esos mismos productos.

**Contexto de markup (tacticals)** (en **Filtros Avanzados**) elige para qué tiendas se calculan los sell out de los tacticals en las líneas bajo el costo y en el markup **c/ SO** (el sell out sumado a la ganancia, sobre el costo SI; el sell in no se resta del costo, ya está dentro del costo SI, así que no hay markup «c/ sell in» aparte). **Todas (como hoy)** (marcado de entrada) usa todos los tacticals. Al destildarlo aparecen las tiendas oficiales; con una o varias tiendas, **Por fuera** o **Tienda Nube** tildados, entra un tactical si aplica a alguna de las elegidas. Mientras no elijas ninguna, dice «Elegí al menos una tienda o canal; mientras tanto se ve como Todas.» y se ve como **Todas**. No filtra el listado: cambia solo qué tacticals de sell out suman a esas líneas.

Filtro de auditoría (panel **Auditoría**): usuario que modificó, tipo de modificación y rango de fechas (Desde/Hasta).

## Botones y acciones

- **Limpiar**: borra todos los filtros.
- **Exportar**: abre la exportación.
- **Calcular Web Transf.**: cálculo masivo (si tenés permiso).
- **Calcular PVP**: cálculo masivo de PVP (si tenés permiso).
- Al terminar, **Calcular Web Transf.** y **Calcular PVP** muestran qué productos quedaron sin calcular y el motivo de cada uno (por ejemplo, **Sin costo**).
- **Acciones masivas**: acciones sobre el conjunto filtrado (si tenés permiso).
- **Recalcular Cuotas Web/PVP**: recalcula cuotas para todos los productos filtrados (si tenés permiso y estás en vista cuotas/pvp).
- En cada fila, el precio se puede editar en línea (✓ guarda, ✗ cancela); también se editan Rebate, Web Transferencia y cuotas.
- **Toggle Rebate ON/OFF**, **Toggle Web Transferencia ON/OFF**, **Toggle Out of Cards**.
- Cada fila tiene un botón para ver información detallada del producto y para agregarlo a la banlist. Si el ERP no tiene costo para el producto, la información detallada y la ventana de precios muestran el costo como «—» (nunca 0).
- **Equipos**: gestiona equipos de color.
- **Borrado automático Clásica** (ícono de tacho en la fila, con permiso para editar el precio Clásica): los días sin stock (N), los días con publicaciones pausadas (N1; un precio guardado después de la pausa no se borra por esta condición), los días sin variación de precio (N2, 0 = no borrar por esta condición), la acción y el markup de seguridad propios del producto (vacío = valor global de Admin → Borrado Clásica), y su último borrado con **Restaurar** (solo si el producto ya no cumple ninguna de las dos condiciones de borrado; si no, el botón queda deshabilitado y dice el motivo). Si el borrado puso el precio con un markup (promedio o de seguridad), junto al precio Clásica aparece una etiqueta: **Prom.** (markup promedio de las últimas operaciones) o **Seg.** (markup de seguridad); al pasar el mouse muestra el markup, el precio, desde cuándo y la regla que lo originó. Un precio normal no lleva etiqueta, y cambiar el precio a mano la saca.
- **Verificar costo de envío**: si las publicaciones Clásica del producto tienen costos de envío distintos, junto al precio Clásica aparece la etiqueta **Verificar costo de envío**; al pasar el mouse dice el rango y cuál usa el markup (por ejemplo: «Envíos entre $6.790 y $8.290 en sus publicaciones Clásica; el markup usa el más alto ($8.290).»). El markup Clásica usa el envío del producto (el elegido para el producto o, si no hay elección, el más alto de sus publicaciones), así que una venta por una publicación con envío más barato deja más markup que el que se ve. Con un solo costo, o una sola publicación Clásica, no hay etiqueta.

## Preguntas frecuentes

**¿Cómo cambio entre vistas?**
Usá el botón **Normal / 📊 Cuotas / 💰 PVP** o el atajo Alt+V, que va ciclando entre las tres vistas.

**¿Cómo edito un precio?**
Hacé clic sobre el precio (si tenés permiso) y escribí el nuevo valor; confirmá con Enter o con ✓, cancelá con ✗ o Esc.

**¿Qué hace "Out of Cards"?**
Marca el producto como fuera de tarjetas; se puede tildar desde la columna de Rebate.

**¿Los filtros se recuerdan?**
No se guardan al salir de la pantalla y se aplican al listado completo de productos, no solo a la página visible; podés limpiarlos con **Limpiar** o **Limpiar Todos**.

**¿Dónde veo los lotes de sell in de un producto?**
Ya no hay lotes: se retiraron junto con los modos de costo, y la información detallada del producto ya no tiene la pestaña **Historial de lotes sell in**. El costo es el **costo SI**: el sell in lo baja a través de las facturas de compra. Se ve en la columna **Costo SI** y en la fila **Costo SI** de la información detallada (ver **Filtros y columnas**).

### Precio Clásica: la publicación activa más barata

El precio Clásica sigue solo a la **publicación Clásica activa más barata** del producto: el precio que paga hoy el comprador en esa publicación (con la promo que tenga aplicada). Si esa publicación se pausa, se cierra o se elimina, pasa a la siguiente más barata, y así hasta que no quede ninguna; sin publicaciones activas el precio no se toca (y el borrado automático por publicaciones pausadas decide).

- Las publicaciones del producto son las que **vinculamos nosotros** (las de **Publicaciones ML**), no las del reporte del ERP. Una publicación eliminada, cerrada o que Mercado Libre ya no tiene nunca cuenta, aunque el ERP la siga asociando al producto.
- Se recalcula cuando una publicación cambia de precio o de estado, cuando se aplica una promo, y una vez por día a las 06:30.
- Un precio cargado a mano (o con la acción masiva de markup, o un borrado) se respeta hasta que la publicación más barata cambie de precio o de estado después de esa edición. Los movimientos de otras publicaciones no lo pisan.
- Cada cambio automático queda en el historial del precio como «Precio Clásica = publicación más baja (MLA…)», sin usuario.

