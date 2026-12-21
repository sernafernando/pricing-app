# Ventas ML: las ventas con devolución ya tienen Total Gauss

Área: Ventas ML

**Resumen ejecutivo:** las ventas con una devolución parcial (por ejemplo, 1 de 3 unidades) ya no quedan **sin resolver** con "IVA no concilia": la devolución se descuenta con el IVA del producto devuelto y la venta tiene Total Gauss. Las ventas **canceladas y devueltas enteras** muestran Total Gauss **0** y no cuentan en los totales ni en el markup promedio.

## Cómo se usa

1. En **Ventas ML**, abrí una venta con devolución: en el desglose de IVA aparece la línea **Devolución** en negativo (y **Devolución de envío** si ML también devolvió el envío).
2. La tarjeta de ventas **sin resolver** baja: estas ventas dejan de contarse ahí.
3. En una devolución parcial, el **costo de mercadería** y el **% de varios** cuentan solo las unidades que se quedó el cliente (por ejemplo, 3 vendidas y 1 devuelta: el costo de 2). En el detalle del costo del producto se ve como **(x2 de 3 · devolvió 1)**. Si ML devolvió plata sin que volviera ninguna unidad (un descuento después de la venta), cuentan todas.
4. Si una venta tiene varios productos con IVA distinto y no se puede saber cuál volvió, el panel lo dice: **"no se pudo identificar el producto devuelto"**. Esa venta sigue sin Total Gauss.

## Qué no cambia

- Las ventas sin devolución se calculan igual que antes.
