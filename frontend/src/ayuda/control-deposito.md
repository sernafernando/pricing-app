# Control Depósito

Área: Soporte
Ruta: Soporte → Control Depósito
Permiso: Pedile a un administrador el permiso para controlar el depósito.

## Para qué sirve

Sirve para controlar la recepción de productos en depósito: escanear series/EAN, ver el estado de cada item (Pendiente, RMA, Depósito, No Baja) y marcar items como "No Baja".

## Cómo se usa

Arriba está el escáner **Escanear serie o EAN...**. Escaneá o escribí y presioná Enter. El primer escaneo pasa el item de Pendiente a RMA. El segundo lo pasa a Depósito y pide el PIN de 4 dígitos del operador; si el PIN está mal, escribilo de nuevo sin volver a escanear.

Si varios items activos comparten el mismo EAN, la pantalla te avisa y hay que escanear la serie.

Debajo hay tarjetas de estado (Pendiente, RMA, Depósito, No Baja) que funcionan como filtro al tocarlas. Los botones de fecha rápida (**Hoy**, **Ayer**, **3 dias**, **7 dias**) y los selectores de fecha acotan el rango. También hay búsqueda por serie, EAN o producto.

La tabla muestra Serie, EAN, Producto, Caso, Estado, fecha de escaneo en RMA y en depósito, y acciones. Si tenés permiso adicional, el botón **No baja** abre una ventana de confirmación donde hay que escribir la palabra indicada y un motivo.

## Filtros y columnas

Filtros por estado y por rango de fechas (rápidos o personalizados). Búsqueda por texto.

Columnas: Serie, EAN, Producto, Caso, Estado, Escaneado RMA, Escaneado Depo, Acciones.

## Botones y acciones

- Escanear serie/EAN.
- Tarjetas de estado: filtrar por estado.
- **No baja**: marca un item como no baja (con motivo, si tenés permiso).
- **Anterior** / **Siguiente**: paginación.

## Preguntas frecuentes

**¿Qué pide PIN?**
El escaneo que pasa un item de RMA a Depósito: se pide el PIN de 4 dígitos del operador.

**¿Qué es "No Baja"?**
Marca el item como no baja, con un motivo obligatorio (mín. 3 caracteres).
