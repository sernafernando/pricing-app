# Sell in: los pedidos cancelados o rechazados ya no se pueden elegir

Área: Sell in

**Resumen ejecutivo:** ya no se puede cargar ni aprobar un sell in sobre un pedido de compra **cancelado** o **rechazado**. Antes el sistema lo permitía.

## Qué cambió

- El buscador de facturas y pedidos no muestra los pedidos cancelados ni rechazados.
- Si una carga incluye uno, no se guarda nada y el mensaje dice **qué pedido es y en qué estado está**. Si son varios, los nombra a todos.
- Si el pedido se corrigió, el mensaje dice **cuál lo reemplaza**: el sell in va en ese.
- Un sell in pendiente no se puede aprobar si su pedido se canceló o se rechazó mientras tanto.

Los sell in que ya estaban cargados no cambian.

## Cómo se usa

1. Al cargar un sell in por factura, buscar el pedido como siempre, por número, proveedor o factura.
2. Si no aparece, revisar en **Compras** si está cancelado o rechazado, o si se corrigió y hay un pedido nuevo.
3. Si al aprobar aparece el aviso, editar el tactical para sacar esa línea o ponerla en el pedido que lo reemplaza.
