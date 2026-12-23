# Costo D: un % con fecha en el panel de admin

Área: Administración

**Resumen ejecutivo:** el Costo D ya no es un 1,065 fijo. Ahora es una constante en **%** con fecha, en **Admin → Constantes Pricing**, igual que Varios y las comisiones. Cada venta usa el % vigente a la fecha de su comprobante.

## Cómo se usa

- Entrá a **Admin → Constantes Pricing**. Arriba ves el **Costo D (%)** vigente y, en el historial, el de cada versión.
- Para cambiarlo, **+ Nueva Versión (Futuro)**: cargá el nuevo **Costo D (%)** y la **Fecha Desde**. La versión que regía ese día termina ese mismo día (ese día ya usa el valor nuevo).
- La fecha puede ser pasada. Si hay versiones después de esa fecha, la versión nueva toma los demás valores de la versión que regía ese día (si no, guarda los del formulario), y la pantalla pregunta si el Costo D nuevo se aplica también a ellas (**Aplicar también a las posteriores**) o solo hasta la próxima versión, y muestra cómo queda cada período.
- Cada venta toma el % vigente a la fecha de su comprobante.
- Métricas, Operaciones por Fuera y la ventana de costo manual muestran el % nuevo al instante. Lo ya guardado para esas fechas se recalcula solo: el costo, la ganancia y el markup de las ventas por fuera de GBP y de Tienda Nube en unos minutos (un costo cargado a mano no se toca), su sell in / sell out y el consumo de los grupos de offsets con un % sobre el costo.
- Hasta que se cargue otro valor sigue en 6,5% (el 1,065 de siempre): nada cambia por ahora.
