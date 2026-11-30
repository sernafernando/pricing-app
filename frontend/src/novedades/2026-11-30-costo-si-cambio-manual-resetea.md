# Un cambio manual del costo de lista resetea el costo SI, también con sell in

Área: Productos, Costo SI

## Resumen ejecutivo

Cuando alguien cambia a mano el costo de lista de un producto en el ERP, el **costo SI** pasa a ser ese costo desde el momento del cambio, en todos los productos, también los que tienen sell in. Sirve, por ejemplo, para los importados: entra la factura FOB y después se sube el costo a mano por los impuestos. Las facturas que entren después promedian desde ese valor.

## Cómo se usa

1. Cargá el costo nuevo en la lista de costos del ERP, como siempre.
2. En **Productos**, la columna **Costo SI** muestra el nuevo valor en cuanto llega el cambio; con el mouse encima, «desde cuándo rige» muestra el día del cambio.

## A tener en cuenta

- El costo que GBP reescribe solo al cargar una factura de compra no cuenta como cambio manual: esa factura ya está en el promedio.
- Un cambio manual resetea aunque repita el costo anterior.
- El bono de sell in (por ejemplo, el loyalty) no se descuenta del costo cargado a mano; sí de las facturas que entren después.
- Las ventas de Mercado Libre de esos productos se recalculan solas con el nuevo costo.
