# Sell in: qué pasa cuando un pedido se cancela, se rechaza o se corrige

Área: Sell in, Compras

**Resumen ejecutivo:** ya no se puede cargar ni aprobar un sell in sobre un pedido de compra **cancelado** o **rechazado**. Al **cancelar** un pedido, su sell in **se anula**. Al **devolverlo a borrador** para corregirlo, **no se pierde**: queda en pausa y, cuando el pedido se aprueba de nuevo, se actualiza y se revisa si aplica.

## Qué cambió

- El buscador de facturas y pedidos no muestra los pedidos cancelados ni rechazados. Si una carga incluye uno, no se guarda nada y el mensaje dice **qué pedido es y en qué estado está**.
- Al **cancelar** un pedido, su sell in se anula en el mismo momento y se recalculan el costo SI y lo que debe el proveedor. Un tactical que cubre varios pedidos pierde solo la línea de ese pedido.
- Al **devolver a borrador**, el sell in se conserva pero no cuenta hasta que el pedido se apruebe otra vez.
- Al **aprobar** un pedido corregido, cada sell in se recalcula con los productos, unidades y precios que tiene ahora. La ventana muestra antes cuáles aplican, cuáles aplican en parte y cuáles se anulan, **con el motivo**.
- Con **Corregir**, el sell in pasa al pedido nuevo con la misma revisión.
- Lo que ya está **cobrado** no se toca y queda **a revisar** en el detalle del pedido. Lo mismo pasa, al cancelar, con una compra de sell in que también cubre otro pedido vigente. Esos pedidos **no se pueden eliminar definitivamente**; en los demás, eliminar el pedido anula su sell in.

## Cómo se usa

1. En **Compras → Pedidos**, cancelar o rechazar el pedido como siempre y leer en la ventana qué pasa con su sell in.
2. Para modificarlo sin perder el sell in, elegir **Rechazar → Devolver a borrador**, corregirlo y enviarlo de nuevo a aprobación.
3. Al aprobarlo, leer la lista y confirmar con **Aprobar pedido**.
