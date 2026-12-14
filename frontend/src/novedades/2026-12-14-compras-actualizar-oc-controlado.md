# Actualizar OC también en pedidos controlados

Área: Compras

## Resumen ejecutivo

**Actualizar OC** vuelve a funcionar en cualquier estado del pedido, también `controlado` o `con_faltantes`. Trae la OC de GBP sin cambiar el estado del pedido ni el control de Depósito. Las líneas que borraron en GBP y nunca entraron se quitan, así que dejan de figurar como pendientes. Si una línea borrada ya tenía ingresos, queda con lo recibido y sin pendiente. Una cantidad que bajaron en GBP nunca queda por debajo de lo recibido. Las líneas nuevas se agregan.

## Cómo se usa

1. Abrí el pedido en **Compras → Pedidos**.
2. Tocá **Actualizar OC**.
3. El aviso muestra qué cambió en cada OC: líneas quitadas, ajustadas a lo recibido, cantidades bajadas y líneas agregadas. Cada cambio queda en el historial del pedido.
