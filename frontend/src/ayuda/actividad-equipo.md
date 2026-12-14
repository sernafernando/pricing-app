# Actividad del equipo

Área: CRM
Ruta: CRM → Actividad del equipo
Permiso: Ver la actividad diaria del equipo (crm.ver_equipo).

## Para qué sirve

Muestra en una tabla lo que cada vendedor tiene en **Mi día**: una fila por vendedor y por día. Sirve para ver de un vistazo quién cargó su día, quién tiene chats sin responder y cuánto tarda cada uno en contestar.

Las columnas son:

- **Segmento**, **Reuniones / visitas** y **Emails**: lo que el vendedor cargó a mano. Si un día hábil no lo cargó, **Segmento** dice **Sin cargar** y las otras dos muestran **—**.
- **Llamadas** y **Conversaciones**: las llamadas de Anura de sus internos (si tiene varios, se suman) y sus chats de WhatsApp del día. Si su legajo no tiene un interno asignado, **Llamadas** dice **Sin interno**.
  Una llamada entrante que pasó por el grupo Ventas cuenta para la persona cuyo interno la atendió.
- **Grupo Ventas (sin atribuir)**: una fila aparte, solo con todos los vendedores a la vista, con las llamadas entrantes al grupo Ventas de las que Anura no dice qué interno las atendió (o que nadie atendió). Así no desaparecen.
- **Sin clasificar** y **Sin responder**: lo que le falta resolver ese día. Cuando hay alguno se marca con un ícono de alerta.
- **Respondidas por mail** y **Cerradas sin respuesta**: los chats sin responder que el vendedor cerró con **Contactado por mail** o con **Listo (no requiere respuesta)**. No cuentan como sin responder, pero se ven aparte para que no sea trabajo escondido. Los de mail cuentan como que pedían respuesta, sin tiempo de respuesta.
- **Requerían respuesta**, **Respondidas**, **Sin responder** y el tiempo de respuesta incluyen los mails de clientes de los buzones asignados a cada vendedor (un buzón compartido cuenta para todos los que lo tienen). Un mail cerrado como **Listo** cuenta en **Cerradas sin respuesta**.
- **Mediana de respuesta**: cuánto tardó en contestar el primer mensaje del cliente, en minutos.
- Una columna por clase: **Contacto efectivo**, **Prospecto nuevo**, **Cotización**, **Seguimiento** e **Incidente**.
- **Nuevos clientes** y **Conversiones**, cuando están disponibles: los clientes cuya primera compra fue ese día en una factura del vendedor, y cuántos de ellos venían de un prospecto con seguimiento.

## Cómo se usa

1. Abrir **CRM → Actividad del equipo**. Abre en la semana actual, del lunes a hoy.
2. Cambiar **Desde** y **Hasta** para ver otro rango (hasta 93 días: el calendario no deja elegir más). No se pueden elegir días futuros. Mientras lee, dice **Cargando…**.
3. En **Vendedor** elegir uno para ver solo sus días, o **Todos**.
4. La tabla es de solo lectura: cada vendedor corrige su día desde **Mi día**.

Los sábados y domingos aparecen solo si el vendedor cargó algo ese día.
