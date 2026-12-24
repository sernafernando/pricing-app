# Vinculaciones TN

Área: Productos
Ruta: Productos → Vinculaciones TN (`/tienda-nube/vinculaciones`)
Permiso: Pedile a un administrador acceso a las vinculaciones de Tienda Nube (tn.vinculaciones.ver). Corregir vínculos y releer GBP pide además tn.vinculaciones.corregir; el piloto y **Empujar ahora** piden el permiso de publicación en Tienda Nube (admin.gestionar_tn_publicacion).

## Para qué sirve

Muestra qué ítem corresponde a cada variante de Tienda Nube y lo compara con el vínculo que tiene GBP, con el EAN y con nuestro vínculo por SKU. Cada fila es una variante: producto y variante de Tienda Nube, SKU, si está publicada, el precio y la promo de Tienda Nube, el ítem elegido (con su origen: **GBP**, **SKU**, **EAN** o **Manual**), el ítem de GBP, el de nuestro SKU y los candidatos por EAN. Pricing lee los vínculos de GBP cada hora; GBP no se modifica desde acá: Pricing guarda sus propios vínculos.

## Cómo se usa

Arriba se ve cuándo se leyó GBP por última vez y cuántas variantes hay en el piloto. **Releer GBP** (con permiso para corregir) vuelve a leer GBP en el momento y muestra cuántas variantes quedaron en cada solapa. Una corrección hecha a mano nunca se pisa al releer.

Hay cinco solapas, cada una con su cantidad. Las cuatro de vínculos tienen el buscador (producto, SKU, código del ítem o id de variante), la paginación y, en cada fila, **Historial**: los cambios de esa variante con quién los hizo y el motivo.

Toda corrección pide un **Motivo** (salvo **Confirmar GBP**, donde es opcional) y queda auditada. Al vincular o cambiar el ítem, los valores de hoy de Tienda Nube quedan como punto de partida: no se envía nada en ese momento. Lo que tiene Tienda Nube sigue siendo lo que vale; después solo se envía lo que cambia de nuestro lado.

### Dudas

Variantes donde el vínculo de GBP no cierra con el EAN o el SKU, o es ambiguo; la columna **Estado** dice por qué (por ejemplo «El EAN coincide con más de un ítem»). Con permiso para corregir:

- **Confirmar GBP**: deja el ítem de GBP y la variante pasa a **Vinculados OK**.
- **Cambiar a…**: elegís otro ítem entre los sugeridos por EAN y SKU o buscándolo por código o descripción.
- **No vincular**: la variante queda sin ítem y Pricing no le envía nada.

Si GBP vincula otro ítem que el que corregiste a mano, la fila vuelve a Dudas con el aviso «Corregí también el vínculo en GBP: mientras el módulo de Tienda Nube de GBP esté prendido, sigue usando el suyo.». Mientras ese módulo siga prendido, hay que corregir el vínculo también en GBP.

### Fallan en GBP

Variantes que GBP tiene vinculadas pero con precio, promo y stock en 0: GBP no les actualiza nada. Son el piloto. Además de los datos de siempre se ven **Piloto** (sí o no), **Últimos de GBP** y **Ver en Tienda Nube**, que lee en el momento el precio, la promo y el stock de Tienda Nube (si Tienda Nube no responde, lo dice ahí mismo).

Con el permiso de publicación en Tienda Nube:

- **Incluir en piloto** / **Sacar del piloto**, por fila o tildando varias filas (hasta 200) y usando los botones de arriba. Al incluir, los valores de hoy de Tienda Nube quedan como punto de partida. Si alguna variante no se pudo cambiar, aparece la lista con el motivo de cada una.
- **Empujar ahora** (solo en variantes del piloto): envía en el momento nuestro precio y stock a Tienda Nube, después de confirmarlo con un motivo. Si el envío a Tienda Nube está apagado, dice «El envío a Tienda Nube está apagado.» y no se envía nada.
- **Empujar varias a la vez**: tildá las filas y tocá **Empujar ahora (N)**, o usá **Empujar todos los del piloto** (hasta 200 por vez). Se pide un solo motivo y una sola confirmación para todo el lote. Al terminar aparece un resumen, por ejemplo «3 enviadas, 1 falló», con el motivo de cada una que falló. Las tildadas que no están en el piloto se saltean y se listan. Si en ese momento está corriendo el envío automático, dice «Hay un envío automático en curso, probá en un minuto.» y no manda nada.
- Si el envío automático de un producto falla 10 veces seguidas, deja de reintentarse y la columna **Piloto** muestra «Envío con error tras 10 intentos». Al pasar el mouse por encima se ve el último error. Ni los cambios de precio o stock ni la revisión de las 03:00 lo vuelven a intentar solos: después de corregir la causa, usá **Empujar ahora** en esa variante y el producto vuelve a la cola.

Pricing solo empuja precio y stock de las variantes en el piloto, y solo cuando cambian de nuestro lado. Mientras el envío está apagado (como viene de entrada), solo registra lo que empujaría.

### Sin vincular

Variantes activas de Tienda Nube que GBP no tiene vinculadas, agrupadas por producto. Con permiso para corregir:

- **Vincular a…**: elegís el ítem de esa variante.
- **Vincular todas al mismo ítem** (en la fila del producto): vincula todas las variantes activas del producto al mismo ítem, por ejemplo las configuraciones de una notebook.
- **No vincular**.

### Vinculados OK

Las variantes cuyo vínculo cierra, con su origen. Es de solo lectura, salvo **Marcar duda** (con permiso para corregir), que manda la variante a **Dudas** hasta que alguien la corrija. Con **Mostrar** → **Marcadas No vincular** se ven las variantes que alguien marcó para no vincular.

### Pedidos (sombra)

Para cada pedido de Tienda Nube, Pricing arma el pedido que mandaría a GBP y lo compara con el que creó el módulo de Tienda Nube de GBP. Es una **sombra**: no se envía nada a GBP ni a Tienda Nube, y la solapa es de solo lectura. El número de la solapa es la cantidad de pedidos **con diferencias**. Se toman los pedidos creados desde el 1 de octubre de 2026 y se arman y se comparan cada 10 minutos.

Los filtros muestran cada uno su cantidad:

- **Con diferencias**: algún campo no coincide y nadie lo explicó. La columna **Novedades** dice cuál (por ejemplo «Difiere: Vendedor»).
- **A revisar**: Pricing no puede armar el pedido sin que alguien lo mire; la columna dice por qué (una variante en duda o sin vincular, un ítem sin IVA, un documento que no es DNI ni CUIT, etc.). Nunca se adivina.
- **GBP sin pedido**: pasaron 30 minutos desde que Tienda Nube creó el pedido y GBP no hizo ninguno.
- **Pendientes**: todavía no hay pedido de GBP para comparar.
- **Coinciden**: todos los campos coinciden o la diferencia es la esperada.

El selector **Área** filtra por el estado al que iría el pedido: **Área comercial (10)** para los pedidos cuyo pago todavía no se acreditó y **En preparación (20)** para los pagados. Es una decisión del dueño: los pedidos sin pago se crean igual, en Área comercial. GBP los deja en 5, y esa diferencia figura como **Esperada**, nunca como diferencia. Cuando después se acredita el pago, la fila indica que pasaría de 10 a 20.

Con **Ver** se abre la comparación campo por campo: cliente, vendedor, sucursal, condición de pago (st_id), estado, renglones (ítem, cantidad y precio, con $1 de tolerancia), envío, descuento por medio de pago y total. Igual que el módulo de GBP, el **envío** es un renglón con el ítem 2953 solo cuando el cliente paga el envío, y el **descuento por medio de pago** (por ejemplo, el de transferencia o efectivo) es un renglón con el ítem 2954 y cantidad -1; los dos van sin el IVA de su ítem. Cada campo dice **Igual**, **Esperada**, **Diferencia** o **Informativo** (los descuentos por cupón o promoción de Tienda Nube se muestran pero no deciden). Se ve también si el pedido estaba pagado cuando GBP lo creó.

Un pedido cancelado o anulado en Tienda Nube no se crearía. Si GBP ya tiene su pedido, la fila indica lo que haría Pricing: **se cancelaría** (si está antes de En preparación) o **hay que cancelarlo a mano** (si ya está en 20 o 50). Cómo se cancela un pedido en GBP desde Pricing todavía está por confirmar con GBP. Tampoco se envía.

Debajo de la lista, **Condición de pago (st_id) que usó GBP, por forma de pago** cuenta qué st_id puso GBP según cómo pagó el cliente en Tienda Nube. Sirve para decidir cómo se mapea cada forma de pago.

La solapa no muestra datos personales del comprador. Hace falta el permiso para ver las vinculaciones de Tienda Nube.

#### Envío a GBP

Arriba de la lista está el interruptor **Crear los pedidos de Tienda Nube en GBP**. Viene **apagado**: apagado, Pricing no escribe nada en GBP. Encendido, cada 5 minutos Pricing crea en GBP los pedidos que la sombra armó sin nada para revisar:

- Nunca crea dos veces el mismo pedido: antes de cada envío busca en GBP si ya hay un pedido con la marca de ese pedido de Tienda Nube (lo haya hecho el módulo de GBP o Pricing). Si lo hay, la fila dice **Ya estaba en GBP**.
- Un pedido pagado queda en **En preparación (20)**; uno sin pago, en **Área comercial (10)**, y pasa a 20 cuando Tienda Nube lo muestra pagado. La anotación interna es la misma que pone el módulo de GBP (**Orden: número (id)**).
- Pricing solo cambia el estado de los pedidos que creó él, y nunca lo hace retroceder: si alguien ya movió el pedido en GBP (por ejemplo, a **Ok para emisión**) o lo borró, Pricing lo deja como está. A un pedido que encontró ya creado en GBP solo le agrega la anotación si le falta. Si la anotación o el cambio de estado fallan, se reintentan con esperas cada vez más largas; a las 5 veces, la fila queda para revisarla a mano en GBP.
- Si GBP no contesta claro al crear un pedido, la fila queda **Sin confirmar** y no se vuelve a mandar: se confirma sola cuando una búsqueda lo encuentra en GBP; si a los 2 días no apareció, queda para revisarlo a mano en GBP. Si GBP lo rechaza, la fila dice **Falló** y se reintenta hasta 3 veces, cada 15 minutos.
- Un comprador con DNI sin cliente se da de alta solo, como consumidor final y con el vendedor del canal Tienda Nube (con las mismas reglas que **Nuevo cliente**), y su pedido sale en la vuelta siguiente. Si el alta no se puede hacer (por ejemplo, el alta de clientes en GBP está apagada), se reintenta cada 15 minutos sin gastar los 3 intentos del pedido. Si es GBP el que rechaza el alta, se intenta 3 veces y después el pedido espera a que alguien cargue el cliente. Un comprador con CUIT sin cliente también se da de alta solo, con los datos de ARCA: razón social, domicilio fiscal y condición de IVA (con la clave activa y sin impuestos activos queda como consumidor final). Si ARCA está caída se reintenta más tarde; si ARCA no conoce ese CUIT o no informa su condición de IVA, el pedido queda esperando a que alguien cargue o vincule el cliente, y sale solo cuando lo tiene.
- Un pedido cancelado en Tienda Nube no se manda, y Pricing nunca cancela pedidos en GBP.

**Solo estos pedidos**: si cargás ids de pedidos de Tienda Nube, solo se mandan esos (para probar con pocos). Vacío = todos. **Pedidos creados desde**: los anteriores no se mandan nunca; si lo dejás vacío, al encender toma ese momento, así no se manda el atraso viejo por error. Si lo apagás y lo volvés a encender, la fecha se mantiene: también se mandan los pedidos creados mientras estuvo apagado. Para que no salgan, cambiá la fecha antes de encender.

Encender pide confirmación; apagar es inmediato y frena el próximo envío. Para cambiarlo hace falta el permiso **Enviar pedidos de Tienda Nube a GBP** (tienda_nube.enviar_pedidos_gbp, administradores). Cada cambio queda en **Cambios del envío**, con quién y cuándo. Antes de encenderlo, el canal Tienda Nube tiene que tener su usuario de GBP en **Admin → Usuarios GBP**.

**Comparación del backlog** muestra todos los pedidos desde el 1 de octubre comparados con lo que hizo GBP, antes y desde el 30/11 (antes de esa fecha el módulo de GBP creaba solo algunos pedidos), las diferencias por campo (iguales, explicadas y sin explicar) y la lista de pedidos con diferencias sin explicar, que conviene mirar antes de encender el envío.

## En el celular

- Las pestañas y las tablas se deslizan de costado, con el producto o el pedido fijo. Tocá una fila para verla completa, con sus botones.
