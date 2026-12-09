# El descuento de Tienda Nube ya no tiene costo

Área: Reportes → Operaciones por Fuera, Métricas (Canal: Por fuera)

## Resumen ejecutivo

La línea **Descuento pago tienda nube** de una factura no es un producto: no tiene costo, lo que hace es bajar el valor de la factura. Antes algunas de esas líneas mostraban un costo negativo (el costo de lista de GBP por la cantidad −1). Desde ahora se ven **sin costo**, su precio resta en la venta y en el Total Gauss del comprobante, y no restan unidades. El costo, el markup y las unidades de los productos reales no cambian.

## Cómo se usa

1. En **Operaciones por Fuera**, abrí un comprobante con descuento de Tienda Nube: la línea del descuento muestra Costo y Precio Costo vacíos y su Total Gauss es el precio del descuento.
2. En **Métricas**, con **Canal: Por fuera**, el descuento baja la venta y el Total Gauss, y no cuenta como unidad vendida.
3. El envío de Tienda Nube y el descuento por cupón siguen como antes hasta que se defina su regla.
