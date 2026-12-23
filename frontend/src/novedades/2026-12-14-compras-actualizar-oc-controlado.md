# Actualizar OC en pedidos controlados, con permiso propio y sobrantes

Área: Compras

## Resumen ejecutivo

**Actualizar OC** ahora funciona también en pedidos `controlado` o `con_faltantes`, pero solo para quien tiene el permiso nuevo **Actualizar OC controlada** (de entrada lo tiene el rol ADMIN). Sin ese permiso, el botón sigue bloqueado en esos pedidos, como antes. En los demás pedidos funciona igual que siempre.

- Solo se tocan las líneas que cambiaron en GBP. Una línea que no cambió conserva su control tal cual.
- Si en GBP **suben** una cantidad, las unidades de más quedan pendientes y Depósito las recibe por el circuito normal. Un pedido controlado vuelve a recepción. El control ya hecho nunca se baja ni se deshace.
- Si en GBP **bajan** una cantidad por debajo de lo recibido, la línea toma la cantidad nueva y el exceso queda como **sobrante**. Si borran una línea que ya tenía recepción, queda en 0 y todo lo recibido es sobrante. Si borran una línea sin recepción, se quita.
- Los sobrantes se ven en el detalle de la OC y en Depósito. Depósito no puede borrarlos ni modificarlos: solo quien tiene el permiso nuevo puede corregirlos o quitarlos.
- El sync automático de compras aplica la misma regla.

## Cómo se usa

1. Abrí el pedido en **Compras → Pedidos**.
2. Tocá **Actualizar OC**.
3. El aviso muestra qué cambió en cada OC: líneas quitadas, líneas borradas con recepción, cantidades bajadas o subidas, sobrantes marcados y líneas agregadas. Cada cambio queda en el historial del pedido.
4. Para corregir un sobrante, usá **Corregir** o **Quitar** en la columna **Sobrante** del detalle de la OC.
