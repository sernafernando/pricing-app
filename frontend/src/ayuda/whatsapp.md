# WhatsApp

Área: CRM
Ruta: CRM → WhatsApp
Permiso: Ver chats de WhatsApp (whatsapp.ver). Para leer las líneas propias de todos los vendedores: Ver los chats de todas las líneas de WhatsApp (whatsapp.ver_todas_lineas).

## Para qué sirve

La bandeja muestra los chats de WhatsApp que Pricing guarda de los teléfonos conectados, con su último mensaje, el cliente vinculado y el vendedor que le corresponde. Al elegir un chat se ve la conversación completa. Todo se actualiza solo: no hace falta recargar la página.

Cada usuario ve:

- la **línea compartida** (por ejemplo Ventas general);
- su **línea propia**, si tiene una;
- los chats de un cliente, o la línea entera, que le hayan prestado para cubrir a otro vendedor (ver **Prestar chats**);
- todas las líneas, si tiene el permiso para verlas.

Con el permiso **Responder chats de WhatsApp** (whatsapp.responder) se contesta desde Pricing en la línea compartida y en la propia (ver **Responder** más abajo). También se contestan los chats prestados. Las líneas que ves solo porque tenés el permiso para ver todas siguen siendo de solo lectura.

## Vincular el celular de una línea

Si el celular de una línea se desvincula, no entran ni salen mensajes y arriba de la Bandeja aparece un aviso con **Vincular celular**. Lo ven el dueño de la línea y, si la línea es compartida, todos los que usan WhatsApp. Quien configura WhatsApp ve el de todas las líneas. Cada línea tiene su renglón y su botón: se vinculan en cualquier orden.

La cruz cierra el aviso de esa línea en tu navegador. Vuelve a aparecer si la línea se vincula y se desvincula otra vez, si cambia lo que hay que hacer, o al otro día si sigue caída.

1. Tocá **Vincular celular**. Pricing prepara la conexión y muestra un código.
2. En el celular de la línea abrí WhatsApp, entrá en **Dispositivos vinculados** y tocá **Vincular dispositivo**.
3. Apuntá la cámara al código. Cuando dice **Celular vinculado**, listo: los mensajes que llegaron mientras tanto aparecen en unos minutos.

- El código se renueva solo. Si nadie lo escanea en unos minutos dice **El código venció**: tocá **Generar otro código**.
- **Ese celular tiene otro número**: se escaneó con un celular que no es el de la línea. Pricing lo desvincula y no guarda ninguno de sus chats.
- Vincula una persona a la vez: si otra lo está haciendo, Pricing dice quién.
- Si la línea todavía no tiene su número, la ventana lo pide antes de mostrar el código: escribilo con código de área y tocá **Seguir**. Se escribe una sola vez y solo se puede vincular ese celular; después lo cambia quien configura WhatsApp.
- El mismo número no puede estar en dos líneas: si ya es de otra, Pricing dice de cuál.
- Si WhatsApp pide una clave de acceso, avisale a quien configura WhatsApp.
- No compartas el código ni le saques foto: quien lo escanea conecta su WhatsApp a la línea.

## Cómo se usa

1. Abrir **CRM → WhatsApp**.
2. Si hay más de una línea, arriba se elige cuál ver, o **Todas**.
3. Buscar por nombre o número de WhatsApp, o por el cliente vinculado (nombre, CUIT, código).
4. Filtrar con un toque:
   - **Míos**: los chats cuyo vendedor sos vos (solo aparece si tu usuario tiene vendedor de GBP).
   - **Sin responder**: el último mensaje es del cliente y pasó más de 1 hora. Internos y descartados no cuentan, ni los cerrados con **Contactado por mail** o **Listo (no requiere respuesta)**.
   - **Por vincular**: los que todavía no tienen cliente.
   - **Internos**: los números de la empresa.
5. Tocar un chat para abrir la conversación. Si tiene más mensajes viejos, arriba aparece **Ver mensajes anteriores**.
6. A la derecha de la conversación está el **panel del cliente** (ver abajo). En pantallas angostas se abre con el botón **Ver cliente**, arriba a la derecha de la conversación.

## Qué muestra cada chat

- **Estado**: Vinculado, Por vincular, Prospecto, Descartado, Interno o **Volvió a escribir** (un descartado que escribió de nuevo).
- **Tiempo en rojo**: cuánto hace que el cliente espera respuesta.
- **Sin leer**: el círculo azul con un número dice cuántos mensajes del cliente no viste (hasta **99+**). Es **tuyo**: cada usuario tiene el suyo, y que otro lea el chat no lo cambia. Cuenta desde la primera vez que entrás a Pricing con esta función: los mensajes anteriores no aparecen como sin leer.
- **Vendedor**: el asignado en Pricing al cliente; si no tiene, el del cliente en GBP cuando es una persona; si el chat no tiene cliente, el dueño de la línea; si no, **Sin asignar**.

En la conversación, los mensajes citados muestran el texto original; los editados dicen **Editado** (también los que se editaron desde el teléfono o los que editó el cliente) y los borrados **Mensaje eliminado**. Los archivos se traen de WhatsApp al abrirlos:

- **Fotos y stickers**: se ve la miniatura. Al tocarla se abre grande, con botones para verla en tamaño real, **Descargar** y **Abrir en otra pestaña**. Escape la cierra.
- **Audios y videos**: **Reproducir** los trae y los reproduce ahí mismo.
- **Documentos**: **Descargar**, y **Abrir** en otra pestaña si es un PDF. Los tipos que el navegador podría ejecutar solo se descargan.
- Las fotos, documentos y audios que llegan se guardan en Pricing solos en pocos minutos, así siguen disponibles aunque WhatsApp los borre después. Los videos se traen recién al reproducirlos.
- WhatsApp borra los archivos viejos. Si ya no lo tiene, la tarjeta dice **Ya no disponible en WhatsApp**. Pasa con archivos viejos que nadie abrió a tiempo.

Los links de los mensajes se pueden tocar y se abren en otra pestaña. Al lado de cada uno hay un botón para copiarlo. Los tildes azules indican que el cliente leyó el mensaje.

**Mensajes que llegan con el chat abierto**: entran solos en un par de segundos, también los que se mandan desde el teléfono o los que manda otro usuario de Pricing. Lo que estés escribiendo, el archivo adjunto y la cita quedan como estaban. Si estás leyendo más arriba, la conversación no se mueve y abajo aparece **N mensajes nuevos**: al tocarlo vas al último. En la lista, el chat sube y se actualizan los contadores. Si se corta la conexión, al volver aparece lo que llegó mientras tanto.

**Mensajes sin leer**: al abrir un chat, su número se borra solo para vos. Con el chat abierto, lo que llega cuenta como leído si lo tenés a la vista: si la pestaña está oculta o estás leyendo más arriba, queda sin leer hasta que vuelvas o bajes al final. Para dejarlo pendiente, tocá **Marcar como no leído** (el círculo con un punto, arriba en la conversación): el chat se cierra y en la lista queda un punto azul hasta que lo vuelvas a abrir. Nada de esto le avisa al cliente: WhatsApp no le muestra que lo leíste.

**Cuándo lo recibió y lo leyó el cliente** (solo en los mensajes nuestros): al pasar el mouse sobre los tildes se ve **Entregado 14:30** o **Leído 14:32**. Con el botón **Info. del mensaje** (la **i** al lado del mensaje) se ven las tres horas: **Enviado**, **Entregado** y **Leído**. Los mensajes anteriores a esta función muestran el estado sin la hora. Si el cliente desactivó la confirmación de lectura en su WhatsApp, el mensaje queda en **Entregado**.

## El ícono de la barra de arriba

El **logo de WhatsApp**, al lado de la campana, te avisa desde cualquier pantalla. Tiene dos números, cada uno en **chats** con mensajes sin leer o marcados como no leídos (hasta **99+**):

- **Rojo, arriba: los tuyos.** Los chats de tus clientes, los que te derivaron y los de tu propia línea.
- **Azul, abajo: los de líneas compartidas.** Los demás: sin asignar o de otro vendedor. También los de los clientes de un colega a los que te dieron acceso, mientras dure el acceso. Si ves todas las líneas, los chats de la línea propia de otro vendedor no cuentan en ninguno de los dos.

Un chat nunca cuenta en los dos, y si te lo asignan pasa solo de uno al otro. Un número en cero no se muestra; sin nada pendiente, el ícono queda en gris. Al pasar el mouse se lee en palabras: **3 tuyos · 12 de líneas compartidas**.

Al tocarlo se abre la lista de los últimos: quién es, el último mensaje y la hora. Tocá uno para abrir ese chat en la **ventana flotante**, **Buscar un chat** para elegir otro, o **Bandeja completa** para ir a la bandeja. Al leer el chat, el número baja. Los chats familiares no cuentan ni aparecen. Solo lo ve quien tiene acceso a alguna línea.

## La ventana flotante

Sirve para contestar un chat desde cualquier pantalla de Pricing, sin salir de lo que estabas haciendo. Se abre tocando un chat en el ícono de WhatsApp de la barra de arriba, y sigue abierta al cambiar de pantalla.

- **Un chat a la vez**: la flecha de arriba a la izquierda vuelve a la lista para pasar a otro. Se lee, se responde y se ve el cliente igual que en la bandeja. Las carpetas y las etiquetas están solo en la bandeja.
- **Minimizar**: queda una barra abajo con el nombre y cuántos mensajes nuevos hay. Minimizada, lo que llega queda sin leer.
- **Cambiar el tamaño**: arrastrá el borde izquierdo, el de arriba o la esquina entre los dos. Queda guardado para tu usuario en todas tus computadoras. En una pantalla más chica se ajusta sola. En el celular ocupa toda la pantalla.
- **Abrir en la bandeja completa** (las flechas): lleva el mismo chat a la bandeja, con lo que estabas escribiendo, y cierra la ventana. En la bandeja la ventana no aparece.
- **Con un mail abierto**: quedan una al lado de la otra. Si no entran las dos, la que abrís minimiza a la otra.

**Lo que escribís queda en su chat**, también el archivo elegido y la cita, aunque cambies de chat, minimices, cierres la ventana o pases a la bandeja. Se guarda mientras Pricing esté abierto: al recargar la página avisa antes, y al cerrar sesión se borra.

**Si no la querés**: tocá el ícono de WhatsApp de la barra de arriba y destildá **Abrir los chats en ventana flotante**. El ícono te vuelve a llevar a la bandeja. Lo que tenías sin mandar no se pierde: está en ese chat de la bandeja.

## Responder

La respuesta sale **del mismo número al que escribió el cliente**: la línea del chat.

1. Escribir en la caja de abajo de la conversación.
2. **Enviar** (el botón azul). En la computadora también con **Enter**; **Shift+Enter** agrega una línea. En el celular, Enter agrega una línea y se envía con el botón.
3. Debajo de la caja se ve **Enviando…** y después **Enviado**, y el mensaje aparece en la conversación. Mientras se envía, la caja no se puede editar. A veces dice **Enviado. Aparece en el chat en unos minutos.**: el cliente ya lo recibió y la copia llega a Pricing un rato después.

**Respuestas rápidas**: escribir **/** al principio de la caja, o tocar el rayo (**Respuestas rápidas**), y elegir una. Se explica en **Respuestas rápidas y variables**.

**Cliente de otro vendedor**: si el cliente del chat es de otro vendedor, antes de enviar Pricing pregunta **Este cliente es de … ¿Querés escribirle igual?**. **Cancelar** no envía nada y el texto queda en la caja. **Escribir igual** lo envía, y en ese chat no vuelve a preguntar hasta que lo cierres.

**Quién lo mandó**: arriba de cada mensaje que salió de Pricing se ve el nombre de quien lo escribió. Los que se mandaron desde el teléfono no llevan nombre.

**Responder un mensaje (citarlo)**: como en WhatsApp. Pasar el mouse sobre cualquier mensaje, del cliente o tuyo (en el celular, los botones ya se ven), y tocar la flecha **Responder este mensaje**. La cita aparece arriba de la caja y se quita con la **X**; el cliente ve tu respuesta con el mensaje citado. Si citás una foto o un documento sin texto, la cita dice qué es (**Imagen**, **Documento PDF**…). Si el mensaje citado es tan viejo que Pricing no lo tiene, se ve el texto que manda WhatsApp con la respuesta.

**Editar un mensaje enviado**: hasta 15 minutos después de enviarlo, si es un mensaje de texto nuestro (también si se mandó desde el teléfono).

1. Pasar el mouse sobre el mensaje (en el celular, los botones ya se ven) y tocar el lápiz **Editar este mensaje**.
2. Cambiar el texto en la caja y tocar el **tilde** azul (en la computadora también con **Enter**). Con la **X** o **Esc** queda como estaba. Si tenías una respuesta a medio escribir, vuelve al terminar.
3. El mensaje queda con el texto nuevo y dice **Editado**, igual que en el WhatsApp del cliente.

Lo puede editar quien puede responder en esa línea. El texto anterior queda guardado en la auditoría, con quién lo cambió. Ahí el texto lo ve solo quien puede leer ese chat. Si WhatsApp no lo acepta, el mensaje queda como estaba y se ve el motivo. Si WhatsApp no contesta, avisa que **puede que se haya editado**: revisá el chat antes de probar de nuevo. Las fotos, los documentos y sus textos no se editan desde Pricing.

**Adjuntar una foto o un documento**:

1. Tocar el clip (**Adjuntar**) al lado de la caja y elegir **Foto o documento**, o arrastrar el archivo sobre la caja, o pegarlo (Ctrl+V) en la caja.
2. Arriba de la caja aparece el archivo con su tamaño; la **X** lo saca.
3. Si querés, escribí un texto: va junto con el archivo.
4. **Enviar**. Mientras sube se ve **Subiendo… N %**; después aparece en la conversación como los archivos que llegan.

Las fotos JPG, PNG y WebP salen como foto; todo lo demás (PDF, Excel, Word, videos…) como documento. Se manda un archivo por vez, de hasta 14 MB (si es más grande, lo avisa antes de subirlo). También se puede citar un mensaje y adjuntar un archivo en la misma respuesta.

**Compartir un contacto**:

1. Tocar el clip (**Adjuntar**) y elegir **Contacto**. Aparecen los contactos del celular de la línea de ese chat: con el nombre agendado o, si no están agendados, con el de su perfil de WhatsApp. No aparecen los que no tienen nombre ni los que WhatsApp muestra sin teléfono.
2. Buscar por nombre o número y marcar uno o varios (hasta 20).
3. **Enviar contacto**. Sale como tarjeta, con ese mismo nombre. Si estabas respondiendo un mensaje, va con la cita.

Lo puede usar quien puede responder en esa línea. Los contactos se leen del celular en el momento y Pricing no los guarda: si la línea está desconectada, no se pueden ver. Los familiares los ve solo el dueño de la línea.

**Tarjetas de contacto**: las que llegan y las que se mandan muestran el nombre y los teléfonos. En las que llegaron antes del 28/12, los datos se ven solo en el celular. Las tarjetas no se reenvían desde Pricing.

**Reenviar un mensaje**: pasar el mouse sobre el mensaje y tocar **Reenviar este mensaje** (la flecha hacia la derecha). Buscá los chats por nombre o número, marcá hasta 20 y tocá **Reenviar a N chats**. A cada chat le llega desde su propia línea, y si era una foto o un documento le llega el archivo con su texto. Al terminar se ve cómo salió cada uno: **Enviado**, o el motivo si no se pudo. Si alguno es cliente de otro vendedor, aparece **Enviar igual** para mandárselo de todos modos. Si WhatsApp ya no tiene el archivo, no se reenvía a nadie y lo avisa.

**Si no se envía**:

- Aparece **No se envió** con el motivo y el texto queda en la caja. **Reintentar** lo vuelve a mandar sin riesgo de que el cliente lo reciba dos veces.
- Si WhatsApp tardó demasiado, el mensaje **puede haberse enviado**: Pricing vuelve a traer la conversación para que lo veas. Si ya está, borrá el texto; si no está, cambialo un poco y envialo de nuevo.
- Si en lugar de la caja dice **No podés responder desde esta línea.**, te falta el permiso para responder, la línea no es tuya, compartida ni prestada, o la línea está apagada. Si es un chat prestado, dice el motivo y a quién avisarle.

## Respuestas rápidas y variables

Son textos guardados con un atajo. **Nunca se envían solos**: el texto queda en la caja, lo revisás y tocás **Enviar**.

**Usar una**:

1. Escribir **/** al principio de la caja. Aparece la lista; al seguir escribiendo se achica (**/pre** deja las que empiezan con *pre*). Una fecha o un enlace no la abren.
2. Elegir con las flechas y **Enter**, o tocándola. **Esc** cierra la lista.
3. Si ya tenías algo escrito, usar el rayo (**Respuestas rápidas**): el texto entra donde está el cursor.

**Variables**: lo que va entre llaves se completa solo.

- **{nombre}**: el nombre del chat. Si el chat no tiene, el del cliente vinculado.
- **{mi_nombre}**: tu nombre.
- **{fecha}**: la fecha de hoy.
- **Las tuyas**: un nombre y un texto fijo, por ejemplo **{direccion}** con la dirección del local.
- **Cualquier otra**, como **{número de pedido}**, te la pide al usar la respuesta.

**Sin respuesta rápida**: escribir **{** en cualquier parte de la caja muestra las variables con lo que pone cada una. Al elegirla entra su texto. También podés escribirla entera, o pegar un texto que la tenga. Sirve igual en el texto de un archivo y al editar un mensaje enviado. Las llaves que no son una variable quedan como las escribiste.

**El panel de datos**: aparece al lado de la caja (arriba, si la conversación es angosta) con cada variable del mensaje. Al cambiar una, cambia en el texto sin tocar lo que escribiste a mano. En **Nombre** se puede elegir el del chat o el del cliente con un toque.

- **{nombre}** y tus variables, cambiados en el panel, quedan así **para ese chat**, conteste quien conteste. No cambian el cliente, el contacto ni la variable guardada.
- **{mi_nombre}** cambiado queda **para vos**, en todos los chats y mails.
- **{fecha}** y los datos que te pide valen solo para ese mensaje.
- **Volver al original** deshace el cambio.

**Si no se pudieron leer las variables**, o el nombre corregido en ese chat, avisa al lado de la caja. **Reintentar** los lee de nuevo y los pone en el texto. **Enviar igual** lo manda como está escrito.

Si falta un dato, al enviar avisa **Falta completar**. **Completar** te lleva al dato. **Enviar igual** aparece solo si lo que falta es un dato que pide la respuesta.

**Crear, cambiar o borrar**: en la lista, **Nueva** o **Mis respuestas**.

1. Poner el **Atajo** y el **Mensaje**. Debajo están las variables que podés usar: tocá una y entra donde está el cursor.
2. **Crear una variable** agrega una tuya sin salir de la respuesta.
3. **Guardar**.

**Pegar varias**: para traer las que tenés en WhatsApp. Copiá cada atajo en un renglón, con la barra, y abajo su texto. También sirven dos columnas de una planilla. Antes de guardar ves la lista: las que tienen un problema no se guardan, y las que ya tenés se cambian solo si marcás **Reemplazarla**.

**Pestaña Variables** (en **Mis respuestas**): tus variables y las compartidas. Si cambiás lo que pone una, cambia en todas las respuestas que la usan. Al borrarla avisa en cuáles está; ahí te va a pedir el dato.

**Compartir**: cada uno ve solo las suyas. Con el permiso **Compartir respuestas rápidas de WhatsApp** (de entrada lo tienen los administradores) se comparten respuestas y variables con usuarios o roles. Quien las recibe las usa, pero no las cambia.

**Tus variables en una respuesta compartida**: lo que pone una variable tuya no lo ve nadie más hasta que vos digas que sí. Vale también si creaste la variable después, si pegaste el texto o si otra persona la agregó a tu respuesta.

- En la lista aparece **1 dato tuyo por confirmar**, y en **Mis respuestas** la pregunta, con quiénes reciben la respuesta. Elegir **Sí, compartir** o **No**.
- Mientras no digas que sí, a los demás se les pide que lo completen.
- La respuesta se cambia cuando quieras, en la misma lista: **Compartir** o **Dejar de compartir**.
- Si alguien suma otra persona u otro rol a la respuesta, se deja de compartir y te vuelve a preguntar. Quien entra a un rol que ya la recibe la usa igual que los demás.

## Pasar a mi WhatsApp

Sirve para seguir la conversación desde tu propio WhatsApp. Pricing le avisa al cliente desde la línea donde escribió, con un mensaje que lleva tu nombre y el link a tu número.

1. En la conversación, tocar **Pasar a mi WhatsApp** (arriba a la derecha; en el celular, el ícono del teléfono).
2. Se abre una vista previa con el mensaje que va a recibir el cliente.
3. **Enviar y derivar** lo manda. **Cancelar** no manda nada.
4. Arriba de la conversación aparece **Derivado a {vendedor}** con la fecha y la hora. Los demás siguen viendo el chat y el aviso.

- Si el botón está apagado, debajo dice por qué. Por ejemplo, **Cargá tu WhatsApp en tu legajo**: falta tu número en el legajo.
- Si el cliente es de otro vendedor, pregunta **¿Querés derivarlo igual?** antes de enviar.
- Si no se envió, **Reintentar** lo vuelve a mandar sin que el cliente lo reciba dos veces. Si dice **Puede que se haya enviado**, no se ofrece reintentar: revisá la conversación antes de volver a intentar.

## Panel del cliente

**Si el chat está vinculado** muestra:

- el cliente, con su código; **Ver ficha** abre su ficha en **Clientes** (con el permiso para ver Clientes) y **Desvincular** lo desvincula (con el permiso para vincular chats);
- sus teléfonos, emails y vendedor, igual que en Métricas → Clientes: ahí mismo se agregan o quitan contactos, se asigna vendedor y se vinculan otros chats, según los permisos de cada uno. Con el permiso para gestionar empleados, el nombre del vendedor abre su legajo;
- **Historial · últimos 12 meses**: total con IVA, cantidad de compras, última compra y las 5 operaciones más nuevas. **Ver todo** abre la lista completa, sin límite de fecha, y se puede filtrar por origen. Cada uno ve solo los orígenes que ya puede ver en su pantalla:
  - **Por fuera** (facturas y notas de crédito): con el permiso de Métricas por fuera; quien ve solo sus ventas, acá también;
  - **Mercado Libre**: con el permiso de Métricas ML, y solo tus marcas si trabajás con marcas asignadas;
  - **Tienda Nube**: con el permiso de su tablero;
  - **Pedidos** todavía sin facturar: los de GBP con el permiso de Pedidos pendientes, y las ventas cargadas en Pricing con el permiso para cargarlas;
  - **Garantías**: con el permiso para ver RMA;
- el total suma solo lo vendido: no suma lo cancelado o devuelto, los pedidos sin facturar, lo que no se pagó ni lo que no es seguro. **Sin factura vinculada** es una venta de Mercado Libre que todavía no está unida a una factura y se encontró por el mismo CUIT o DNI: si está paga, suma igual. Un carrito de Mercado Libre es una sola compra, aunque tenga varias ventas en la lista. **Ya suma en Por fuera** es una venta de Mercado Libre o de Tienda Nube cuya factura está entre las de por fuera que ves: suma ahí y no dos veces. Puede faltar alguna venta de Mercado Libre que no se pudo unir a ningún cliente;
- las **notas de crédito** se ven con su fecha, número e importe, y restan del total lo que su factura sumó. Cada una aparece en el origen de la factura que descuenta, y la ve quien puede ver ese origen. Una factura **Anulada con nota de crédito** no cuenta como compra. **Misma venta, refacturada** es la factura que reemplaza a una anulada: las tres (factura, nota de crédito y factura nueva) son una sola compra. **Ya descontada** es la nota de una venta que ya no sumaba, por ejemplo porque Mercado Libre la devolvió: no resta otra vez. **De una compra anterior** es la nota de una factura de hace más de 12 meses: resta en **Ver todo**, no en el panel. Si dice **No encontramos la factura**, la nota se ve y no resta. **Solo tenemos la factura** es una venta que no está en nuestra copia y se muestra, y suma, por su factura: son casi todas las de Mercado Libre de enero a mayo de 2025;
- hay facturas y notas de crédito desde el 01/01/2025: lo de antes no aparece;
- **Pueden ser de este cliente**, al final de **Ver todo**: operaciones que no son seguras, con el dato que coincide o el que falta. Si un origen no carga, el panel dice cuál y ofrece **Reintentar**. Los números de cliente que comparten muchas personas, como consumidor final, no tienen historial;
- con el permiso de Métricas por fuera, sus llamadas;
- **Otros chats** del mismo cliente o del mismo número en otra línea; al tocar uno se abre.

Cuando cada uno trabaja en Odoo a su nombre, para vincular un chat, para **Deshacer** ese vínculo y para agregar o quitar contactos hace falta tu clave de Odoo: si no tenés una activa, tocá **Activar mi clave** en el aviso y probá de nuevo.

**Si el chat no está vinculado** (con el permiso para vincular chats):

- **Puede ser este cliente**, arriba del buscador: los clientes que ya existen y coinciden con el teléfono del chat, o con un CUIT o DNI que la persona escribió en los últimos 200 mensajes. Dice por cuál dato coincide y, si son varios, aparecen todos. Es solo una sugerencia: nada se vincula hasta tocar **Elegir**.
- **Buscar cliente** por DNI, CUIT, nombre, dirección o código, y tocar **Elegir** para vincularlo. El número se agrega a los teléfonos del cliente. Justo después aparece **Deshacer**.
- **Crear cliente** (además con el permiso para crear clientes): si el cliente no existe, lo crea desde el chat, en Pricing, GBP y Odoo, y el chat queda vinculado solo. Abre la ventana **Nuevo cliente** de **Clientes** con los datos del chat:
  - ya vienen puestos el teléfono, el nombre de WhatsApp (revisalo: si ARCA tiene el nombre, lo reemplaza, salvo que lo hayas cambiado a mano) y el vendedor del chat, si podés elegir vendedor;
  - **En el chat escribió**: el CUIT, el DNI o el email que el cliente mandó en los últimos 200 mensajes. Se cargan solo si tocás **Usar …**;
  - si el teléfono ya es de un cliente, aparece ese cliente: **Usar este cliente** vincula el chat a él en lugar de crear otro. Lo mismo si el documento ya tiene cliente;
  - al tocar **Crear cliente**, el número se agrega a los teléfonos del cliente y aparece **Deshacer**, igual que con **Elegir**;
  - si el cliente se creó pero el chat no se pudo vincular, el panel lo dice y ofrece **Vincular N° …**: no hace falta crearlo de nuevo;
  - se crea un cliente por vez para cada número. Mientras alguien lo está creando, el panel muestra quién, con qué documento y en qué estado, y **Crear cliente** no aparece, tampoco en el chat de ese número en otra línea. Si el chat ya tiene cliente, no se crea otro;
  - si GBP no confirmó el alta en el momento, el chat se vincula solo cuando se confirma, y con **Revisar en GBP** se puede resolver desde el panel. Si el cliente no se creó, el panel lo avisa y **Crear cliente** vuelve a aparecer.

  Cómo se completa la ventana está en la ayuda de **Clientes**.
- **Prospecto**: todavía no compra. **Descartar**: no es cliente. Un chat prospecto o descartado se puede devolver con **Volver a Por vincular**.
- **Marcar como interno** (solo con el permiso de configuración de WhatsApp): el número es de la empresa. Se quita de los internos desde **Números para vincular**.

**Crear en Odoo** (con el permiso de calendario y tareas de Odoo): crea una **tarea** o un **evento** en Odoo a partir del chat. El título ya viene puesto («Seguir a …»), y la descripción trae un enlace que vuelve a este chat. Si el chat está vinculado y tenés el permiso para ver clientes, también queda atado al cliente. En una tarea se elige el **Proyecto** (y, si hace falta, **Vence**), y queda asignada a vos. En un evento, **Inicio** y **Fin** arrancan en la próxima hora en punto, y con **Los invitados pueden editar** (apagado de entrada) los invitados que sumes después en Odoo también pueden cambiarlo. Si Odoo no lo acepta, se muestra su mensaje. En un chat marcado como familiar no aparece. **Esc** cierra solo esta ventana, no el panel del chat.

**Productos mencionados** (lo ve quien puede ver el chat, sin ningún permiso de productos, esté o no vinculado el chat; nunca muestra costos): los productos nuestros que aparecen en los últimos 200 mensajes del chat, el más reciente primero. Un producto aparece cuando el mensaje tiene:

- una publicación de MercadoLibre vinculada a ese producto, como link o como código (`MLA…`);
- su EAN (los ceros adelante no importan).

De cada uno se ve el precio de lista ML, el stock, las publicaciones nombradas y cuántos mensajes lo mencionaron. Al tocar el nombre se abre **Tienda** buscando el código del producto. Sin acceso a Tienda, el nombre se ve sin enlace. Si el chat no nombra ningún producto, la sección no aparece. Los mensajes eliminados no cuentan.

## Prestar chats

Para vacaciones o ausencias: otra persona lee y responde tus chats desde Pricing. Podés prestar **un cliente** o **la línea entera**. Lo hace el vendedor de la línea; quien tiene el permiso para prestar chats o el de configuración de WhatsApp puede prestar los de cualquier vendedor.

1. Abrí un chat del cliente y, en su panel, tocá **Prestar**. Para prestar la línea entera también podés tocar **Prestados**, al lado de los filtros, y **Prestar una línea**.
2. Elegí qué prestás, a quién, y desde y hasta qué día (el último día queda incluido), o **Sin fecha: hasta que lo quite**.
3. Si querés que esa persona no conteste desde tu número, tildá **Responder con otra línea** y elegí cuál. Solo aparecen las líneas donde ya puede responder.
4. Tocá **Prestar**.

**Qué puede hacer quien cubre**

- Lee y responde esos chats, y los marca como **Listo**. Con la línea entera, también los chats nuevos. Si prestaste un cliente, vale para todos sus números, también los que se vinculen después.
- En la lista esos chats dicen **Cubrís a …**, y arriba de la caja se ve desde qué número sale la respuesta. Si sale por otra línea, el cliente ve ese otro número, lo que conteste entra ahí, y en ese chat no se puede citar ni editar.
- Nunca ve los chats familiares. No puede volver a prestar los chats, desvincular la línea ni usar **Pasar a mi WhatsApp** en ellos.
- Si la línea elegida para responder deja de servir, el mensaje no sale y Pricing dice por qué: nunca cambia de línea solo.

**Quién tiene los pendientes**

- Mientras dura el préstamo, lo que espera respuesta le cuenta a quien cubre, no al vendedor: ni en **Sin responder**, ni en los contadores, ni en CRM → Mi día. Lo que ya esperaba respuesta de antes también le aparece a quien cubre en **Sin responder**, para que alguien lo conteste; en Mi día, los días de antes del préstamo siguen siendo del vendedor.
- Si quien cubre no puede contestar un chat, por ejemplo porque la línea elegida no sirve para ese cliente, le sigue contando al vendedor.
- Si quien cubre contesta desde otra línea, el chat prestado sale solo de **Sin responder**. Vuelve si el cliente escribe ahí de nuevo.
- Cuando termina, lo que siga sin contestar vuelve a contarle al vendedor desde ese momento, no por los días que no estuvo.

**Al volver**: cada mensaje dice quién lo escribió. Los que salieron por otra línea dicen **Salió por …** con el nombre de esa línea.

**Quitar o cambiar**: en el panel del cliente o en **Prestados** se ve todo lo prestado. **Quitar** lo corta en el momento, también si la otra persona tiene el chat abierto. Para cambiar las fechas o la línea, quitalo y prestalo de nuevo. Los préstamos viejos que dicen **Solo lee** siguen así: con **Reemplazar** pasan a leer y responder.

## Chats familiares

En la línea de un vendedor, los chats personales (familia, amigos) se marcan como **familiares**: esos chats los ve **solo el dueño de la línea**. Los administradores, quien lee todas las líneas y quien cubre al vendedor por vacaciones no los ven en la bandeja, la búsqueda, los contadores, la ficha del cliente ni en ningún otro lado, y no pueden escribirles.

- Solo el dueño de la línea ve, en el panel del chat, **Marcar como familiar**. Antes de marcarlo, Pricing explica quién deja de verlo; se confirma con **Marcar**.
- Un chat familiar dice **Familiar: solo lo ves vos.** No se vincula a clientes ni se marca como interno.
- Un chat vinculado a un cliente no se puede marcar: primero hay que desvincularlo.
- **Quitar familiar** lo vuelve a mostrar a quien lee la línea; también pide confirmación.
- Los números familiares también se pueden cargar antes de activar la línea, desde **Números para vincular → Líneas**.

## Carpetas y etiquetas

Ordenás tus chats como en un mail: con **carpetas** que armás vos y con **etiquetas** que sirven de filtro.

**Carpetas**
- Son tuyas: nadie más las ve, tampoco los administradores. En la computadora están a la izquierda de la lista; en pantallas angostas y en el celular, en el selector de arriba.
- **Todos los chats** muestra la bandeja completa, como siempre. **Bandeja de entrada** muestra los chats que no pusiste en ninguna carpeta. Al lado de cada carpeta ves cuántos chats tiene y, en rojo, cuántos esperan respuesta.
- Cada chat va en una sola de tus carpetas. Para moverlo, abrilo y usá el botón de la carpeta, debajo del nombre (**Mover a…**). Moverlo cambia solo tu vista: otro vendedor puede tenerlo en otra carpeta suya.

**Etiquetas**
- Un chat puede tener varias. Las ves en cada chat de la lista y debajo del nombre en la conversación. Las ponés o sacás desde **Etiquetas**, en la conversación.
- Filtran la lista estés en la carpeta que estés: tocá una etiqueta arriba de la lista, o la de cualquier chat, para ver solo los chats que la tienen. Otro toque saca el filtro.
- **Personales**: las creás vos y solo las ves vos.
- **Globales**: las ven todos. Ya vienen **Urgente**, **Para cotizar**, **Seguimiento** y **Postventa**. Cualquiera que vea el chat puede ponerlas o sacarlas, pero crearlas, cambiarlas o borrarlas pide el permiso **Etiquetas globales de WhatsApp** (de entrada lo tienen los administradores).

**Carpetas y etiquetas** (abajo de las carpetas, o el engranaje al lado del selector) sirve para crear, renombrar, ordenar y borrar tus carpetas, y para crear y cambiar etiquetas. Si borrás una carpeta, sus chats vuelven a la Bandeja de entrada. Si borrás una etiqueta, se quita de los chats.

## Acomodar las secciones (computadora)

En pantallas anchas, cada usuario acomoda la bandeja a su gusto y la encuentra igual la próxima vez, en cualquier computadora:

- **Secciones** (el botón con el ícono de columnas, al lado del buscador): mueve **Carpetas**, **Chats**, **Conversación** y **Cliente** un lugar a la izquierda o a la derecha. **Restablecer** vuelve al orden y los anchos de siempre.
- **Plegar carpetas** (el botón de arriba de las carpetas): la columna de carpetas queda angosta, solo con los íconos. Cada ícono sigue filtrando, muestra en rojo cuántos chats esperan respuesta y dice su nombre al pasar el mouse. **Desplegar carpetas** la vuelve a abrir. Queda como la dejaste.
- **Ancho**: arrastrar el borde de **Chats** o de **Cliente** que da a la conversación. También se puede hacer con el teclado: Tab hasta el borde y las flechas izquierda y derecha. La conversación ocupa el resto y nunca queda más angosta que 360 px.
- En pantallas angostas y en el celular la bandeja se ve como siempre.

## En el celular

- Primero se ve la lista de chats. Al tocar uno, la conversación ocupa toda la pantalla; la flecha de arriba a la izquierda vuelve a la lista.
- Debajo del nombre hay una barra con el cliente, su vendedor y el estado. Al tocarla se abre una hoja desde abajo con el cliente:
  - **Historial**: las compras por fuera y las llamadas (solo con el permiso de Métricas por fuera);
  - **Contacto**: teléfonos, emails, vendedor y **Prestar chats**;
  - **Chats**: otros chats del mismo cliente.
- Si el chat no está vinculado, la hoja muestra el buscador de clientes y las acciones Crear cliente, Prospecto, Descartar y Marcar como interno.
- Si hay varias líneas, deslizá la barra de arriba para verlas todas.

## Cerrar un chat sin responder

Arriba de la conversación están siempre **Contactado por mail** (lo resolviste por mail) y **Listo (no requiere respuesta)** (un "gracias", un "ok"), sin esperar la hora de **Sin responder** y también si el último mensaje es tuyo. El chat marcado no entra en **Sin responder**; si ya estaba, sale. En la lista queda la etiqueta con la marca. **Deshacer** lo vuelve atrás. Es la misma marca que en CRM → Mi día y queda registrado quién y cuándo la puso. En un chat ya respondido, la marca no cambia nada en Mi día.

Si el cliente vuelve a escribir, la marca se va sola y podés volver a ponerla. Si justo llegó un mensaje que todavía no se veía en tu pantalla, avisa y no marca el chat, para que no quede cerrado sin leer. Si ese día ya clasificaste el chat en Mi día, podés marcarlo igual: la clase queda como estaba.

No aparecen en la línea de otro vendedor. Hace falta el permiso para responder.

**El sistema también marca Listo.** Cuando ya le contestaste y el cliente solo cierra ("gracias", "ok", "dale", "perfecto", un 👍 o un sticker), el chat queda en **Listo · lo marcó el sistema**. Con **Deshacer** vuelve a quedar pendiente, y no se marca de nuevo hasta que le escribas. No se marca si:

- el mensaje dice algo más, como "gracias, ¿y cuánto sale el envío?", o antes escribió otra cosa que no contestaste;
- lo último que le escribiste era una pregunta, también sin signo ("decime si te lo reservo"): un "dale" puede confirmar una compra;
- lo último que le mandaste fue un audio o un video sin texto: no se sabe si preguntaba algo;
- le prometiste una respuesta ("dejame averiguar y te aviso", "te confirmo en un rato"): todavía se la debés;
- el cliente mandó una foto o un audio;
- ese día ya clasificaste el chat en Mi día.
