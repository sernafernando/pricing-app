# Sell in por factura: descuento por ítem o por grupo de ítems

Área: Sell in, Tacticals

## Resumen ejecutivo

Hay facturas que aplican distintos descuentos dentro de la misma factura. Ahora una línea de sell in por **Factura** muestra los ítems de la factura, y a cada ítem o grupo de ítems se le puede poner su propio descuento: un **%**, un monto **por unidad** o, para un grupo, un **monto total**. En una misma factura se pueden mezclar.

## Cómo se usa

- En un tactical de sell in, elegí el alcance **Factura**, agregá la factura con **+ Factura** y poné el monto en **%** o **por unidad**.
- Debajo de la línea aparece **Ítems de la factura**: producto y código, categoría, cantidad, precio unitario, neto facturado (sin IVA), descuento y sell in de cada ítem. Si la operación todavía no tiene factura, muestra los ítems de la orden de compra con lo pedido, para cargar los valores antes.
- El monto de la línea es el **Resto de la factura**: lo toma cada ítem que no tenga otro valor (dice, por ejemplo, «7,00 % (línea)»).
- Tildá ítems y elegí:
  - **Agrupar…**: nombre del grupo y su valor en **por unidad**, **%** o **monto total**. Un monto total se reparte entre los ítems del grupo como hoy: **Partes iguales por modelo**, **Según unidades facturadas** o **Proporcional al costo**.
  - **Poner valor…**: un valor propio del ítem, en **por unidad** o **%** (dice **propio**).
  - **Sin descuento**: el ítem no recibe nada.
  - **Usar el de la línea**: vuelve al valor de la línea.
- Cada grupo es una fila que se pliega y despliega, con su valor editable; sus ítems dicen «8,00 % del grupo» o «parte del grupo».
- Abajo, **Total sell in de la factura (neto sin IVA)** adelanta el total y el % del neto. Es una vista previa: el cálculo final lo hace el sistema al aplicar. Si falta el tipo de cambio de la operación o el neto de un ítem, dice **sin tipo de cambio** o **sin neto** en vez de 0.

## A tener en cuenta

- Con **Partes iguales por modelo** y **Proporcional al costo**, la parte de cada ítem se fija al guardar y no cambia si después cambia el costo del producto. Se vuelve a calcular solo si cambian el total, el criterio o los ítems del grupo.
- Un ítem que aparece en una factura posterior de la misma operación queda **sin descuento** y marcado **Ítem nuevo sin cargar** hasta que alguien le ponga un valor, un grupo, **Usar el de la línea** o **Sin descuento**.
- Un ítem con monto cuyo sell in no puede dar un % para el costo SI (sin costo, o 1000 % o más) conserva su monto pero no baja el costo SI, y se marca **Sin % para costo SI**.
- En la lista de tacticals, la línea de factura dice «N ítems para revisar»; al editar el tactical, arriba de las líneas dice cuántos hay.
- Una línea de factura con **monto total** sigue igual: se reparte sobre toda la factura y no muestra ítems.
- Cambiar cualquier valor vuelve el tactical a **pendiente de aprobación**.
