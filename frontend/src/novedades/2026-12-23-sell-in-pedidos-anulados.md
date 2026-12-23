# Sell in: los pedidos cancelados o rechazados ya no llevan sell in

Área: Sell in, Compras

**Resumen ejecutivo:** ya no se puede cargar ni aprobar un sell in sobre un pedido de compra **cancelado** o **rechazado**. Y al cancelar o rechazar un pedido que ya tenía sell in, **ese sell in se anula**.

## Qué cambió

- El buscador de facturas y pedidos no muestra los pedidos cancelados ni rechazados.
- Si una carga incluye uno, no se guarda nada y el mensaje dice **qué pedido es y en qué estado está**. Si son varios, los nombra a todos.
- Al **cancelar o rechazar** un pedido, su sell in se anula en el mismo momento y se recalculan el costo SI y lo que debe el proveedor. La ventana de confirmación muestra antes **qué sell in se anulan y sus montos**.
- Un tactical que cubre varios pedidos pierde solo la línea del pedido que se canceló.
- Lo que ya está **cobrado** no se toca: la ventana lo avisa y queda **a revisar** en el detalle del pedido. Lo mismo pasa con una compra de sell in que también cubre otro pedido vigente.
- Si el pedido se **corrige**, su sell in pasa al pedido nuevo.

## Cómo se usa

1. En **Compras → Pedidos**, cancelar o rechazar el pedido como siempre.
2. Antes de confirmar, leer la lista de sell in que se anulan y los que quedan a revisar.
3. Si un pedido rechazado se reabre, volver a cargar su sell in a mano.
