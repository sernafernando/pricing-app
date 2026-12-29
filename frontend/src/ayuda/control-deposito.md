# Control Depósito

Área: Soporte
Ruta: Soporte → Control Depósito
Permiso: Pedile a un administrador el permiso para controlar el depósito.

## Para qué sirve

Sirve para controlar la recepción de productos en depósito: escanear series/EAN, ver el estado de cada item (Pendiente, RMA, Depósito, No Baja) y marcar items como "No Baja".

## Cómo se usa

Arriba está el escáner **Escanear serie o EAN...**. Escaneá o escribí y presioná Enter. El primer escaneo pasa el item de Pendiente a RMA. El segundo lo pasa a Depósito y pide el PIN de 4 dígitos del operador; si el PIN está mal, escribilo de nuevo sin volver a escanear.

Si varios items actuales comparten el mismo EAN, la pantalla muestra la lista con la serie, el caso y el estado de cada uno (Pendiente o En RMA), y tocás el que tenés en la mano. Los viejos aparecen en esa lista solo cuando no queda ninguno actual con ese EAN. La ventana del PIN y el aviso del escaneo dicen de qué serie y caso es.

Debajo hay tarjetas de estado (Pendiente, RMA, Depósito, No Baja) que funcionan como filtro al tocarlas. Los botones de fecha rápida (**Hoy**, **Ayer**, **3 dias**, **7 dias**) y los selectores de fecha acotan el rango. También hay búsqueda por serie, EAN o producto.

La tabla muestra Serie, EAN, Producto, Caso, Estado, fecha de escaneo en RMA y en depósito, y acciones. Si tenés permiso adicional, el botón **No baja** abre una ventana de confirmación donde hay que escribir la palabra indicada y un motivo.

Si la serie se vendió en una **Venta por fuera** pistoleada, al pasar a Depósito el aviso dice si ya **se puede vender de nuevo** o si falta que RMA la marque apta para la venta. Si después RMA corrige esa respuesta y ya no es apta, la unidad deja de poder venderse, salvo que ya esté en otra venta.

## Los viejos

Lo que había quedado pendiente de antes está marcado como **viejo** y no se ve: ni en la tabla ni en los números de las tarjetas. No se borró nada.

- **Ver viejos (N)**, al lado de la búsqueda, los suma a la tabla con la etiqueta **Viejo**. Aparecen todos, sin importar las fechas elegidas; el estado y la búsqueda sí los filtran.
- Un viejo se escanea igual que cualquier otro. Con el primer escaneo, o al marcarlo como **No baja**, deja de ser viejo.
- Si RMA vuelve a enviar un viejo, pasa a ser actual con la fecha de ese día.
- Para cambiarlos a mano, tildá uno o varios pendientes y tocá **Marcar como viejos** o **Sacar de viejos**. El estado no cambia, y queda en el historial del caso quién lo hizo.

## En el celular

- La tabla se desliza de costado y la serie queda fija. Tocá una fila para verla completa, con el botón **No baja** si tenés permiso.
- Las pestañas de estado también se deslizan de costado.

## Filtros y columnas

Filtros por estado y por rango de fechas (rápidos o personalizados), **Ver viejos** y búsqueda por texto.

Columnas: Serie, EAN, Producto, Caso, Estado, Escaneado RMA, Escaneado Depo, Acciones.

## Botones y acciones

- Escanear serie/EAN.
- Tarjetas de estado: filtrar por estado.
- **No baja**: marca un item como no baja (con motivo, si tenés permiso).
- **Marcar como viejos** / **Sacar de viejos**: sobre los pendientes tildados.
- **Anterior** / **Siguiente**: paginación.

## Preguntas frecuentes

**¿Qué pide PIN?**
El escaneo que pasa un item de RMA a Depósito: se pide el PIN de 4 dígitos del operador.

**Escaneé una serie o un EAN que está dos veces, uno viejo y uno actual. ¿Cuál avanza?**
El actual.

**¿Qué es "No Baja"?**
Marca el item como no baja, con un motivo obligatorio (mín. 3 caracteres).
