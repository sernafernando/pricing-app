# Auditoría de stock

**Dónde está:** menú lateral → **Reportes** → **Auditoría de stock** (`/auditoria-stock`).
**Permiso:** **Ver auditoría de stock** (el mismo de siempre). No hace falta el permiso de Métricas.

Muestra cuánto stock hay, cuánto vale y cómo rota, por marca, categoría o producto.

Es la pantalla de **Métricas** en vista de auditoría: la barra de arriba, el **Período**, los filtros, los paneles, **Indicadores** y **Columnas** funcionan igual que en Métricas. Cambian solo los indicadores y la tabla.

## Qué hay en la pantalla

- Arriba, **Buscar** (título, MLA, SKU/EAN o producto) y el **Período**, igual que en Métricas. El período cambia las columnas de ventas (unidades, facturado, Total Gauss y markup del período; las ventanas 7D y 30D terminan en el último día del período). El stock y su valor son siempre los de hoy, y **Última venta**, **Ageing** y **Cobertura** se cuentan siempre hasta hoy.
- **Filtros**:
  - **Marca**, **Categoría**, **Subcategoría** y **PM**. Cada lista ofrece lo que queda con los demás filtros puestos. Con **Acceso solo TP-Link** no aparece **Marca**: solo se ve TP-Link.
  - **Canal** (**ML**, **Por fuera**, **Todo**): aparece solo si tenés permiso para más de un canal de Métricas. Cambia solo las columnas de ventas. Sin ese permiso la auditoría usa el canal ML.
  - **Tienda**, **Estado** y **Tipo** de publicación (también para excluir), como en Métricas.
  - **Promo aplicada**: con o sin una promoción iniciada en ML.
  - **Ocultar sin stock** (apagado al entrar): deja afuera los productos con stock total (ERP + Full) en 0.
  - Los filtros de Métricas que no aplican a la auditoría (agrupar, comparar, solo con ventas, ageing, alertas, publicidad, costos TP, empresa y vendedor) no aparecen en esta vista.
- **Indicadores** (todos siguen a los filtros):
  - **Valor stock ERP**, **Valor stock Full** y **Valor stock total**, en USD y abajo en pesos, a costo SI sin IVA con el dólar BNA de hoy. Si hay productos con stock y sin costo, abajo dice cuántos: su stock no suma a esos valores.
  - **Unidades**: ERP, Full y total.
  - **Con stock sin publicación activa**: cuántos productos y cuánto valen.
  - **Productos con stock**: con promo aplicada, sin promo aplicada y total. Si no se puede saber qué promos están aplicadas, muestra **—**.
  - Con **Indicadores** (arriba a la derecha) ocultás o mostrás cada uno. Todos se ven al entrar; lo que elijas queda guardado en este navegador. Ocultar uno no cambia ningún número.
- **Auditoría de stock**: la tabla, con **Ver por** (Marca, Categoría o Producto), **Columnas** (cada columna y cada gráfico se puede ocultar), presets y **Exportar** a Excel. Un clic en una marca o categoría baja al nivel siguiente; un clic en una publicación la abre en **Publicaciones ML**, en otra pestaña.

Un PM ve solo los productos de sus marcas y categorías.

El período, la búsqueda y los filtros quedan en la dirección de la página: al recargar o al compartir el link se ve lo mismo.

> Un link viejo a la auditoría (el de **Publicaciones ML**, o uno de **Métricas** con **Ocultar sin stock**) abre esta pantalla si tenés el permiso de la auditoría, aunque tengas también el de Métricas, igual que la entrada de alguien que solo tiene el permiso de la auditoría. Sin ese permiso, el link abre **Publicaciones ML** o **Métricas** como siempre.
