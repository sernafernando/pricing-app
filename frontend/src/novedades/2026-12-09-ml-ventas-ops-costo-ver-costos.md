# Ventas ML: el costo de lista solo con el permiso Ver costos

Área: Ventas ML

**Resumen ejecutivo:** en Ventas ML, las ventas costeadas a **costo SI** se siguen viendo completas para todos, vendedores incluidos. En las ventas que tienen algún producto con el costo de lista del ERP, ese costo, el costo de mercadería, el markup y el Total Gauss ahora solo se ven con el permiso **Ver costos**.

## Cómo se usa

- Una venta a costo SI se ve igual que siempre: costo, markup y Total Gauss.
- Sin el permiso **Ver costos**, en una venta con costo de lista (**ERP** o **Histórico** en el detalle del costo) aparecen como «***» el costo de ese producto, el costo de mercadería, el markup y el Total Gauss: en la tabla, en el panel de la venta y en el del pack. El Total Gauss también se oculta porque, junto con el neto, dejaría calcular el costo.
- Si lo filtrado incluye alguna venta con costo de lista, las tarjetas **Total Gauss** y **Markup promedio** muestran «***».
- En **Exportar CSV**, en esas ventas quedan vacías las celdas de costo_unitario del producto con costo de lista y las de costo_total, markup_pct y total_gauss; las columnas siguen en su lugar.
- Sin ese permiso tampoco se pueden ordenar las ventas por Total Gauss (desde la API o una integración): ese orden dejaría estimar el costo de lista.
- Si necesitás ver el costo de lista, pedile a un administrador el permiso **Ver costos**.
