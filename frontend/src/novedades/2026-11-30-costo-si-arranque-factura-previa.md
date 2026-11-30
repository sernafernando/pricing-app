# El costo SI arranca desde la factura cuando la lista está vencida

Área: Productos, Costo SI

## Resumen ejecutivo

El costo de arranque del **costo SI** era siempre el costo de lista vigente el primer día. Ahora, si esa lista quedó vieja (la última factura de compra anterior al arranque es de más de 6 meses después), el arranque toma el costo de esa factura. Por ejemplo, la impresora HP 107W arrancaba con una lista de 2023 (USD 334,29) y ahora arranca con su factura de octubre de 2026 (USD 101,38). Como esa marca tiene un bono de sell in desde el arranque, la columna **Costo SI** muestra ese costo ya descontado: unos USD 100,90.

## Cómo se usa

1. En **Productos**, la columna **Costo SI** ya muestra el costo calculado con el nuevo arranque.
2. Las ventas de Mercado Libre de esos productos se recalculan solas con el nuevo costo.

## A tener en cuenta

- Si la lista es reciente (menos de 6 meses antes de la factura), el arranque sigue siendo la lista.
- Si la lista vigente está en 0 o no hay ninguna, el arranque toma la factura anterior.
- Una factura con un precio sospechoso no cuenta y queda registrada para revisarla en Compras.
