# Últimos Cambios

Área: Reportes
Ruta: Reportes → Últimos Cambios
Permiso: Pedile a un administrador acceso a la auditoría de productos (productos.ver_auditoria).

## Para qué sirve

Muestra la auditoría de cambios realizados sobre los productos: quién cambió qué, cuándo, y los valores anteriores y nuevos.

## Cómo se usa

Arriba dice **📋 Últimos Cambios** y hay un selector de cantidad (**Últimos 25/50/100/200**).

La tabla muestra Fecha y Hora, Usuario, Producto, Tipo de Cambio, Valores Anteriores, Valores Nuevos y Comentario. Mientras carga dice **Cargando cambios...**; si no hay cambios dice **No hay cambios registrados**. Los valores ocultan lo mismo que las pantallas de donde vienen: sin el permiso para ver costos (**productos.ver_costos**) no aparecen el costo de lista, el costo en pesos ni el PPP de un producto (el costo SI y el markup sí, como en Productos y Tienda); en un cambio de costo de una venta, el costo, la ganancia y el markup siguen los permisos de la pantalla de esa venta (**Ventas por fuera** o **Tienda Nube**). Si un cambio se queda sin valores, la celda muestra **-**.

Los tipos de cambio incluyen precio clásica, precio web, activar/desactivar rebate, modificar porcentaje de rebate, marcar/desmarcar out of cards, activar/desactivar web transferencia y modificación masiva. También aparece cuando se despublica un producto en Tienda Nube: en la columna Producto figura el producto nuestro vinculado o, si el producto de Tienda Nube no está vinculado a ninguno nuestro, dice **Producto de Tienda Nube N (sin producto vinculado)**.

En el **celular**, corré la tabla de costado para ver las demás columnas: el **Producto** queda siempre a la vista. Tocá una fila para verla completa en una ficha.

## Filtros y columnas

Sin filtros. Columnas: Fecha y Hora, Usuario, Producto, Tipo de Cambio, Valores Anteriores, Valores Nuevos, Comentario.

## Botones y acciones

- Selector de cantidad: elige cuántos cambios mostrar.

## Preguntas frecuentes

**¿Qué significa "modificación masiva"?**
Un cambio aplicado a varios productos a la vez.

**¿Por qué una despublicación de Tienda Nube no muestra código de producto?**
Porque ese producto de Tienda Nube no está vinculado a ningún producto nuestro; se muestra con su número de Tienda Nube.

**¿Se puede ver quién hizo el cambio?**
Sí, la columna Usuario muestra nombre y email.
