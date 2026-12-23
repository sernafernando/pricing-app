# Auditoría de stock: stock mal contado

Área: Reportes

**Resumen ejecutivo:** el **Valor stock** de la Auditoría sumaba miles de millones de dólares que no existen, y faltaban productos con stock. Las dos cosas están corregidas.

## Qué cambió

- **Stock que GBP no controla.** GBP carga 99.999.999 en algunos productos, por ejemplo **PC ARMADA GAUSS**. No es una cantidad real. Ahora esos productos dicen **Sin dato** en Stock ERP (pasá el mouse para ver el número de GBP) y no suman unidades ni valor en la tabla, los indicadores, las marcas ni el Excel.
- **Productos que no se publican.** Los que están en la lista de **Sin MLA** que no se publican no aparecían, aunque tuvieran stock. Ahora tienen su fila, con la marca **No se publica**, y su stock suma.

El total va a cambiar: baja por lo primero y sube un poco por lo segundo.
