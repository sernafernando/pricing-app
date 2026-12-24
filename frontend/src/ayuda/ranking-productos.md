# Ranking productos

Área: Reportes
Ruta: Reportes → Ranking productos
Permiso: Acceso al ranking completo (consultas.ver_ranking) o al ranking propio (consultas.ver_mi_ranking).

## Para qué sirve

Muestra el ranking de productos con stock, días sin venta, capital y valor potencial de venta. Sirve para detectar stock muerto y valorizar el inventario. Tiene dos vistas: **Detalle** y **Resumen**.

## Cómo se usa

Arriba dice **Ranking de Productos** con la cantidad de productos. Hay un selector **Detalle / Resumen**.

En **Detalle**, la tabla muestra Código, Descripción, Marca, Categoría, PM, Días sin venta, Ageing ERP, Última compra, Stock, Valor costo (USD/ARS) y Valor venta. Se puede ordenar por columnas.

En **Resumen**, se agrupa por Marca o PM, mostrando cantidad de productos, stock total, valor costo y valor venta.

La barra de herramientas permite filtrar por marca, categoría, PM (oculto para usuarios acotados), depósitos, sin stock, combos, solo stock muerto y búsqueda por texto. Las tarjetas KPI muestran Capital holdeado, Stock muerto (% del capital), SKUs con stock y Valor potencial venta.

El **Valor costo** y el **Capital holdeado** usan el costo SI (el costo promedio con sell in); un producto sin costo SI usa su costo de lista. Un producto con stock y sin ningún costo dice **Sin costo**: no suma en los totales, y la nota "N productos sin costo" (en las tarjetas de capital y de stock muerto, y en el resumen) cuenta cuántos quedaron afuera de esa suma. Si el producto tiene costo en dólares pero no hay dólar cargado, el valor se ve como "—": el costo existe, solo falta el tipo de cambio.

El botón **Actualizar stock** sincroniza el stock desde el ERP (mientras trabaja dice **Actualizando…**). Debajo se muestra la última fecha de actualización del stock. Además se actualiza solo todas las noches, a las 3.

## En el celular

- La tabla se desliza con la descripción fija, y el **Resumen**, con la marca o el PM. Tocá una fila para verla completa.

## Filtros y columnas

Una marca sin ningún producto en stock no aparece en el filtro de marca, salvo que esté en **Admin → Marcas sin stock**. Si ya la tenías elegida, el filtro sigue funcionando y la marca se ve tildada.

Filtros: marca, categoría, PM, depósitos, sin stock, combos, solo stock muerto, búsqueda.

Columnas Detalle: Código, Descripción, Marca, Categoría, PM, Días sin venta, Ageing ERP, Última compra, Stock, Valor costo, Valor venta.

Columnas Resumen: Marca/PM, PM (si agrupa por marca), # Productos, Stock total, Valor costo, Valor venta.

## Botones y acciones

- **Actualizar stock**: sincroniza stock desde el ERP.
- **Detalle / Resumen**: cambia la vista.
- **Marca / PM**: agrupa el resumen.
- Paginación con primera/anterior/siguiente/última página.

## Preguntas frecuentes

**¿Qué es "stock muerto"?**
Productos sin venta por mucho tiempo; se marca en rojo cuando es >= 30% del capital.

**¿Por qué no veo el filtro de PM?**
Los usuarios con ranking propio (no completo) solo ven sus asignaciones y no tienen filtro de PM.
