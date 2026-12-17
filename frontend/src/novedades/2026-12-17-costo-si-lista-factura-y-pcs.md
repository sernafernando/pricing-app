# Costo SI: cambios de lista al cargar una factura y PCs sin lista de materiales

Área: Productos

**Resumen ejecutivo:** el **Costo SI** ya no se resetea cuando GBP reescribe el costo de lista en el mismo minuto en que se carga una factura de compra de ese producto. Además, una PC sin lista de materiales (por ejemplo una AIO HP) ahora tiene su propio costo SI, que sale de sus facturas de compra.

## Qué cambia

- **Cambio de lista pegado a una factura.** Antes, si GBP reescribía la lista apenas más de un segundo antes de la carga, el costo SI volvía al costo de lista. Ahora ese cambio cuenta como parte de la factura y el promedio se mantiene. Los cambios manuales, como las modificaciones masivas de lista, siguen reseteando igual que antes.
- **PCs sin lista de materiales.** Reemplaza al costo de lista que mostraban antes: ahora tienen costo SI propio, como cualquier producto. Las PCs con lista de materiales siguen valiendo la suma de sus componentes.
