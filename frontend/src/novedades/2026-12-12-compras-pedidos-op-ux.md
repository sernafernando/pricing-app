# Compras: Estado de pago, factura y pedidos en OP

Área: Administración → Compras  
Fecha: 2026-12-12

## Resumen

En **Pedidos**, **Estado** refleja el pago (Pagado / Parcial / Cuenta corriente) aunque el pedido ya esté controlado en depósito; **Proceso** sigue mostrando la logística. Hay buscador de **Nº factura** en Pedidos y en **Órdenes de Pago**. Al crear una OP, la columna **Pedidos** muestra los `P-…` de inmediato, con la leyenda **sin imputar** hasta que se paga.

## Cómo se usa

1. En Pedidos, filtrá por **Nº factura…** sin mezclarlo con el número de pedido.
2. Si un pedido está controlado y pagado, mirá **Estado = Pagado** y **Proceso = Controlado**.
3. En Órdenes de Pago, usá el mismo buscador de factura; en Pedidos de la OP, **sin imputar** desaparece al ejecutar el pago.
