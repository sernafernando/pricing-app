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

1. Abrir **Reportes → Mercado**. También se llega desde la pestaña **Mercado** de la ficha de un producto (ABM de productos o el panel de Publicaciones ML), con **Ver en Mercado**: la búsqueda viene cargada y se busca al tocar **Buscar**.
2. Escribir palabras del **título** (por ejemplo `hex s`) y, mejor, la **marca** (`Mikrotik`). Sin marca, la búsqueda trae de todo.
3. Si se conoce, poner la **categoría** de MercadoLibre (un código como `MLA430901`).
4. Tocar **Buscar**. Se ven dos tablas:
   - **Por modelo**: la suma de todas las publicaciones de un mismo modelo, con unidades por mes, unidades en la ventana, rango de precios, precio del medio, publicaciones, vendedores y EAN. Primero el modelo que más vende.
   - **Publicaciones**: cada publicación, con su vendedor, unidades, precio, si es de catálogo o Full, modelo y EAN.
5. En **Por modelo**, la columna **Nosotros** dice si ese modelo es un producto nuestro (mismo EAN o mismo modelo que su ficha, nunca por el título): **Lo vendemos** con nuestro código, o **No lo vendemos**. Con acceso a Productos, **Lo vendemos** abre el producto en **Publicaciones ML**, con su ficha y su pestaña **Mercado**.
6. **Solo los que no vendemos** deja en las dos tablas los modelos que no vendemos y sus publicaciones, sin volver a pedir datos: sirve para ver qué vende el mercado que nosotros no. Arriba dice cuántos de los modelos no los vendemos.
7. **Actualizar** vuelve a pedir los datos a Nubimetrics, solo si los que hay tienen más de una hora.

Una búsqueda ya hecha se guarda 3 días: repetirla no gasta consultas.

## Sin datos de mercado

Si aparece **Sin datos de mercado**, debajo dice por qué:

- Nubimetrics está **apagado**, porque lo apagó un administrador o porque se apagó solo.
- Se usó el **cupo** del día o de la hora; la búsqueda sigue funcionando para lo que ya se había buscado.
- Nubimetrics **no respondió** o rechazó la consulta.

## Panel de Nubimetrics (administradores)

Arriba de la búsqueda, quien tiene **Configurar Nubimetrics** ve el panel:

- **Prendido / Apagado** y el botón para cambiarlo, sin deploy.
- **Hoy** y **Esta hora**: pedidos hechos sobre el cupo. De entrada son 100 por día y 15 por hora; se cambian en **Pedidos por día** y **Pedidos por hora** y se guardan con **Guardar**.
- **Límite informado por Nubimetrics**: si Nubimetrics rechazó un pedido diciendo su límite (por ejemplo `60/hour`), queda anotado y el cupo por hora baja solo al 80 % de ese número. Nunca lo sube.
- Los pedidos de los **últimos 7 días**, y cuántos dieron error.

Nubimetrics no publica sus límites ni responde consultas, y puede cortar la cuenta sin aviso. Por eso, si rechaza la clave o limita las consultas, **se apaga solo** y les llega una alerta a los administradores. Queda apagado hasta que un administrador lo vuelva a prender.

> **El Claude del dueño usa la misma cuenta de Nubimetrics.** Lo que se consulte desde ahí no aparece en este panel, pero cuenta para el límite de Nubimetrics. Si se apaga solo sin que el uso de acá sea alto, puede ser por eso.

Cada pedido cuenta: abrir la sesión, la consulta y cada reintento.
