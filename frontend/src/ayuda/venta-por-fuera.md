# Venta por fuera

Área: CRM
Ruta: CRM → Venta por fuera
Permiso: Pedile a un administrador permiso para cargar ventas por fuera. Mientras está en pruebas lo tienen solo los administradores.

## Para qué sirve

Sirve para cargar una venta por fuera con su cliente, su vendedor, sus productos y sus precios.

**Está en pruebas:** guarda borradores, no factura ni descuenta stock. Las ventas de verdad se siguen cargando como hasta ahora.

## Cómo se usa

1. En **Cliente**, buscá por nombre, CUIT o DNI, dirección o número de cliente, y elegilo. Si no existe y tenés permiso, tocá **Crear cliente**: se abre la misma ventana que en Clientes y al terminar queda elegido.
2. Elegí el **Vendedor**. Si tu usuario tiene un vendedor propio, ya viene puesto.
3. En **Productos**, buscá por código o descripción y elegí el producto para agregarlo.
4. En cada producto poné la **Cantidad** y el **Precio sin IVA**. Los botones **Gremio** y **Sugerido** ponen el precio que muestra Tienda hoy; también podés escribirlo. Ningún precio viene puesto. El precio lleva hasta dos decimales: si escribís más, se redondea al salir del campo.
5. Revisá el **Neto**, el **IVA** y el **Total**, y tocá **Guardar borrador**.

## Ventas cargadas

Al costado (abajo, en el celular) están las ventas cargadas, de la más nueva a la más vieja, con su número, cliente, total, estado, quién la cargó y cuándo. Tocá un borrador para abrirlo y corregirlo. Si tenés cambios sin guardar, primero te pregunta si querés descartarlos.

Quien tiene un vendedor propio y no puede asignar otros ve solo sus ventas.

## Preguntas frecuentes

**¿Por qué un cliente guardado dice "Está inactivo"?** Porque lo desactivaron después de cargar la venta. Para volver a guardarla hay que elegir otro.

**¿Por qué un cliente dice "Falta pasarlo a Odoo"?** Porque todavía no tiene su ficha propia en Pricing, que es la que se usa para facturar. Se muestra para que sepas que existe, pero no se puede elegir.

**¿Por qué no puedo elegir un producto?** Debajo del nombre está el motivo: falta pasarlo a Odoo o su IVA no se puede facturar.

**¿Por qué el botón Gremio o Sugerido está apagado?** Porque ese producto no tiene ese precio en Tienda. Escribí el precio a mano.

**Dice que alguien cambió la venta.** Otra persona la guardó mientras la tenías abierta y tus cambios no se guardaron. Volvé a abrirla desde **Ventas cargadas** para ver cómo quedó.
