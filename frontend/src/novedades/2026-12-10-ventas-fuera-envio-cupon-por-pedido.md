# Ventas por fuera: cada pedido de Tienda Nube dice de dónde sale el costo del envío y cuánto descontó el cupón

Área: Ventas por Fuera

**Resumen ejecutivo:** en **Operaciones por Fuera**, cada pedido de Tienda Nube muestra en la lista una marca con el costo de su envío (real, estimado o desconocido) y otra con el cupón de descuento. Al pasar el mouse por encima se ve el detalle.

## Cómo se usa

- **Envío real**: el costo es el que cobró el transporte (etiqueta Flex o cargo EnvioPack).
- **Envío estimado**: todavía no hay cargo, y el costo se calcula con envíos anteriores al mismo código postal, cordón o localidad. El tooltip dice cuál de los tres.
- **Envío sin costo**: todavía no se sabe cuánto cobra el transporte. La línea no entra en el Total Gauss.
- **Envío a recalcular**: el costo guardado ya no es el actual; se actualiza al recalcular los costos de envío.
- **Envío manual**: alguien cargó el costo a mano en una línea de envío, y ese es el costo de todo el envío.
- **Cupón**: lo que descontó el cupón de Tienda Nube. Ya está restado de la venta y no tiene costo. En el detalle del comprobante, el tooltip de la línea del cupón dice lo mismo.
