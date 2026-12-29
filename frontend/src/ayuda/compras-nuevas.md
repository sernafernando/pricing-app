# Compras nuevas

Área: Administración
Ruta: Administración → Compras nuevas
Permiso: Usar productos de prueba (ventas_fuera.use_trial_products) y, para cada paso, el mismo permiso que en Compras: ver, gestionar, aprobar, ejecutar pagos o ajustar el tipo de cambio.

## Para qué sirve

Sirve para armar en Pricing el pedido a un proveedor, con sus productos y costos, y seguirlo hasta que se aprueba y se imprime. Va aparte de **Compras**, que sigue igual.

> Está en pruebas: solo acepta **productos y proveedores de prueba**. La factura y los pagos se cargan en la sucursal de pruebas de Odoo: no mueven plata ni stock de verdad.

## Cómo se usa

1. Tocá **Nuevo pedido** y elegí la empresa, el proveedor y la moneda.
2. En **Productos**, buscá por nombre, código o EAN. En cada uno poné el depósito, la cantidad, el costo sin IVA y, si hay, el descuento. El total se calcula solo.
3. El pedido queda en **Borrador**: se puede **Editar**, **Cancelar** o **Enviar a aprobación**.
4. Quien aprueba toca **Aprobar** o **Rechazar**. Un pedido rechazado se puede **Reabrir**.

## El pedido aprobado

Tocá **Ver detalle** para ver los productos, los archivos, los datos del pago y el historial.

- **Imprimir** abre el pedido para el proveedor.
- **Corregir** cancela el pedido y crea otro con los cambios. Si cambian los productos, las cantidades, los costos o el total, hay que aprobarlo de nuevo.
- **Editar TC** cambia el tipo de cambio de un pedido en dólares y pide el motivo.
- Para **Cancelar** un pedido aprobado hay que decir el motivo.
- Con una factura o un pago cargados no se puede cancelar ni corregir: primero hay que anularlos.

## Factura y pagos

Al aprobarse, el pedido se manda a Odoo. En **Ver detalle**, la sección **Factura y pagos** muestra lo que Odoo tiene.

- **Cargar factura** pide el número y la fecha de la factura A. La carga quien gestiona pedidos.
- **Registrar pago** pide la fuente de fondos, el importe y la fecha. Se puede pagar en partes. Lo registra quien ejecuta pagos.
- **Anular** deshace una factura o un pago, y pide el motivo.

Todo se hace en Odoo a tu nombre, con tu propia clave. Si te avisa que no tenés una clave activa, pedile a sistemas que te la habilite.

Los pedidos en dólares todavía no se mandan a Odoo.

## Si algo falla con Odoo

- **Quedó aprobado, pero hubo un problema con Odoo:** el pedido sigue aprobado. En su detalle está el motivo y el botón **Enviar a Odoo** para probar de nuevo.
- **No llegó la respuesta y no se sabe si quedó hecho:** mirá el detalle antes de repetir. Si el paso no figura, hacelo de nuevo.
- **En Odoo ya está cancelado, pero acá sigue aprobado:** la cancelación quedó por la mitad. Tocá **Cancelar pedido** en el detalle para terminarla.

## Los archivos del pedido

En **Adjuntos**, dentro del detalle, se guardan el presupuesto, la factura o el comprobante, en cualquier estado del pedido. Acepta PDF, imágenes, Word y Excel.

- Quien puede ver el pedido puede verlos y descargarlos. Para subir o eliminar hace falta el permiso de gestionar.
- Al **Corregir** un pedido, el nuevo queda con los mismos archivos.
