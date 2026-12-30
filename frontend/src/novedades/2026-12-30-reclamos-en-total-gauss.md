# Ventas ML y Métricas: los reclamos ya se restan del Total Gauss

Área: Ventas ML

**Resumen ejecutivo:** una venta entregada que vuelve entera por un reclamo mostraba Total Gauss $0. Ahora muestra lo que nos costó, y esa pérdida también se resta en Métricas ML.

## Qué cambia

- **Devueltas enteras por un reclamo:** el Total Gauss resta los cargos que MercadoLibre no devolvió, nuestra logística si era Flex y el envío de la devolución.
- **Línea nueva en el detalle de la venta:** «Envío de la devolución (ML)», lo que ML factura por traer el producto de vuelta, sin IVA. También aparece en las devoluciones parciales.
- **Métricas ML:** la pérdida baja el Total Gauss el día de la venta y en su producto. No suma unidades, facturado ni operaciones, y no mueve el markup.
- **Ventas que cubrió ML:** si ML le devolvió la plata al comprador con su propio dinero, la venta cuenta como cualquier otra, con su ganancia.

## Para tener en cuenta

- ML factura el envío de la devolución unos días después: el Total Gauss de esa venta puede bajar cuando llega.
- Un producto puede aparecer en Métricas con 0 unidades y Total Gauss negativo: es una devolución.
- Las canceladas que nunca se entregaron siguen en $0, salvo las Flex con el tilde de «Fueron hasta la casa del cliente».
- El costo de un producto que nunca volvió todavía no se resta: falta el dato que lo confirme.
