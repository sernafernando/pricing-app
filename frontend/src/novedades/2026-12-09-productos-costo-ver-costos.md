# Productos: el costo de lista solo con el permiso Ver costos

Área: Productos

## Resumen ejecutivo

En **Productos**, el costo de lista del ERP y el PPP se ven solo con el permiso **Ver costos**, igual que en **Tienda**. El **Costo SI** y los markups los siguen viendo todos.

- Sin el permiso, la columna **Costo** muestra `***` y no se puede ordenar por ella.
- La información detallada del producto muestra `***` en **Costo** y **Costo ARS**.
- La exportación de la vista actual deja vacía la columna **Costo**.
- RMA sigue viendo el costo: al cargar un artículo en un caso, el precio se completa con el precio de lista de ML o, si no tiene, con el costo del ERP, como siempre.

## Cómo se usa

- Para ver el costo de lista, un administrador asigna el permiso **Ver costos** (`productos.ver_costos`) al rol o al usuario en **Permisos**.
- En un caso nuevo de RMA, la búsqueda **Buscar producto por EAN / código / descripción** funciona igual que antes para quien ve RMA.
