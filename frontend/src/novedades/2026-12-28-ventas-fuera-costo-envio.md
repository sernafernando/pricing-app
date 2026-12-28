# Ventas por fuera: el costo del envío que no se cobró

Área: Reportes

**Resumen ejecutivo:** las ventas por fuera que mandamos **sin cobrar el envío** ahora descuentan **lo que ese envío costó de verdad**. Antes ese gasto no se veía y el markup salía más alto de lo real.

## Qué cambió

- En **Operaciones por Fuera**, esas ventas tienen una fila propia, **Gastos de envío**, con el número de envío, su fecha y su costo real.
- El costo baja el Total Gauss y el markup del comprobante, de los totales y de **Métricas**. El markup de cada producto no cambia.
- Cuenta desde el **1 de octubre de 2026** y solo con costos reales. No se estima nada.
- Los comprobantes que ya cobraban el envío y las ventas de Mercado Libre siguen igual.

## Cómo se usa

1. Abrir **Reportes → Operaciones por Fuera** y tocar un comprobante con la marca **Envío real**: la fila **Gastos de envío** está al final de sus líneas.
2. Para que un envío se ate solo a su venta, cargarlo en Envíos Flex con el **número de pedido**.
3. Si un envío del mismo cliente no tiene número de pedido, el comprobante dice **Envío por confirmar**. Con el filtro del mismo nombre se ven todos: abrir cada uno y tocar **Sí, es de esta venta** o **No es de esta venta**.
