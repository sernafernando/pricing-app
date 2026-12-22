# Acciones IA

Área: Gestión
Ruta: Gestión → Acciones IA
Permiso: Pedile a un administrador el permiso para que la IA modifique Pricing (mcp.escribir). Por ahora lo tienen solo los administradores.

## Para qué sirve

Muestra todo lo que una IA conectada (ChatGPT, Claude, Cursor o Gemini CLI) cambió en Pricing: quién se lo pidió, desde qué aplicación, qué cambió (antes → después), por qué y cómo salió. Desde acá se puede **deshacer** cualquier cambio de la IA y se enciende o apaga la escritura de la IA para todos.

## Cómo se usa

1. Arriba está **Escritura de la IA**. Con el interruptor en **Apagada**, ninguna IA puede modificar nada (solo consultar). Tocalo para encenderla o apagarla; el cambio vale en el momento.
2. Abajo está la lista de acciones, de la más nueva a la más vieja. Usá los filtros para encontrar una.
3. Para deshacer una acción tocá **Deshacer** en su fila. Para deshacer todo lo que la IA hizo en una misma orden tocá **Deshacer plan**.
4. Escribí el **Motivo** (es obligatorio y queda registrado) y tocá **Preparar**.
5. Revisá el plan: cada fila dice **Lista** (se va a deshacer) o **Bloqueada** con el motivo (no se toca). El plan vence a los 15 minutos.
6. Tocá **Confirmar**. Se muestra el resultado de cada fila y la lista se actualiza: la acción original queda como **Deshecha** y aparece una acción nueva que la deshace.

> Si aparece el aviso **La escritura de la IA está bloqueada desde el servidor. No se puede encender desde acá.** el interruptor no se puede usar: avisale a quien administra el servidor.

## Por aprobar (primera carga de Clásica)

Cuando una IA propone cargar el **primer** precio Clásica de productos que tienen costo pero no tienen Clásica, el plan no se aplica hasta que alguien con el permiso para aprobar (mcp.aprobar_primera_clasica, lo tienen los administradores) lo apruebe acá. Puede aprobarlo quien lo pidió; la IA nunca aprueba.

1. En **Por aprobar** aparece cada plan con quién lo pidió, desde qué aplicación, el motivo y hasta cuándo vale (24 horas).
2. Por producto se ve el **costo**, la **Clásica propuesta**, el **markup** y el **Sugerido que resulta**. Los que dicen **No se carga** quedan afuera con el motivo (por ejemplo, ya tienen Clásica: esta vía nunca la pisa).
3. Tocá **Aprobar**. Aprobar no cambia precios: avisale a quien lo pidió, que lo aplica desde su IA con el mismo plan.

## Filtros y columnas

Filtros:

- **Usuario**: quién le pidió el cambio a la IA.
- **Cliente**: la aplicación de IA (por ejemplo, Claude o ChatGPT).
- **Herramienta**: lo que usó la IA (por ejemplo, **Cambiar precio de lista** o **Aplicar promos que mejoran**).
- **Resultado**: OK, Rechazada, Bloqueada, Ambigua, Error o Denegada.
- **Desde** / **Hasta**: rango de fechas.

Columnas:

- **Fecha**: día y hora (por ejemplo, 19/11 14:05). Pasá el mouse para ver el año.
- **Usuario / cliente**: quién pidió el cambio y, debajo, la aplicación de IA.
- **Acción**: aplicar o quitar promo, pausar, activar, precio de lista, precio en cuotas, markup masivo, precio mayorista o primera Clásica. Si la acción deshace otra, dice **Deshace #** con el número de la original.
- **Objetivo**: el producto o la publicación. Si el nombre es largo se corta; pasá el mouse para verlo entero.
- **Antes → después**: los valores que cambiaron.
- **Motivo**: lo que explicó la IA al hacer el cambio. Se muestran dos líneas; pasá el mouse para leerlo entero.
- **Resultado**: cómo salió. Debajo puede decir **Deshecha**, el detalle de un rechazo o, en un cambio aplicado, la marca **sube más del 10%** con su %, y están los botones **Deshacer** y **Deshacer plan**. Esta columna queda siempre visible a la derecha.

## Botones y acciones

- **Interruptor de escritura**: enciende o apaga la escritura de la IA para todos los usuarios.
- **Deshacer**: aparece solo en las acciones que salieron bien, que se pueden deshacer y que todavía no se deshicieron.
- **Deshacer plan**: deshace todas las acciones de una misma orden de la IA.
- **Preparar**, **Confirmar**, **Cancelar**, **Cerrar**: los pasos de la ventana de deshacer.
- **Anterior** / **Siguiente**: páginas de 50 acciones.

## Mensajes que pueden aparecer

- **El plan venció o ya se usó. Prepará uno nuevo.** Pasaron más de 15 minutos o el plan ya se confirmó. Tocá **Preparar** otra vez.
- **La escritura de la IA está apagada: no se puede deshacer ahora.** Deshacer también es una escritura: encendé la escritura o esperá a que el servidor la libere.
- **No tenés permiso para ver ni deshacer las acciones de la IA (mcp.escribir).** Tu usuario no tiene el permiso.
- Filas **Bloqueadas** al preparar: por ejemplo **el precio cambió desde la acción** (alguien lo cambió después, así que no se pisa), **ML ya no ofrece esa promo** (no se puede volver a aplicar) o **ya deshecha**.

## Preguntas frecuentes

**¿Se puede deshacer todo?**
Casi todo. Una promo que Mercado Libre ya no ofrece no se puede volver a aplicar, y un precio que alguien cambió después de la IA no se pisa: esas filas salen como **Bloqueadas** con el motivo.

**¿Deshacer pasa por los mismos controles que la IA?**
Sí. Deshacer usa el mismo plan con confirmación, los mismos permisos y queda registrado como una acción nueva.

**¿Apagar la escritura corta las conexiones?**
No. La IA sigue pudiendo consultar; solo deja de poder modificar. Para cortar una conexión, ver **Conectar una IA**.
