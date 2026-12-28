# Estado de WhatsApp

Área: Gestión
Ruta: Gestión → Estado de WhatsApp
Permiso: Configurar WhatsApp (whatsapp.config).

## Para qué sirve

Muestra cómo está cada línea de WhatsApp: si está activa, si WAHA la tiene conectada, si el webhook mandó avisos en la última media hora y cada cuánto la revisa Pricing. Sirve para confirmar que el webhook de WAHA quedó bien configurado. Lo único que se hace desde acá es volver a vincular el celular de una línea.

## Cómo se usa

1. Abrí **Gestión → Estado de WhatsApp**.
2. Mirá la fila de la línea:
   - **WAHA** en **Conectada** quiere decir que la sesión anda. **Falta escanear el QR**, **Detenida** o **Con error** quieren decir que no.
   - **Cómo se lee** en **Webhook: lee cada 30 min** quiere decir que el webhook está mandando avisos: los mensajes llegan al instante y Pricing igual revisa la línea cada 30 minutos por las dudas.
   - **Sin webhook: lee cada 5 min** quiere decir que en los últimos 30 minutos no llegó ningún aviso del webhook (no está configurado o se cortó): Pricing revisa la línea cada 5 minutos.
   - **No se lee**: la línea está apagada.
3. Si el celular de una línea se desvinculó, tocá **Vincular celular** en su fila y escaneá el código (ver la ayuda de **WhatsApp**). Si dice **Falta cargar su número**, cargalo antes en **Números para vincular → Líneas**. **El celular conectado tiene otro número** quiere decir que Pricing no guarda ningún chat de ese celular: desvinculalo desde el propio celular y vinculá el correcto.
4. Tocá **Actualizar** para volver a leer el estado.

## Columnas

Línea (nombre y sesión de WAHA), Activa, Vendedor (o **Línea compartida**), WAHA, Cómo se lee, Webhook (**Llegó en los últimos 30 min** o **Nada en los últimos 30 min**; la hora exacta no se muestra), Última revisión y Último mensaje guardado. Las horas son de Buenos Aires; **Nunca** quiere decir que todavía no pasó.

## Preguntas frecuentes

**Configuré el webhook y sigue diciendo "Sin webhook". ¿Qué hago?**
Mandá un mensaje a esa línea desde un celular y tocá **Actualizar**. Si **Webhook** sigue en **Nada en los últimos 30 min**, revisá en WAHA la URL y la clave del webhook de esa sesión.

**WAHA dice "WAHA no respondió". ¿Se pierden mensajes?**
No. Cuando WAHA vuelve, Pricing trae los mensajes que falten en la próxima revisión.
