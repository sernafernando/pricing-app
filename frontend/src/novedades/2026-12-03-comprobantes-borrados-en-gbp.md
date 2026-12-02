# Ventas por Fuera: los comprobantes borrados en GBP ya no se cuentan

Área: Reportes → Ventas por Fuera (anterior)

## Resumen ejecutivo

Cuando un comprobante se rehacía en GBP (por ejemplo, una factura A que se volvía a hacer como B) y la primera se borraba, nuestra copia seguía contando al lado de la buena: la misma venta aparecía dos veces. Ahora esos comprobantes quedan marcados como **borrados en GBP** y dejan de contar en las métricas, la rentabilidad, la búsqueda de productos y los filtros de Ventas por Fuera (anterior) y de Tienda Nube. No se borra nada: si el comprobante vuelve a aparecer en GBP, vuelve a contar solo.

## Cómo se usa

1. No hay que hacer nada: la marca la pone la sincronización con GBP de los últimos 7, 30 y 90 días.
2. Entrá a **Reportes → Ventas por Fuera (anterior)**: las ventas de un comprobante borrado en GBP ya no aparecen en Operaciones, Rentabilidad ni en los totales.
3. En **Tienda Nube** pasa lo mismo: esas ventas ya no aparecen en las operaciones, los totales, las vistas por marca, categoría y producto, ni en Rentabilidad Tienda Nube.
4. Si un comprobante que esperabas ver no aparece, buscalo en GBP: si ya no está ahí, se borró o se rehízo.

> Solo se marca un día en el que GBP devolvió comprobantes y nunca más del 20 % de los comprobantes de ese día. Si falta más, no se marca nada y queda registrado para revisarlo.
