# Auditoría de stock

**Dónde está:** menú lateral → **Reportes** → **Auditoría de stock** (`/auditoria-stock`).
**Permiso:** **Ver auditoría de stock** (el mismo de siempre). No hace falta el permiso de Métricas; con él se ven además los indicadores de Métricas.

Muestra cuánto stock hay, cuánto vale y cómo rota, por marca, categoría o producto.

Es la pantalla de **Métricas** en vista de auditoría: la barra de arriba, el **Período**, los filtros, los paneles, **Indicadores** y **Columnas** funcionan igual que en Métricas. Cambia solo la tabla (con su **Ver por** en lugar de **Agrupar por**), y a los indicadores de Métricas se suman los del stock.

## En el celular

- **Canal** queda a la vista. Los demás filtros están en el botón **Filtros**, que dice cuántos hay puestos. Se aplican al tocarlos, igual que en la computadora; **Limpiar** los saca, junto con la búsqueda y el período.
- Dentro de **Filtros**, tocá **Producto**, **Publicación** o **Cálculo** para abrir esas opciones. **Comparar con**, **Costos TP** y **Publicidad** están en **Cálculo** y no se cuentan en el botón, porque no achican la lista.
- Corré la tabla de costado: la primera columna (marca, categoría o producto) queda a la vista, más angosta que en la computadora.

## Qué hay en la pantalla

- Arriba, **Buscar** (título, MLA, SKU/EAN o producto) y el **Período**, igual que en Métricas. El período cambia las columnas de ventas (unidades, facturado, Total Gauss y markup del período; las ventanas 7D y 30D terminan en el último día del período). El stock y su valor son siempre los de hoy, y **Última venta**, **Ageing** y **Cobertura** se cuentan siempre hasta hoy.
- **Filtros**. Todos cambian por igual la tabla, los indicadores y los paneles:
  - **Marca**, **Categoría**, **Subcategoría** y **PM**. Cada lista ofrece lo que queda con los demás filtros puestos. Con **Acceso solo TP-Link** no aparece **Marca**: solo se ve TP-Link.
  - **Canal** (**ML**, **Por fuera**, **Todo**): aparece solo si tenés permiso para más de un canal de Métricas. Cambia las columnas de ventas y los indicadores de Métricas; el stock no cambia. Sin ese permiso la auditoría usa el canal ML.
  - **Tienda**, **Estado** y **Tipo** de publicación (también para excluir), como en Métricas.
  - **Promo aplicada**: con o sin una promoción iniciada en ML.
  - **Stock**: con un clic deja solo esos productos y con otro los oculta. El número de cada opción cuenta filas de la tabla.
    - **Con stock**, **Sin stock** y **Sin dato** miran el stock del ERP, que es el del **depósito 1**. No cuentan Full. Un producto dice **Sin dato** cuando GBP no informa su stock, o cuando tiene cargado 99.999.999: así marca GBP los productos cuyo stock no controla. No es una cantidad real y no suma en ningún total.
    - Un producto con stock que está en la lista de **Sin MLA** que no se publican tiene su fila, con la marca **No se publica**. Su stock suma. Lo mismo con los de la **Banlist** de productos, que dicen **En la Banlist**.
    - Una **PC armada con partes** no tiene stock propio: al lado del nombre dice cuántas **se pueden armar** con el stock de sus partes. Ese número no suma en unidades, valores, indicadores, marcas ni categorías; en el Excel va en su propia columna, **Se pueden armar**. Cada parte cuenta una sola vez, en su fila, y por eso la PC está en **Sin stock**. Las unidades que ya están en Full sí suman. Una PC que se compra hecha tiene su stock, como cualquier producto.
    - Toda parte de una PC que tenga stock tiene su fila, aunque esté inactiva o su categoría no se venda: ahí dice **Parte de PC**.
    - Los productos de la categoría **Producción** de GBP que tengan stock tienen su fila, con la marca **Producción**, y su stock suma. En Productos, Tienda y las exportaciones siguen sin salir.
    - Un producto con stock cuyas publicaciones están todas eliminadas en ML tiene su fila y cuenta en **Con stock sin publicación activa**.
    - Las **bases** de esas PCs, y cualquier otra parte que no está en Productos, también tienen su fila. Su stock se lee de GBP aparte, una vez por día. Si la última lectura tiene más de un día y medio, dicen **Sin dato** (pasá el mouse para ver la fecha) y no suman.
    - La **Cobertura** y la **Rotación** de una PC armada se calculan con lo que se puede armar. En la fila de una marca o una categoría no entran, salvo lo que está en Full.
    - **Con stock, esté donde esté**: hay stock en el ERP (depósito 1) o en Full, contando las variantes y los packs del producto. Con uno alcanza. Reemplaza a **Ocultar sin stock**: los links viejos siguen andando.
  - **Solo con ventas en el período**, **Ageing** y **Alertas** (con el permiso de Métricas): como en Métricas, sobre las ventas del canal elegido. **Solo con ventas** viene apagado, para que se vea también el stock que no se vendió. Un producto aparece si él o una de sus variantes cumple.
  - **Empresa**, **Vendedor**, **Costo** y **Con IVA** (en **Por fuera** y **Todo**, como en Métricas): cambian las ventas de la tabla y de los indicadores. **Con IVA** es la misma elección guardada de Métricas, y el título de **Facturado** dice con cuál está.
  - **Comparar con**, **Costos TP** y **Publicidad**: solo con el permiso de Métricas (los dos últimos, además, con el de ver ganancia). Vienen apagados y cambian los indicadores de Métricas, no las columnas de la tabla.
- **Indicadores de Métricas** (con el permiso de Métricas): los mismos de esa pantalla, en el mismo orden, con su comparación. Con el mismo período y los mismos filtros dan el mismo número en las dos.
  - Siguen a todos los filtros de la pantalla, también a **Promo aplicada** y **Stock**. En las ventas por fuera, que no tienen publicación, esos dos dejan las ventas de los productos que la auditoría muestra.
  - En **Todo**, **Tienda ML** y **Publicación (solo ML)** achican solo las ventas de ML de estos indicadores, como en Métricas. En **Por fuera** dejan las ventas de los productos que tienen una publicación así.
  - Se cargan aparte de la tabla: si una de las dos cosas falla, la otra se ve igual.
- **Indicadores del stock** (todos siguen a los filtros):
  - **Valor stock ERP**, **Valor stock Full** y **Valor stock total**, en USD y abajo en pesos, a costo SI sin IVA con el dólar BNA de hoy. Si hay productos con stock y sin costo, abajo dice cuántos: su stock no suma a esos valores.
  - **Unidades**: ERP, Full y total.
  - **Con stock sin publicación activa**: cuántos productos y cuánto valen.
  - **Productos con stock**: con promo aplicada, sin promo aplicada y total. Si no se puede saber qué promos están aplicadas, muestra **—**.
  - Con **Indicadores** (arriba a la derecha) ocultás o mostrás cada uno, los de Métricas y los del stock. Todos se ven al entrar; lo que elijas queda guardado en este navegador. Ocultar uno no cambia ningún número.
- **Ranking de marcas** (con el permiso de Métricas), debajo de los indicadores: las cinco marcas primeras del período, cada una con sus **Ventas**, **Monto**, **Unidades** y, con el permiso de ver ganancia, **Ganancia** y **Markup**. **Ordenar por** solo cambia el orden (y con él pueden entrar otras marcas entre las cinco). En el celular, las cifras de cada marca van debajo de su nombre. Es el mismo panel de Métricas y sigue al período y a todos los filtros de la pantalla. Con **Paneles** lo quitás o lo movés; quitarlo en Métricas no lo quita acá, ni al revés. Con **Acceso solo TP-Link** no aparece.
- **Ventas por día** y **Envíos** (con el permiso de Métricas): los mismos paneles de Métricas, con los filtros de esta pantalla. También se quitan o se mueven con **Paneles**, sin cambiar los de Métricas.
- **Auditoría de stock**: la tabla, con **Ver por** (Marca, Categoría o Producto), **Columnas** (cada columna y cada gráfico se puede ocultar), presets y **Exportar** a Excel. Un clic en una marca o categoría baja al nivel siguiente; un clic en una publicación la abre en **Publicaciones ML**, en otra pestaña.
  - Un **preset** guarda las columnas, el nivel, el orden y los filtros. Uno guardado antes de este cambio no tiene filtros: al aplicarlo, los limpia.
  - **Filas finas** (arriba a la derecha) achica las filas, y vale también para Métricas.
  - **Buscar en la tabla** aparece en **Ver por: Producto**: marca el producto y pasa de página hasta él, sin filtrar.
  - Si el ERP no informa el stock de un producto, la tabla y el Excel lo dejan sin número: no es un 0.

Un PM ve solo los productos de sus marcas y categorías.

El período, la búsqueda y los filtros quedan en la dirección de la página: al recargar o al compartir el link se ve lo mismo.

> Un link viejo a la auditoría (el de **Publicaciones ML**, o uno de **Métricas** con **Ocultar sin stock**) abre esta pantalla si tenés el permiso de la auditoría, aunque tengas también el de Métricas, igual que la entrada de alguien que solo tiene el permiso de la auditoría. Sin ese permiso, el link abre **Publicaciones ML** o **Métricas** como siempre.
