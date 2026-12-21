# Auditoría de stock

**Dónde está:** menú lateral → **Reportes** → **Auditoría de stock** (`/auditoria-stock`).
**Permiso:** **Ver auditoría de stock** (el mismo de siempre). No hace falta el permiso de Métricas.

Muestra cuánto stock hay, cuánto vale y cómo rota, por marca, categoría o producto.

## Qué hay en la pantalla

- Arriba, los filtros:
  - **Buscar**: por título, MLA, SKU/EAN o producto.
  - **Marca**, **Categoría**, **Subcategoría** y **PM**: los mismos filtros de Métricas. Cada lista ofrece lo que queda con los demás filtros puestos.
    Con **Acceso solo TP-Link** no aparece **Marca**: solo se ve TP-Link.
  - **Canal** (**ML**, **Por fuera**, **Todo**): aparece solo si tenés permiso para más de un canal de Métricas. Cambia solo las columnas de ventas (ventas, markup, facturado, última venta, ageing y cobertura). Sin ese permiso la auditoría usa el canal ML.
  - **Ocultar sin stock** (apagado al entrar): deja afuera los productos con stock total (ERP + Full) en 0.
- **Valor stock**: el valor del stock **ERP**, **Full** y **total**, en USD y abajo en pesos, a costo SI sin IVA con el dólar BNA de hoy. Sigue a los filtros.
- **Auditoría de stock**: la tabla, con **Ver por** (Marca, Categoría o Producto), **Columnas**, presets y **Exportar** a Excel. Un clic en una marca o categoría baja al nivel siguiente; un clic en una publicación la abre en **Publicaciones ML**, en otra pestaña.

Un PM ve solo los productos de sus marcas y categorías.

La búsqueda, los filtros de producto, el canal y **Ocultar sin stock** quedan en la dirección de la página: al recargar o al compartir el link se ve lo mismo.

> Antes la auditoría eran dos paneles dentro de **Métricas**. Un link viejo a la auditoría (el de **Publicaciones ML**, o uno de **Métricas** con **Ocultar sin stock**) abre esta pantalla si tenés el permiso de la auditoría, aunque tengas también el de Métricas, igual que la entrada de alguien que solo tiene el permiso de la auditoría. Sin ese permiso, el link abre **Publicaciones ML** o **Métricas** como siempre.
