# Venta por fuera: se puede elegir cualquier cliente y producto

Área: CRM

**Resumen ejecutivo:** los clientes y productos que decían "Falta pasarlo a Odoo" ahora **se pueden elegir**, y la venta se guarda. Al elegirlos quedan anotados para pasar solos a Odoo. Ese pase arranca **apagado**: hasta que se encienda, con ellos se carga la venta pero no se factura. Sigue en pruebas.

## Qué cambió

- Reemplaza el aviso "Falta pasarlo a Odoo", que no dejaba elegirlos.
- Con el pase encendido, el cliente o el producto dice **Pasando a Odoo…** unos segundos y después nada. No hace falta esperar para seguir.
- Si no pudo pasar, dice por qué. La venta se guarda igual.
- Siguen sin poder elegirse los clientes inactivos y los productos con un IVA que todavía no se puede facturar.

## Cómo se usa

1. Entrá a **CRM → Venta por fuera** y tocá **Nueva venta**.
2. Buscá el cliente y los productos, y elegilos.
3. Completá los precios y tocá **Guardar borrador**.
4. Para facturar, el cliente y los productos tienen que estar en Odoo: si falta alguno, la caja **Factura** dice cuál y por qué.
