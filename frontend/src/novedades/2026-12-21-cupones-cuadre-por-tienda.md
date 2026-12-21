# ML Ads: las campañas de cupón cuadran con la tabla por tienda

Área: ML Ads

**Resumen ejecutivo:** en la pestaña **Cupones**, la tabla de arriba agrupada por **Tienda** y **Campañas de cupón** ahora salen de las mismas ventas del mismo rango. Cada tienda termina con una fila **Total** igual a su fila de arriba, y las ventas que no están en ninguna campaña aparecen en filas aparte.

## Qué cambió

1. **Cargo vendedor** de la tabla de arriba es ahora el cargo que ML nos cobra por el cupón (**coupon_fee**), igual que **Presupuesto consumido** en las campañas. Esto reemplaza lo que decía la novedad del 21/12 ("la tabla de cupones de arriba no cambia"): antes sumaba otro dato y daba menos.
2. **Campañas de cupón** cuenta las ventas del rango elegido, no de toda la campaña. Para comparar con la pantalla de ML, elegí un rango que cubra la campaña entera.
3. Debajo de las campañas de cada tienda hay filas para las ventas con cupón que no están en ninguna campaña: **Por elegir**, **Sin asignar**, **Devueltas o canceladas** y **Cupón pagado por ML**. La fila **Total** de la tienda las suma.
4. **Ventas brutas** es el precio por la cantidad de los ítems de cada venta. Antes salía del total de la orden, que en algunas ventas venía vacío.

## Qué no cambia

- Las agrupaciones por Cupón, MLA y Campaña de la tabla de arriba, salvo el **Cargo vendedor**.
- Quien solo ve la tienda TP-Link sigue viendo solo esa tienda.
