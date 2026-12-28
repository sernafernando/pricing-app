# Tienda

Área: Productos
Ruta: Productos → Tienda
Permiso: Pedile a un administrador acceso a Tienda.

## Para qué sirve

Sirve para gestionar los productos de la tienda propia: precios gremio, precios web/transferencia, cuotas, markups sugeridos, colores, y configurar los markups de la tienda (pestaña **⚙️ Setup Markups**, solo si tenés permiso).

Los productos que en GBP pasan a la categoría **PRODUCCIÓN** (o a otra que no es para la venta) dejan de aparecer acá, en los exports, en los filtros y en las estadísticas: no se venden. Si en GBP vuelven a una categoría de venta, reaparecen solos en el próximo sync. Sus publicaciones de ML y Tienda Nube no se tocan.

## Cómo se usa

Arriba hay dos pestañas: **📦 Productos** y, si tenés permiso, **⚙️ Setup Markups**.

En **Productos** ves las tarjetas de estadísticas y el buscador **Buscar productos...**. Debajo está la barra de filtros (Stock, Precio, Marcas, Subcategorías, PM, Auditoría, Avanzados) y los botones **Limpiar**, **📊 Cuotas/Normal**, **💵 Gremio USD/💰 Gremio ARS**, **Sugerido ARS/USD**, **Auto-recalcular**, **Exportar**, **Calcular Web Transf.** y **Resetear Precios Gremio** (este último si tenés permiso).

La lista se actualiza cuando terminás de escribir en el buscador y siempre muestra el resultado de la última búsqueda. Un link de Tienda con una búsqueda abre directamente filtrado. Abajo, la paginación muestra el rango de la página (por ejemplo **Página 2 (51 - 100 de 120)**); cambiar marcas o subcategorías vuelve a la página 1.

La tabla se ordena haciendo clic en los encabezados. Cada fila muestra el producto y sus precios; los precios se pueden editar en línea.

La tabla que ves es la nueva: las columnas agrupadas (Producto, Costos, Mercado Libre, Lista, Web y Cuotas), el código y la casilla de selección fijos a la izquierda y el encabezado siempre visible. Ordena igual que la anterior (Shift+clic suma otra columna), edita igual y respeta los colores de las filas. La paginación y la barra de selección son las mismas. **Vista nueva** (arriba de la tabla, al lado de **Mostrar**) viene prendido: apagalo si preferís la tabla anterior. Tu navegador se acuerda de la elección.

Con la vista nueva, la parte de arriba se ordena como en **Publicaciones ML**:

- Las tarjetas pasan a una **franja de indicadores** más baja, con los mismos números. Un clic en un número aplica el mismo filtro que la tarjeta (por ejemplo **Stock sin $** muestra los productos con stock y sin precio); **Total productos** limpia los filtros.
- Debajo, **una sola barra** con el buscador, Stock, Precio, Marcas, Subcategorías, PM, Auditoría, Avanzados, **Limpiar**, **Gremio ARS/USD**, **Sugerido ARS/USD**, **Auto-recalcular**, **Exportar**, **Calcular Web Transf.** y **Resetear Precios Gremio** (los dos últimos si tenés permiso), el botón de **atajos de teclado** (⌨, lo mismo que **?**) y, al final, **Preset**, **Columnas** y **Filas finas**. Cada botón hace lo mismo que en la vista anterior y abre las mismas ventanas.

En la tabla nueva, al final de la barra:

- **Columnas** elige qué columnas ves y en qué orden (arrastrá cualquier columna a cualquier lugar, también fuera de su grupo; la primera queda fija); **Restablecer** vuelve a las de siempre. Las de **Cuotas** (3, 6, 9 y 12) arrancan apagadas: prendelas acá. El botón **Normal / 📊 Cuotas** es solo de la tabla anterior. Para cambiar el ancho de una columna, arrastrá el borde de su encabezado (doble clic lo devuelve a su ancho).
- **Preset** guarda las columnas, sus anchos y los filtros que tenés puestos con un nombre, para volver a ellos con un clic. **Predeterminado** son las columnas de siempre sin filtros. Los presets son tuyos; quien tiene permiso también puede guardarlos **compartidos**, para todos.
- **Filas finas** achica las filas, como la vista compacta de antes, para ver más productos a la vez: cada precio muestra el importe, su markup y, si el producto tiene sell out hoy, su **c/ SO** justo debajo; lo demás (c/IVA, la promo activa de la clásica con todo su detalle, el "(+x%)" y los topes de campaña) se ve al pasar el mouse sobre el precio. Lo que no entra se corta con "…" (la descripción completa también se ve al pasar el mouse). Un clic en el precio lo edita igual que siempre.
- **Ancho**: la tabla mide lo que suman sus columnas, así que achicar cualquier columna (la última incluida) achica la tabla; en una pantalla ancha puede quedar lugar libre a la derecha.

El teclado funciona en las dos tablas, con las mismas teclas: **Enter** activa la navegación, las flechas mueven la celda activa, **Enter** o **Espacio** editan, **0** a **7** ponen un color, **R**/**W**/**O** cambian rebate, web transferencia y out of cards, y **Shift+↑/↓** suma filas a la selección. En la tabla nueva las flechas recorren las columnas de precio que ves, en el orden en que las tenés. **?** muestra todos los atajos.

En la tabla nueva, un clic en un producto (en el código, la descripción, la marca, el stock o un costo; un clic en un precio lo edita) abre su **panel** al costado, como en Publicaciones ML. Tiene estas pestañas:

- **Precios** (la primera): cada precio con todo su detalle, el que **Filas finas** esconde: Precio Clásica con su c/ SO y su promo activa, Sugerido y Gremio (los dos en pesos y en dólares), Web Transf., Web Tarjeta (si tenés permiso) y las cuotas 3, 6, 9 y 12. Se editan igual que en la tabla y con los mismos permisos.
- **Producto**: código, descripción, marca, categoría, subcategoría, PM (el de su marca y categoría), estado, color (lo podés cambiar acá) y Costo / Costo SI.
- **Stock y compras**: el stock y las últimas compras (si tenés permiso para verlas).
- **Auditoría**: los cambios hechos desde la app al producto, los mismos de **Ver historial de cambios** de Productos y Tienda: cuándo (hora de Argentina), quién, qué tipo de cambio y cada valor antes → después, con el comentario y si fue un cambio **Masivo** (y a cuántos productos llegó). Del más nuevo al más viejo, de a 50 (**Ver más** trae los siguientes); **Tipo de cambio** filtra los que ya se cargaron. Se carga recién al abrir la pestaña. No dice si el cambio se hizo desde la pantalla, el MCP o un proceso automático: eso no se guarda. Los valores ocultan lo mismo que las pantallas de donde vienen: sin el permiso para ver costos (**productos.ver_costos**) no aparecen el costo de lista, el costo en pesos ni el PPP de un producto (el costo SI y el markup sí, como en Productos y Tienda); en un cambio de costo de una venta, el costo, la ganancia y el markup siguen los permisos de la pantalla de esa venta (**Ventas por fuera** o **Tienda Nube**). Un cambio que se queda sin valores muestra quién, cuándo y qué tipo de cambio, sin renglones; en **Ver historial de cambios** la celda muestra **-**.
- **Acciones**: los botones que en la tabla anterior están en la columna **Acciones** (información, detalle de pricing, historial, mercado, configuración de cuotas, color y banlist), cada uno con su permiso. Además está **Borrado automático Clásica y restaurar** (con permiso para editar el precio Clásica): los días de borrado propios del producto y su último precio Clásica borrado, con **Restaurar**. La tabla nueva no tiene esa columna.
- **Mercado** (en **Acciones**, con permiso para ver datos de mercado): abre en una ventana cuánto vende **todo MercadoLibre** de este producto según Nubimetrics, aproximado, al lado de nuestro stock y precio lista ML. Pide los datos solo al tocar **Buscar en el mercado**. Con acceso a Productos usa el EAN y el modelo de la ficha del producto; si no, el código y el nombre de la fila.
- **Publicaciones ML**: las publicaciones del producto en Mercado Libre, solo para ver (si tenés permiso para la información de Mercado Libre). Muestra lo que el sistema tiene guardado (estado, lista, precio y catálogo), sin consultar a Mercado Libre, así abre al instante.

Con el teclado, en la navegación, **P** abre o cierra el panel de la fila marcada; con el panel abierto, **↑** y **↓** pasan al producto anterior o siguiente (en la misma pestaña). La **X** o **Esc** cierran el panel (si está abierto el **Historial de Cambios** encima, **Esc** cierra primero ese historial); en el celular el panel ocupa toda la pantalla y **‹ Tienda** vuelve a la lista.

Las columnas, los anchos y el último preset se guardan en tu usuario (los ves igual desde otra computadora); **Filas finas**, en este navegador.

En el **celular**, la vista nueva muestra una **tarjeta por producto** en lugar de la tabla: código, marca, stock, la descripción y los precios principales (Clásica, Sugerido, Gremio y Web Transf., los que tengas prendidos en **Columnas** desde la computadora), cada uno con su importe (todos con el mismo formato, por ejemplo $ 90.000,00), su markup debajo y su **c/ SO** si tiene sell out; el lápiz al lado del Gremio indica un precio manual. La tarjeta toma el color de la fila. Tocá una tarjeta para abrir su panel en toda la pantalla (empieza en **Precios**, donde se ve el detalle y se edita); **‹ Tienda** vuelve a la lista. Arriba quedan los indicadores (deslizalos de costado), el buscador y el botón **Filtros**, que abre una hoja con los mismos filtros y acciones de la barra (Stock, Precio, Marcas, Avanzados, Limpiar, Exportar, …), más **Vista nueva** (apagado muestra la tabla anterior) y **Mostrar** (cuántos productos por página); el número al lado de **Filtros** dice cuántos tenés puestos. La paginación es la misma de siempre. En el celular no se seleccionan filas.

Con **Vista nueva** destildada, en el **celular** la tabla anterior se corre de costado con la descripción fija; tocá una fila para verla completa. Tocar un precio que podés editar (Sugerido, Gremio, Web Transf. o una cuota) lo edita ahí mismo.

En el **celular**, las tablas de **Setup Markups** se corren de costado, con la marca o el producto siempre a la vista, para llegar a los botones de editar y borrar. Al tocar un markup (o su lápiz) se abre una ficha abajo con el nombre, el número y los botones **Guardar** y **Cancelar** juntos; podés escribir los decimales con coma o con punto.

## Filtros y columnas

Una marca sin ningún producto en stock no aparece en el filtro de marca, salvo que esté en **Admin → Marcas sin stock**. Si ya la tenías elegida, el filtro sigue funcionando y la marca se ve tildada.

En **⚙️ Setup Markups** tampoco aparece una marca sin stock, salvo que ya tenga un markup configurado o esté en **Admin → Marcas sin stock**.

En **Markups por marca** se puede poner el mismo **Markup Gremio** a varias marcas juntas: tildá las marcas (o usá **Seleccionar filtradas** para las de la búsqueda actual, o **Seleccionar todas**), escribí el % y tocá **Aplicar a N marcas**. La app pide confirmar diciendo cuántas marcas cambian. La selección se mantiene aunque cambies la búsqueda. Solo cambia el Markup Gremio: el Sugerido de cada marca queda como estaba.

En **⚙️ Setup Markups**, guardar el **Sugerido** de una marca o de un producto cambia solo el Sugerido: el **Markup Gremio** queda como esté guardado, aunque la página muestre uno viejo porque otra persona lo cambió. Si a un producto le borraron su markup propio mientras tenías la página abierta, no se guarda y un mensaje lo avisa.

**Sugerido en dólares.** El botón **Sugerido ARS** pasa la columna **Precio Sugerido** a dólares (**Sugerido USD**), igual que **Gremio ARS/USD** con el Gremio y con el mismo dólar (el de venta del día): el precio sin IVA y con IVA se ven como **U$S 40,47**. Los dos botones son independientes. Si no hay dólar del día, el Sugerido sigue en pesos y la columna dice **ARS**. El markup no cambia. En las tarjetas del celular el precio dice **Sugerido USD**, y en el panel de la fila se ve también en la otra moneda.

Columnas principales: código, descripción, marca, stock (centrado), costo, precio sugerido y precio gremio (cada uno en ARS o USD según su botón), cuotas y web/transferencia. En vista cuotas se muestran las cuotas.

Si el borrado automático del precio Clásica puso el precio con un markup, junto al precio Clásica (en la tabla, en el panel y en la tarjeta del celular) aparece la etiqueta **Prom.** (markup promedio) o **Seg.** (markup de seguridad), con el detalle al pasar el mouse; un precio normal no lleva etiqueta (ver Productos). Si las publicaciones Clásica del producto tienen costos de envío distintos, junto al precio Clásica (en la tabla, en el panel y en la tarjeta del celular) aparece la etiqueta **Verificar costo de envío**: al pasar el mouse dice el rango y cuál usa el markup; con un solo costo no hay etiqueta (ver Productos). **Precio Clásica** muestra, debajo de su precio y su markup, la **promo que puso ese precio Clásica** (cuando el precio Clásica se pone al aplicar una promo de Mercado Libre), con el mismo detalle que **Publicaciones ML** muestra en **Activa ahora**: el tipo y la marca **Aplicada**, el nombre, las fechas, el costo vendedor y la cofinanciación de ML (en las promos cofinanciadas), el precio de la promo con el precio de antes tachado y **Tu markup** (con su c/ SO si el producto tiene sell out hoy). El precio de esa promo es siempre el precio Clásica de la fila: nunca aparece una promo con otro precio ni la de otra publicación, y no muestra PVP. Si el precio Clásica se cargó a mano (o se cambió a mano después de la promo), no aparece ninguna promo. La columna ya no muestra el Rebate (ni su c/ SO ni En cards / Out of Cards); el rebate se sigue activando y filtrando igual. En el celular la tarjeta lo dice en una línea **Promo activa: …** debajo de Clásica.

Junto al stock (en la tabla nueva, en la anterior y en las tarjetas del celular), un producto con una orden de compra abierta muestra un recuadro verde **+N en OC**: las N unidades que todavía faltan entrar por esa orden. El número de stock no cambia (no las suma); al pasar el mouse dice «N unidades pendientes de ingresar por orden de compra abierta». Sirve para saber si algo que está en 0 va a ingresar.

**Ingresos** (en **Avanzados**, en la vista nueva y en la anterior) muestra lo que entró al depósito en los últimos días: **Nuevos ingresos** son los productos cuyo primer stock de la historia llegó en ese período; **Reingresos** son los productos que estaban en 0 y volvieron a tener stock en ese período. El período se elige en **Período de ingresos** (7, 15, 30, 60 o 90 días; 7 de entrada). Se combina con los demás filtros, queda en el enlace de la página y lo borra **Limpiar**; **Exportar** y los cálculos masivos trabajan sobre los mismos productos. Los combos no aparecen en este filtro porque no tienen movimientos propios en el ERP.

**Altas en el ERP** (antes **Productos Nuevos**) es otro filtro: los productos dados de alta en el ERP en los últimos 7 días, tengan stock o no. La tarjeta **✨ Altas (7 días)** (antes **Nuevos (7 días)**) cuenta esos mismos productos.

**Sin MLA** son los productos sin ninguna publicación en Mercado Libre. Los que tuvieron publicaciones y las tienen todas borradas llevan la etiqueta **Publicaciones borradas** junto al nombre; entran todos los que tienen stock, y hay que publicarlos de nuevo. Uno que estuvo publicado hace mucho puede entrar sin la etiqueta, si ya no tenemos los datos de esa publicación. Si queda al menos una publicación, aunque esté pausada, el producto no es **Sin MLA**. Los números de la tarjeta son los de la lista que abre cada uno, y **Exportar** trabaja sobre los mismos productos.

La columna **Costo SI**, al lado de **Costo**, muestra el costo SI del producto en su moneda (el costo sobre el que se calculan los markups; se puede ordenar por ella). Si el producto todavía no tiene costo SI, muestra el costo de lista con **lista** al lado y más chico; sin costo, «—» (nunca 0). Con el mouse encima se ve desde cuándo rige y, si está en dólares, el costo en pesos con el tipo de cambio y su fecha. Un producto con precio pero sin costo en pesos (sin costo, o en dólares sin tipo de cambio) muestra «—» como markup debajo del precio: no se calcula, nunca un número viejo.

La columna **Costo** ocupa una sola línea: el costo en su moneda. Es el costo de lista del ERP, no el costo SI: solo se ve con el permiso **Ver costos** (`productos.ver_costos`); sin él la columna (y el Costo del panel) muestra «***» y su encabezado no ordena, y **Exportar → Vista actual** deja vacía su columna Costo. El **Costo SI** y todos los markups se ven igual, tengas o no ese permiso. No hay costo «c/ sell in»: el sell in ya está dentro del costo SI. Debajo del markup de **Sugerido**, **Gremio** y **Web Transf.** aparece el markup **c/ SO** si el producto tiene sell out hoy: el sell out sumado a la ganancia, sobre el **costo SI** del producto. El sell in no se resta del costo (ya está dentro del costo SI), así que no hay markup «c/ sell in» aparte. Se calcula con el neto de cada precio de Tienda, no con el de Mercado Libre: en Sugerido y Gremio, el precio sin IVA sin el % de costo D; en Web Transf., el precio sin IVA menos la comisión de Tienda Nube y el % de costo D. El sell out de Sugerido y Gremio sale de los tacticals que aplican a ventas por fuera, y el de Web Transf. de los que aplican a Tienda Nube; un tactical solo para tiendas oficiales de Mercado Libre no suma acá. Un sell out que es un % del precio usa el precio con IVA de esa columna. **Precio Clásica** y las **cuotas** también muestran **c/ SO**, con su propio neto de Mercado Libre y el sell out de las ventas de Mercado Libre sin tienda oficial (como en Productos); un % del precio usa el precio de lista de Mercado Libre. Si una campaña tiene tope, debajo del **c/ SO** dice **vendidas X / tope Y** (o cuánto queda del tope de monto); al llenarse el tope, ese sell out deja de mostrarse. Una campaña de **Monto total** muestra una estimación por unidad mientras está vigente: lo que le toca al producto según el reparto de la campaña, dividido por las unidades que ya vendió más la próxima. Un **pack o combo** muestra el sell out de sus componentes: el de cada componente por las unidades que trae el pack (un pack x5 suma 5 veces el sell out de la unidad), porque al venderse el pack la campaña se acredita por cada componente.

Los precios **Gremio** y **Sugerido**, los markups de las cuotas y el markup de un precio gremio cargado a mano se calculan sobre el **costo SI** en pesos (el costo promedio con sell in; si el producto no tiene, su costo de lista). Gremio = costo SI × (1 + costo D) × (1 + markup gremio); Sugerido = costo SI × (1 + costo D) × (1 + markup clásica + markup sugerido). Todos los precios de Tienda usan el % de **Costo D** de las constantes de pricing, no el de varios (que sigue en los precios de ML). Ordenar por Gremio o Sugerido usa esos mismos precios, y **Exportar** (Lista Gremio y Lista Sugerido) da los mismos números. El precio gremio cargado a mano no cambia. Si el costo SI está en dólares y no hay tipo de cambio, o el producto no tiene costo, no hay precio Gremio ni Sugerido (la celda dice «Sin costo en pesos: no se calcula») y esos markups quedan vacíos: nunca se calculan sobre el costo de lista ni sobre 0. Un combo cuesta la suma de sus componentes; un componente que el sistema no trae del ERP como producto (por ejemplo, de la categoría PRODUCCIÓN) toma su costo de lista de GBP. Si ese costo es 0 o no está, el combo no tiene precio.

El markup de **Web Transf.** se calcula en el momento con el dólar, el % de costo D y la comisión de Tienda Nube de hoy y el **costo SI** del producto, sobre el precio Web Transf. guardado: es el mismo neto y el mismo costo que el **c/ SO** de abajo, así que el **c/ SO** nunca es menor que el markup. El precio no cambia: si querés que el precio siga al dólar, usá **Calcular Web Transf.** Ordenar por Web Transf., el filtro de markup Web Transf. y la tarjeta **Markup negativo → Web** usan ese mismo markup. Sin costo SI en pesos, el markup queda en «-». (En **Productos** el markup Web Transf. sigue siendo el guardado.)

Filtros avanzados: presencia (Rebate, Mejor Oferta, Web Transferencia, Tienda Nube, Out of Cards), markup y estado. Filtro de auditoría por usuario, tipo y rango de fechas.

## Notebooks y PCs

En la vista nueva, el selector **Todos / Notebooks / PCs**, al lado de **Mostrar**, cambia el catálogo:

- **Notebooks** muestra una fila por **modelo base**: la notebook sobre la que se arman las variantes en el ERP. El botón con la flecha y un número, en la celda del código, abre sus **variantes**: los combos armados sobre ella, por ejemplo con más memoria, otro disco o Windows. Una variante armada sobre otra variante queda bajo la misma notebook base.
- **PCs** muestra cada PC en una fila, aunque esté armada como combo de componentes.
- Después de la descripción hay **una columna por característica**, agrupadas por componente: **Procesador** (marca, línea, modelo), **Memoria**, **Pantalla** (solo notebooks), **Almacenamiento**, **Sistema operativo**, **Placa de video** y, en las PCs, **Gabinete**, **Fuente**, **Mother** y **Refrigeración**. Se cargan en la ficha del producto.
- En una variante, lo que cambia respecto de su modelo base se ve **resaltado**; lo que es igual aparece más tenue.
- Los precios, el **c/ SO**, los costos y el panel del producto (con sus **Publicaciones ML**) son los de siempre de Tienda, con los mismos permisos. Un clic en una fila, sea base o variante, abre su panel.
- **Filtros**: **Con stock** y un botón por componente. Cada botón abre sus campos en cascada: por ejemplo, Procesador muestra Marca, Línea y Modelo. Cada opción dice cuántos productos la tienen con los demás filtros puestos. Si elegís **Intel**, en Modelo quedan solo los modelos Intel. Podés tildar varios valores del mismo campo (Intel y AMD); filtros de campos distintos se suman (Intel y 16 GB). **Limpiar filtros** los saca todos. La búsqueda de arriba también filtra.
- Un modelo aparece si él o alguna de sus variantes cumple la búsqueda y los filtros; en ese caso su spoiler se abre solo y muestra las variantes. Se pagina por modelos, de a 20.
- **Todos** vuelve al listado de siempre, con todos sus filtros.

## Web Transferencia sigue a la clásica

El precio **Web Transf.** se calcula para ganar el markup de la clásica **más** el adicional del producto (el «+n %»). Si la clásica gana 5 % y el adicional es +15 %, la web transferencia gana 20 %. El markup de la clásica es el de hoy: su precio sobre el **costo SI** al dólar del día.

Se recalcula solo cuando cambia algo de eso: el precio de la clásica (edición, edición rápida o acción masiva de markup), el costo SI del producto y **cada vez que cambia el dólar**. Si el producto no tiene precio clásica, gana solo el adicional sobre su costo. Si no hay costo en pesos, el precio web queda como estaba.

El editor de **Web Transf.** (clic en el precio o la tecla **W**) se abre solo con el permiso **Activar/desactivar web transf** (`productos.toggle_web_transferencia`), el mismo que pide el guardado; sin él, el precio se ve pero no se edita. **Calcular Web Transf.** y **Exportar** trabajan sobre exactamente los productos que muestra la lista, con todos sus filtros (búsqueda, **Sin stock**, **Sin precio**, **Web Transferencia**, **Tienda Nube**, etc.). Exportar deja afuera los que no tienen el precio que exporta.

Al editar la Web Transf. de un producto:

- **🔒** conserva el adicional en el cálculo masivo; el precio igual sigue a la clásica con ese adicional.
- **Auto** (tildado por defecto) hace que el precio siga a la clásica. Destildado, el precio queda fijo (📌) y solo cambia cuando lo editás vos o usás **Calcular Web Transf.**

En **⚙️ Setup Markups → Configuración Global** se elige el **Redondeo Web Transf.** (a $1, $10, $100 o $1.000; por defecto $10) y el **Piso Web Transf. %**: la ganancia mínima del precio web aunque clásica + adicional dé menos (desactivado por defecto). El piso no se aplica a un producto al que se le pidió un % menor por la IA conectada: queda en ese % hasta que alguien guarde su Web Transf. desde la pantalla o con **Calcular Web Transf.** Al cambiar cualquiera de los dos se recalculan todos los precios web que siguen a la clásica.

Cada precio web que cambia queda registrado con el precio anterior, el nuevo y por qué cambió.

## Botones y acciones

- **Exportar**: exporta el listado.
- **Buscar en la tabla** (arriba de la tabla, en la vista nueva y en la anterior, o **Ctrl+F**): busca en **todo** el listado, no solo en la página que se ve (el Ctrl+F del navegador solo encuentra lo que está en pantalla). Escribí descripción, código, EAN o marca y apretá **Enter**: el listado va a la página donde está el producto, lo trae a la vista y marca la fila en amarillo. Al lado dice en cuál vas (por ejemplo **2 de 7**). **Enter** va al siguiente, **Shift+Enter** al anterior, **Esc** cierra. No filtra: el listado sigue igual, con sus filtros y su orden. **Ctrl+F** (o **Cmd+F** en Mac) lo abre desde cualquier lugar de la página; un segundo **Ctrl+F** dentro del buscador abre el del navegador. En **Notebooks** y **PCs**, **Ctrl+F** lleva a la búsqueda de arriba. No está en las vistas **Notebooks** y **PCs** (sus filas son los grupos del catálogo) ni en el celular. Si hay más de 500 coincidencias se recorren las primeras 500.
- **Calcular Web Transf.**: cálculo masivo (si tenés permiso): pone el adicional elegido (salvo en los productos con 🔒) y calcula el precio con la clásica de hoy, el piso y el redondeo. Al terminar muestra qué productos quedaron sin calcular y por qué.
- **Resetear Precios Gremio**: elimina todos los precios gremio manuales (si tenés permiso).
- Editar en línea: precios gremio, cuotas, web/transferencia, markup sugerido; ✓ guarda, ✗ cancela. Vaciar el markup sugerido quita solo el del producto (vuelve a valer el de su marca): su Markup Gremio propio queda como estaba. Con Ctrl + clic en el Gremio se carga un markup y el precio se arma sobre el costo SI con el % de varios vigente (el de **Constantes de pricing**); sin costo SI en pesos, o si no se pudieron leer las constantes, no se puede: cargá el precio.
- **Toggle Rebate**, **Toggle Web Transferencia**, **Toggle Out of Cards**.
- Asignar color a un producto o a varios seleccionados.
- Configurar cuotas individuales desde el ícono de configuración.
- Agregar producto a la banlist.

## Preguntas frecuentes

**¿Qué diferencia hay entre vista Normal y Cuotas?**
El botón **Normal / 📊 Cuotas** alterna las columnas de cuotas.

**¿Cómo cambio el precio gremio entre ARS y USD?**
Usá el botón **💵 Gremio USD / 💰 Gremio ARS**.

**¿Por qué el markup c/ SO de Web Transf. es distinto del de Gremio?**
Cada columna toma el sell out del canal por el que se vende ese precio (Tienda Nube para Web Transf., por fuera para Sugerido y Gremio) y, si es un % del precio, el precio de esa columna. El costo SI es el mismo en todas.

**¿Qué hace Resetear Precios Gremio?**
Elimina todos los precios gremio cargados a mano y vuelve al cálculo automático.
