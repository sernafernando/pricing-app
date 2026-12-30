# Mercado

Área: Reportes
Ruta: Reportes → Mercado
Permiso: Ver datos de mercado (nubimetrics.ver). El panel de Nubimetrics (prender, apagar, cupos y uso) pide además Configurar Nubimetrics (nubimetrics.config). De entrada los dos los tienen solo los administradores.

## Para qué sirve

Muestra cuánto vende **todo MercadoLibre** de un producto, aunque nosotros no lo vendamos. Los datos vienen de Nubimetrics:

- unidades vendidas por mes;
- rango de precios;
- cuántos vendedores lo publican;
- si son publicaciones de catálogo o Full;
- el modelo y el EAN de cada una.

Las cifras de la competencia son **estimaciones de Nubimetrics**: por eso todo dice **Aprox.** y muestra la ventana de días que mide (por ejemplo, del 1/11 al 8/12, 38 días).

## Cómo se usa

1. Abrir **Reportes → Mercado**, pestaña **Por producto**. También se llega desde la pestaña **Mercado** de la ficha de un producto (ABM de productos o el panel de Publicaciones ML), con **Ver en Mercado**: la búsqueda viene cargada y se busca al tocar **Buscar**.
2. Escribir palabras del **título** (por ejemplo `hex s`) y, mejor, la **marca** (`Mikrotik`). Sin marca, la búsqueda trae de todo.
3. Si se conoce, poner la **categoría** de MercadoLibre (un código como `MLA430901`).
4. Tocar **Buscar**. Se ven dos tablas:
   - **Por modelo**: la suma de todas las publicaciones de un mismo modelo, con unidades por mes, unidades en la ventana, rango de precios, precio del medio, publicaciones, vendedores y EAN. Primero el modelo que más vende.
   - **Publicaciones**: cada publicación, con su vendedor, unidades, precio, si es de catálogo o Full, modelo y EAN.
5. En **Por modelo**, la columna **Nosotros** dice si ese modelo es un producto nuestro (mismo EAN o mismo modelo que su ficha, nunca por el título): **Lo vendemos** con nuestro código, o **No lo vendemos**. Con acceso a Productos, **Lo vendemos** abre el producto en **Publicaciones ML**, con su ficha y su pestaña **Mercado**. Si ningún modelo coincide con uno nuestro, la columna dice **No pudimos saber cuáles vendemos**: así se ve también cuando no se pudieron leer nuestros productos, y en ese caso no aparece el filtro.
6. **Solo los que no vendemos** deja en las dos tablas los modelos que no vendemos y sus publicaciones, sin volver a pedir datos: sirve para ver qué vende el mercado que nosotros no. Arriba dice cuántos de los modelos no los vendemos. Si los vendemos todos, dice **Vendemos todos los modelos de esta búsqueda.**
7. **Actualizar** vuelve a pedir los datos a Nubimetrics, solo si los que hay tienen más de una hora.

Una búsqueda ya hecha se guarda 3 días: repetirla no gasta consultas.

## En el celular

- Las tablas se deslizan con el modelo, la publicación o la categoría fijos. Tocá una fila para verla completa.
- El panel de Nubimetrics muestra los siete días juntos.

## Por categoría

La pestaña **Por categoría** muestra qué es lo que más vende dentro de una categoría de MercadoLibre.

1. Escribir parte del nombre de la categoría (por ejemplo `router`) y tocar **Buscar**. Aparecen las categorías que coinciden, con su ruta (por ejemplo **Computación > Conectividad y Redes > Routers**). Para cada una se ven las unidades por mes y el ticket promedio (promedio de los últimos 12 meses cerrados), los vendedores y el crecimiento interanual y en el año.
2. Tocar **Ver** en una categoría. Se ve su **ranking**: los 100 que más venden en el último mes cerrado, con unidades por mes, facturación, crecimiento contra el mes anterior, vendedores, publicaciones y participación. La columna **Puesto** muestra si subió, bajó o se mantuvo en el ranking: es el puesto, no el crecimiento de las ventas.
3. Arriba del ranking se elige:
   - **Ranking de**: **Catálogo** (productos de catálogo), **Publicaciones**, **Marcas**, **Vendedores** o **Tiendas oficiales**.
   - **Ordenado por**: **Unidades** o **Facturación**.
   - **Mes**: el último mes cerrado o uno de los 11 anteriores. Si Nubimetrics no tiene ese mes, muestra el anterior y lo aclara.
4. **Otra categoría** vuelve a la lista. **Actualizar** pide el ranking de nuevo a Nubimetrics aunque ya esté guardado; gasta consultas del cupo.

El ranking solo trae el nombre de cada producto, así que no marca cuáles vendemos. Para eso está la pestaña **Por producto**. Nubimetrics no da el pronóstico ni el tamaño de la categoría para nuestra cuenta, por eso no aparecen.

Cada consulta nueva a Nubimetrics gasta un pedido del cupo del día y una de tus búsquedas nuevas por hora. Una categoría o un ranking ya consultados se guardan (la lista de categorías 7 días; el ranking hasta el 3 del mes siguiente, como mucho 7 días) y repetirlos no gasta nada.

## Sin datos de mercado

Si aparece **Sin datos de mercado**, debajo dice por qué:

- Nubimetrics está **apagado**, porque lo apagó un administrador o porque se apagó solo.
- Se usó el **cupo** del día o de la hora, o llegaste a tus **búsquedas nuevas por hora** (10 de entrada); la búsqueda sigue funcionando para lo que ya se había buscado. Repetir una búsqueda ya hecha no gasta nada.
- Nubimetrics **no respondió** o rechazó la consulta.

## Panel de Nubimetrics (administradores)

Arriba de la búsqueda, quien tiene **Configurar Nubimetrics** ve el panel:

- **Prendido / Apagado** y el botón para cambiarlo, sin deploy.
- **Hoy** y **Esta hora**: pedidos hechos sobre el cupo. De entrada son 100 por día y 15 por hora; se cambian en **Pedidos por día** y **Pedidos por hora** y se guardan con **Guardar**.
- **Búsquedas nuevas por usuario por hora**: cuántas búsquedas que no estaban guardadas puede hacer cada usuario en una hora (10 de entrada). Cuenta igual desde esta pantalla que desde el MCP de Pricing, así un Claude que repite búsquedas no gasta el cupo de todos.
- **Límite informado por Nubimetrics**: si Nubimetrics rechazó un pedido diciendo su límite (por ejemplo `60/hour`), queda anotado y el cupo por hora baja solo al 80 % de ese número. Nunca lo sube.
- Los pedidos de los **últimos 7 días**, y cuántos dieron error.

Nubimetrics no publica sus límites ni responde consultas, y puede cortar la cuenta sin aviso. Por eso, si rechaza la clave o limita las consultas, **se apaga solo** y les llega una alerta a los administradores. Queda apagado hasta que un administrador lo vuelva a prender.

> **El Claude del dueño usa la misma cuenta de Nubimetrics.** Lo que se consulte desde ahí no aparece en este panel, pero cuenta para el límite de Nubimetrics. Si se apaga solo sin que el uso de acá sea alto, puede ser por eso.

Cada pedido cuenta: la consulta y cada reintento. Si Nubimetrics llegara a pedir que se abra una sesión, eso suma tres pedidos más.

## Desde el MCP de Pricing

Con el permiso **Ver datos de mercado**, el Claude conectado al MCP de Pricing puede usar dos herramientas de solo lectura:

- **mercado_buscar**: lo mismo que esta pantalla (título, marca y categoría): los modelos que más venden y sus publicaciones. Así Claude puede contestar qué vende el mercado que nosotros no.
- **mercado_producto**: busca y se queda con los modelos que coinciden con el EAN o el modelo de un producto nuestro. Para nuestro stock, ventas y precio usa las herramientas de productos con el mismo EAN.

En las dos herramientas, cada modelo dice si lo vendemos y cuál es el producto nuestro. Se compara por EAN (8 a 14 dígitos) o por modelo (al menos 4 letras o números), nunca por el título. Si no se puede leer cuáles son nuestros, la respuesta llega igual y todos los modelos dicen que no los vendemos.

Usan las búsquedas guardadas primero y nunca piden actualizar. Respetan el mismo cupo, el mismo interruptor y las búsquedas nuevas por usuario por hora. Si no hay datos (apagado, sin cupo, Nubimetrics no responde), contestan **Sin datos de mercado** con el motivo y Claude sigue sin esos datos.
