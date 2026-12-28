# Venta por fuera: las facturadas aparecen en Operaciones por Fuera

Área: Reportes

**Resumen ejecutivo:** las ventas cargadas en **Venta por fuera** aparecen solas en **Operaciones por Fuera** y en **Métricas** cuando se emite su factura, **una sola vez** y con el costo de su envío. Las facturas de prueba no aparecen.

## Qué cambió

- Cada factura y cada nota de crédito emitida es un comprobante más de la lista, con su costo, Total Gauss y markup.
- Desde el comprobante se abre la venta con **Ver el pedido N°**, si tu usuario puede verla.
- El costo real del envío cuenta una sola vez. Si la venta se anula con una nota de crédito y se factura de nuevo, pasa a la factura nueva.
- Si parece que la misma venta también se cargó a mano en GBP, los dos comprobantes llevan la marca **Posible doble**. Ninguno se quita solo.

## Cómo se usa

1. Facturar la venta en **Venta por fuera**.
2. Abrir **Reportes → Operaciones por Fuera**: el comprobante ya está en la lista.
3. Si tiene la marca **Posible doble**, abrirlo para ver cuál es el otro. Si es la misma venta, hacer la nota de crédito de uno.
