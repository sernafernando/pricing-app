# Ventas por fuera: el envío de Tienda Nube con su costo real o estimado

Área: Ventas por Fuera

**Resumen ejecutivo:** en las ventas por fuera, la línea de envío de Tienda Nube (Envío tienda nube o Gastos de Envío) ahora cuesta lo que cobra el transporte por ese envío: el costo real de la etiqueta Flex o del cargo de EnvioPack, o un estimado por envíos anteriores al mismo destino. Ese costo no lleva el 6,5% del Costo D, porque no es mercadería.

## Cómo se usa

- En **Operaciones por Fuera**, al abrir un comprobante, pasá el mouse sobre el costo de la línea de envío: dice si es **costo real** (etiqueta Flex o cargo EnvioPack) o **costo estimado** (envíos previos al mismo código postal, cordón o localidad).
- Si el comprobante tiene las dos líneas de envío, el costo va en **Envío tienda nube** y la otra queda en 0.
- Un envío del que todavía no se sabe el costo queda **sin costo**: no entra en el Total Gauss ni en el markup, igual que cualquier línea sin costo. No se cuenta como costo 0.
- Cuando aparece el costo real de un envío que estaba estimado, se actualiza al recalcular los costos de envío. Si el tooltip dice que el costo guardado no es el actual, falta ese recálculo.
- Un costo cargado a mano en la línea de envío no se toca.
- Métricas (tablero y sell out) usa el mismo costo, también sin el 6,5%.
