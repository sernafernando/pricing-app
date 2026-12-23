# Actividad del equipo

Área: CRM
Ruta: CRM → Actividad del equipo
Permiso: Ver la actividad diaria del equipo (crm.ver_equipo).

## Para qué sirve

Muestra en una tabla lo que cada vendedor tiene en **Mi día**: una fila por vendedor y por día. Sirve para ver de un vistazo quién cargó su día, quién tiene chats sin responder y cuánto tarda cada uno en contestar.

Las columnas son:

- **Segmento**, **Reuniones / visitas** y **Emails**: lo que el vendedor cargó a mano. Si un día hábil no lo cargó, **Segmento** dice **Sin cargar** y las otras dos muestran **—**.
- **Llamadas** y **Conversaciones**: las llamadas de Anura de sus internos (si tiene varios, se suman) y sus chats de WhatsApp del día. Si su legajo no tiene un interno asignado, **Llamadas** dice **Sin interno**.
  Una llamada entrante que pasó por el grupo Ventas cuenta para la persona cuyo interno la atendió. Una llamada interna entre dos vendedores está en el día de cada uno; en **Equipo (total)** se cuenta una sola vez, por eso el total puede ser menor que la suma.
- **Grupo Ventas (sin atribuir)**: una fila aparte, solo con todos los vendedores a la vista, con las llamadas entrantes al grupo Ventas de las que Anura no dice qué interno las atendió (o que nadie atendió). Así no desaparecen.
- **Sin clasificar** y **Sin responder**: lo que le falta resolver ese día. Cuando hay alguno se marca con un ícono de alerta.
- **Respondidas por mail** y **Cerradas sin respuesta**: los chats sin responder que el vendedor cerró con **Contactado por mail** o con **Listo (no requiere respuesta)**. No cuentan como sin responder, pero se ven aparte para que no sea trabajo escondido. Los de mail cuentan como que pedían respuesta, sin tiempo de respuesta.
- **Requerían respuesta**, **Respondidas** y **Sin responder** incluyen los mails de clientes de los buzones asignados a cada vendedor (un buzón compartido cuenta para todos los que lo tienen). Un mail cerrado como **Listo** cuenta en **Cerradas sin respuesta**.
- **Respuesta WhatsApp** y **Respuesta mail**: la mediana de cuánto tardó en contestar, en minutos, por separado para WhatsApp y para mail. Nunca se mezclan.
  - En WhatsApp se mide desde el primer mensaje del cliente del día hasta la primera respuesta.
  - En mail, la espera empieza con el primer mail del cliente después de la última respuesta en ese hilo y termina con la siguiente respuesta, aunque pasen días en el medio. Cuenta para el día en que llegó el mail del cliente. Si el cliente escribe dos veces antes de que le contesten, es una sola espera.
  - Vale la respuesta desde cualquier buzón de la empresa en el mismo hilo. Si la respuesta salió sin las referencias del hilo (un mail nuevo, no un "Responder"), se toma igual si tiene el mismo asunto (sin Re:/RE:/Fwd:), va a la dirección del cliente y sale dentro de los 7 días.
  - En un buzón compartido, el tiempo del mail cuenta **solo para quien respondió desde Pricing**. Si se respondió por fuera de Pricing (webmail, Outlook), no se sabe quién fue: no cuenta para ningún vendedor, solo para el equipo.
- **Equipo (total)**: una fila por día, solo con todos los vendedores a la vista, con las llamadas de los vendedores (no incluye las del **Grupo Ventas (sin atribuir)**, que van en su propia fila) y la mediana de respuesta de WhatsApp y de mail de todo el equipo (cada conversación una vez). Al costado dice cuántos mails se respondieron por fuera de Pricing (**sin asignar**) y su mediana.
- Una columna por clase: **Contacto efectivo**, **Prospecto nuevo**, **Cotización**, **Seguimiento** e **Incidente**.
- **Nuevos clientes** y **Conversiones**, cuando están disponibles: los clientes cuya primera compra fue ese día en una factura del vendedor, y cuántos de ellos venían de un prospecto con seguimiento.

## Cómo se usa

1. Abrir **CRM → Actividad del equipo**. Abre en la semana actual, del lunes a hoy.
2. Cambiar **Desde** y **Hasta** para ver otro rango (hasta 93 días: el calendario no deja elegir más). No se pueden elegir días futuros. Mientras lee, dice **Cargando…**.
3. En **Vendedor** elegir uno para ver solo sus días, o **Todos**.
4. La tabla es de solo lectura: cada vendedor corrige su día desde **Mi día**.

Los sábados y domingos aparecen solo si el vendedor cargó algo ese día.
