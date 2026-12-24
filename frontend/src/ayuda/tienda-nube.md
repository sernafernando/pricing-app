# Tienda Nube

Área: Reportes
Ruta: Reportes → Tienda Nube
Permiso: Pedile a un administrador acceso al tablero de Tienda Nube (ventas_tn.ver_dashboard). Cargar o cambiar a mano el costo de una operación pide además ventas.editar_costo (de entrada lo tienen los administradores y quienes ya cargaban costos a mano); sin ese permiso el costo se ve pero no se puede editar. Cada cambio de costo manual queda en la auditoría: quién, cuándo, la operación, el costo anterior y el nuevo.

## Para qué sirve

Muestra las métricas de ventas de Tienda Nube: resumen con KPIs, detalle de operaciones y rentabilidad.

## Cómo se usa

Arriba dice **Tienda Nube** con tres pestañas: **Resumen**, **Detalle de Operaciones** y **Rentabilidad**.

La barra de filtros permite elegir rango de fechas, filtrar por vendedores y recargar. En **Resumen** se ven KPIs y gráficos. En **Detalle de Operaciones** se listan las operaciones con búsqueda. En **Rentabilidad** se muestra la rentabilidad. Las ventas de productos sin costo conocido suman al monto, la comisión y el monto limpio, pero no al costo, la ganancia ni el markup; la tarjeta (y el total) avisa cuántas son con «N ventas sin costo». Si ninguna venta de la tarjeta tiene costo, Costo, Ganancia y Markup dicen «Sin costo» en lugar de $0.

Arriba de todo, siempre a la vista, está la barra del rango de fechas y, en **Detalle de Operaciones**, la búsqueda, resaltada en azul. Lo demás va en **paneles** (**Filtros**, **Resumen**, **Métricas**, **Gráficos**, **Marcas**, los tops de productos, y los de las otras pestañas): cada uno tiene **↑** y **↓** para subirlo o bajarlo, **Ocultar** para plegarlo y **✕ Quitar** para sacarlo. El botón **Paneles**, junto al título, los lista: el tilde muestra o quita cada uno, arrastrándolos se ordenan y **Restablecer** vuelve a como venían. Cómo los dejás queda guardado para tu usuario, también en otra computadora. Ocultar o quitar un panel no cambia ningún número.

En las tres pestañas, el costo, la ganancia y el markup se ven solo con el permiso de ver la ganancia de Tienda Nube; sin ese permiso se ven como **\*\*\*** (las ventas, la comisión y el monto limpio se ven igual).

En **Detalle de Operaciones**, corregir los datos de una venta (cliente, código, descripción, marca, categoría, subcategoría, cantidad, precio) o su método de pago requiere el permiso de editar las ventas de Tienda Nube; sin ese permiso las celdas se ven pero no se pueden editar. El costo manual sigue pidiendo su propio permiso.

Si hay productos sin costo, se muestra un aviso en la pestaña Resumen.

## En el celular

- En **Operaciones**, la tabla se desliza de costado con el producto fijo. Si podés editar las ventas, tocar uno de los datos que se corrigen (cliente, producto, costo…) lo edita ahí mismo; tocá otro dato de la fila, como la fecha, para verla completa.
- En **Rentabilidad**, **Gestionar Offsets** muestra un campo debajo del otro y la tabla de offsets se desliza dentro de la ventana.

## Filtros y columnas

Una marca sin ningún producto en stock no aparece en el filtro de marca, salvo que esté en **Admin → Marcas sin stock**. Si ya la tenías elegida, el filtro sigue funcionando y la marca se ve tildada.

Filtros: fecha, vendedores y, en Detalle de Operaciones, solo sin costo.

Columnas de operaciones: fecha y comprobante, sucursal y vendedor, cliente, código, producto, marca, categoría y subcategoría, cantidad, precio unitario, IVA, total sin IVA, método de pago, comisión de Tienda Nube (con su % debajo), costo, ganancia y markup. Los montos se ven en pesos con separador de miles.

El costo sale del costo SI del producto en el día de la venta (si no tiene, del costo de lista), pasado a pesos con el dólar de ese día, × (1 + Costo D %): el % vigente ese día, que se carga con fecha en **Admin → Constantes Pricing** (6,5% si no hay otro cargado). Si no hay costo (por ejemplo, falta el dólar del día), la columna Costo dice **Sin costo** y la ganancia y el markup se ven como **—**: no se pueden calcular. Si después cambia el costo SI de un producto (por ejemplo, se corrige un sell in o una factura de compra), las operaciones de ese producto desde esa fecha se recalculan solas (los demás productos de la misma venta no se tocan, salvo una línea sin precio fuera de un combo, que cuesta la suma de la venta; un costo cargado a mano en las líneas de ese producto se reemplaza por el recalculado).

## Botones y acciones

- **Recargar**: actualiza datos.

## Preguntas frecuentes

**Un comprobante que se borró o se rehizo en GBP, ¿sigue contando?**
No. Cuando en GBP se borra un comprobante (por ejemplo, una factura que se rehizo), nuestra copia queda guardada pero marcada como **borrada en GBP**: deja de aparecer en las operaciones, los totales, las vistas por marca, categoría, subcategoría y productos, y en Rentabilidad Tienda Nube (tarjetas, filtros y búsqueda de productos). Nunca se borra nada: si el comprobante vuelve a aparecer en GBP, se desmarca solo y vuelve a contar.

**¿Por qué veo un aviso de productos sin costo?**
Hay productos vendidos en Tienda Nube que no tienen costo cargado; conviene revisarlos.

**¿Cómo se muestra un combo?**
Como una sola fila, con el producto combo, la cantidad de combos y el precio del combo. Su costo es la suma del costo SI de sus componentes. Antes, algunos comprobantes con líneas en $0 mostraban el total del comprobante repetido en cada una de esas líneas. Ahora cada línea muestra solo su propio importe.
