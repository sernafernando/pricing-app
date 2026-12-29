# Compras nuevas

Área: Administración
Ruta: Administración → Compras nuevas
Permiso: Usar productos de prueba (ventas_fuera.use_trial_products) y, para cada paso, el mismo permiso que en Compras: ver, gestionar, aprobar o ajustar el tipo de cambio.

## Para qué sirve

Sirve para armar en Pricing el pedido a un proveedor, con sus productos y costos, y seguirlo hasta que se aprueba y se imprime. Va aparte de **Compras**, que sigue igual.

> Está en pruebas: solo acepta **productos y proveedores de prueba**. No mueve plata ni stock.

## Cómo se usa

1. Tocá **Nuevo pedido** y elegí la empresa, el proveedor y la moneda.
2. En **Productos**, buscá por nombre, código o EAN. En cada uno poné el depósito, la cantidad, el costo sin IVA y, si hay, el descuento. El total se calcula solo.
3. El pedido queda en **Borrador**: se puede **Editar**, **Cancelar** o **Enviar a aprobación**.
4. Quien aprueba toca **Aprobar** o **Rechazar**. Un pedido rechazado se puede **Reabrir**.

## El pedido aprobado

Tocá **Ver detalle** para ver los productos, los datos del pago y el historial.

- **Imprimir** abre el pedido para el proveedor.
- **Corregir** cancela el pedido y crea otro con los cambios. Si cambian los productos, las cantidades, los costos o el total, hay que aprobarlo de nuevo.
- **Editar TC** cambia el tipo de cambio de un pedido en dólares y pide el motivo.
- Para **Cancelar** un pedido aprobado hay que decir el motivo.

## Las series, en Depósito

Mientras la carga de series está encendida (ver **Seriar productos**), funciona como en Compras:

- Cada producto muestra cuántas series tiene. **Seriar 6** guarda lo contado y abre la carga de series de ese pedido.
- El pedido queda **Controlado** solo con la última serie. Hasta entonces sigue en *Sin controlar*.
- **Deshacer el control y sacar las series** saca todas juntas, o ninguna si una ya pasó por una venta. Lo puede hacer un administrador, o quien tenga ese permiso.
