# Costo D: un % con fecha en el panel de admin

Área: Administración

**Resumen ejecutivo:** el Costo D ya no es un 1,065 fijo. Ahora es una constante en **%** con fecha, en **Admin → Constantes Pricing**, igual que Varios y las comisiones. Cada venta usa el % vigente a la fecha de su comprobante.

## Cómo se usa

- Entrá a **Admin → Constantes Pricing**. Arriba ves el **Costo D (%)** vigente y, en el historial, el de cada versión.
- Para cambiarlo, **+ Nueva Versión (Futuro)**: cargá el nuevo **Costo D (%)** y la **Fecha Desde**. La versión anterior termina ese mismo día (ese día ya usa el valor nuevo). La fecha puede ser pasada.
- Cada venta toma el % vigente a la fecha de su comprobante. Las ventas anteriores a la fecha nueva no cambian.
- Métricas, Operaciones por Fuera y la ventana de costo manual muestran el % nuevo al instante. Lo ya guardado para esas fechas (costo, ganancia y markup de las ventas por fuera de GBP y de Tienda Nube, y su sell in / sell out) se recalcula solo en unos minutos.
- El consumo de los offsets no se recalcula solo: si un offset tiene ventas de esas fechas, pedile a sistemas que lo recalcule.
- Hasta que se cargue otro valor sigue en 6,5% (el 1,065 de siempre): nada cambia por ahora.
