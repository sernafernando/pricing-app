# Vinculaciones TN: solapa Pedidos, la sombra de los pedidos de Tienda Nube en GBP

Área: Tienda Nube

## Resumen ejecutivo

En **Vinculaciones TN** hay una solapa nueva, **Pedidos**. Para cada pedido de Tienda Nube, Pricing arma el pedido que mandaría a GBP y lo compara con el que creó el módulo de Tienda Nube de GBP. **No se envía nada** a GBP ni a Tienda Nube: es solo para ver cuánto coincidimos antes de pasar los pedidos a Pricing.

- **Diferencias a la vista:** cliente, vendedor, sucursal, condición de pago, estado, renglones, envío, descuento por medio de pago y total, campo por campo.
- **Pedidos sin pago:** se arman en Área comercial (10); GBP los deja en 5. Esa diferencia figura como esperada.
- **Pedidos a revisar:** si una variante está en duda o sin vincular, o falta el IVA de un ítem, el pedido queda a revisar en vez de adivinar.
- **Cancelados:** la solapa indica qué haría Pricing con el pedido de GBP (cancelarlo o avisar para cancelarlo a mano). No lo hace.
- **Condición de pago:** un resumen muestra qué `st_id` puso GBP según la forma de pago de Tienda Nube.

## Cómo se usa

1. Entrá a **Tienda Nube → Vinculaciones TN** y abrí la solapa **Pedidos**. El número es la cantidad de pedidos con diferencias.
2. Elegí un filtro (**Con diferencias**, **A revisar**, **GBP sin pedido**, **Pendientes**, **Coinciden**) y, si querés, un **Área**.
3. Tocá **Ver** en un pedido para ver la comparación campo por campo.
4. Al final de la solapa está el resumen del `st_id` de GBP por forma de pago.

Se necesita el permiso para ver las vinculaciones de Tienda Nube. Los pedidos se arman y se comparan cada 10 minutos.
