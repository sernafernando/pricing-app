# Venta por fuera: corregir una venta facturada, o anularla

Área: CRM

**Resumen ejecutivo:** si una factura salió con datos equivocados, ya no hace falta cargar otra venta: después de la **nota de crédito** se corrige la misma y se vuelve a facturar. Si no hay más venta, se puede **anular** con su motivo. Sigue en pruebas.

## Qué cambió

- Después de una nota de crédito, la caja **Factura** pregunta cómo sigue la venta: **Corregir los datos y volver a facturar** o **Anular la venta**.
- Un borrador también se puede anular. Queda el motivo en el historial.
- La caja **Envío**, para cargar el envío desde la misma venta, está lista pero **apagada** hasta que se facturen ventas de verdad.

## Cómo se usa

1. Entrá a **CRM → Venta por fuera** y abrí la venta.
2. En **Factura**, tocá **Nota de crédito** y escribí el motivo.
3. Cuando la nota está **Emitida**, tocá **Corregir los datos y volver a facturar**: la venta vuelve a ser un borrador, con el mismo número.
4. Corregí lo que estaba mal, tocá **Guardar borrador** y después **Facturar (prueba)**.
