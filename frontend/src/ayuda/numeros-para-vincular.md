# Números para vincular

Área: CRM
Ruta: CRM → Números para vincular
Permiso: Vincular chats de WhatsApp a clientes (whatsapp.vincular). Para editar la lista de números internos: Configurar números internos de WhatsApp (whatsapp.config); con este permiso solo, se ven únicamente las pestañas **Internos** y **Líneas**.

## Para qué sirve

Lista los números de los chats de WhatsApp que todavía no tienen cliente, para vincular cada uno con su cliente de GBP. Al vincular, el teléfono del chat queda como contacto del cliente en Pricing (nunca en GBP). Solo lee WhatsApp: no manda mensajes.

Cuando cada uno trabaja en Odoo a su nombre, para vincular hace falta tu clave de Odoo: si no tenés una activa, tocá **Activar mi clave** en el aviso y vinculá de nuevo.

## Cómo se usa

Arriba a la derecha está el buscador: filtra la pestaña por número o por nombre de WhatsApp.

Debajo hay cuatro pestañas, cada una con cuántos números tiene:

- **Pendientes**: los que nadie decidió todavía. La columna **Estado** marca **Volvió a escribir** cuando un chat descartado escribió de nuevo.
- **Prospectos**: gente que consulta pero todavía no es cliente. Cuando se dé de alta el cliente, vinculalo desde acá.
- **Descartados**: spam, número equivocado o una consulta suelta. Si más tarde resulta que es cliente, también se puede vincular desde acá.
- **Internos**: números nuestros (personal y áreas). También aparecen como **¿Interno?** los chats cuyo nombre en WhatsApp dice "Gauss", para que alguien confirme; nunca se marcan solos.

Cada fila muestra el número, el **Nombre en WhatsApp** (**Sin nombre** si la persona no guardó ninguno), la **Línea** de la empresa por la que escribió y la fecha del **Último mensaje**. Cada número aparece una sola vez en cada pestaña: si escribió a varias líneas, la fila muestra la del último mensaje en ese estado y cuántas líneas más (por ejemplo "Ventas Agus +2 líneas"). Un número está en cada pestaña donde esté alguno de sus chats: si en una línea ya está vinculado y en otra sigue pendiente, también aparece en Pendientes. **Vincular**, **Prospecto**, **Descartar** y **A pendientes** se aplican a sus chats de todas esas líneas; **Desvincular** solo a los vinculados al mismo cliente. Los chats familiares no aparecen acá ni se tocan, tampoco el tuyo si sos dueño de la línea: un familiar no se vincula ni cambia de estado. Los más recientes van primero; abajo se ve qué parte de la lista estás mirando (por ejemplo "1–50 de 120") y los botones **Anteriores** y **Siguientes**.

Para cada número:

1. Tocá **Vincular**. Se abre el buscador de clientes debajo de la fila: escribí DNI, CUIT (con o sin puntos y guiones), nombre, dirección o código (desde 2 letras). A la derecha aparecen hasta 10 clientes, con lo que coincide resaltado. Tocá **Elegir**.
   Arriba del buscador, **Puede ser este cliente** muestra los clientes que ya existen y coinciden con el teléfono del chat, o con un CUIT o DNI que la persona escribió ahí, y dice por cuál dato. Es solo una sugerencia: nada se vincula hasta que tocás **Elegir**. Si coinciden varios, aparecen todos. El CUIT y el DNI se miran solo en los chats que podés leer, en sus últimos 200 mensajes.
2. Arriba aparece un aviso con el cliente elegido. Si te equivocaste, tocá **Deshacer**: se desvinculan los chats que unió ese vínculo y cada uno vuelve al estado y la nota que tenía antes (por ejemplo, el de una línea a Prospectos y el de otra a Pendientes). Una línea vinculada antes queda como estaba. Si el vínculo había agregado el teléfono a los contactos del cliente, también se lo saca; si el cliente ya lo tenía de antes, lo deja.
3. O tocá **Prospecto** o **Descartar**. Desde Prospectos y Descartados, **A pendientes** lo devuelve.
4. Con el permiso de números internos, **Marcar como interno** suma el número a la lista de internos.

En la pestaña **Internos**, a la izquierda están los chats internos y los sugeridos (**¿Interno?**). Con el permiso de números internos, a la derecha está la **Lista de números internos**: agregá un teléfono con su característica (por ejemplo 11 2345-6789 o +54 9 11 2345-6789; si lo escribís con el 15, se guarda sin él) y su etiqueta (persona o área). Un chat es interno solo si su número es exactamente ese. Cambiá la etiqueta y tocá **Guardar**, o tocá **Quitar**. Al quitar un número, sus chats vuelven a su estado anterior.

En el **celular**, cada número es una tarjeta y las pestañas se deslizan de costado. **Vincular** abre una hoja desde abajo con el buscador de clientes; al pie de la hoja están **Es prospecto** y **Descartar** para cuando no es cliente.

Cada cambio queda auditado: quién, cuándo, estado anterior y nuevo.

También se vincula desde la ficha de un cliente: **Métricas**, canal **Por fuera**, vista **Clientes**, tocá el cliente y usá **Vincular un chat de WhatsApp**.

## Líneas

Con el permiso de configuración de WhatsApp (whatsapp.config) aparece la pestaña **Líneas**: cada línea de WhatsApp con su estado (**Activa** o **Inactiva**), su dueño y cuántos familiares tiene cargados.

- **Nombre de la línea**: el nombre que se ve en la Bandeja, en **Estado** y en el filtro de líneas. Escribí el nuevo y tocá **Guardar nombre** (o Enter). No puede quedar vacío y dos líneas no pueden llamarse igual; si ya existe, Pricing lo dice. El cambio queda en la auditoría.
- **Número de la línea**: el del celular que tiene que estar vinculado. Escribilo con código de área y tocá **Guardar número**; si no lo cargás, se pide al vincular el celular. El mismo número no puede estar en dos líneas, activas o no. Solo se guardan los chats del celular con ese número: si se vincula otro, no se lee nada de él. El número se puede cambiar, pero no dejar vacío. Si la línea cambia de número, cambialo acá **antes** de vincular el celular nuevo.
- **Dueño de la línea**: el vendedor dueño. Los chats que él marca como familiares solo los ve él. **Sin dueño (línea compartida)**: los familiares de esa línea no los ve nadie. Cambiar el dueño pregunta antes: los familiares que ya había quedan **heredados**, ocultos para todos (también para el nuevo dueño) hasta que el nuevo dueño revise cada uno en **Ver familiares**: **Adoptar** (desde ahí lo ve él) o **Liberar** (vuelve a ser un chat común). Si alguien se asigna la línea a sí mismo, no puede revisar los heredados: otra persona con este permiso tiene que asignársela.
- **Nueva línea**: sesión de WAHA, nombre, dueño y número. Se crea **inactiva**: no se lee nada hasta activarla.
- **Cargar familiares**: pegá los números personales del dueño, uno por renglón, con código de área (por ejemplo 11 5555-0101 o +54 9 11 5555-0101), y tocá **Cargar familiares**. Antes de cargar pregunta. Pricing dice cuántos se agregaron y cuántos ya estaban. Si alguno no se cargó, el aviso queda en amarillo y lista cada uno por sus últimos 4 dígitos con el motivo: **no es un número de teléfono**, **es un número interno, no puede ser familiar** (está en la lista de la pestaña **Internos**) o **su chat está vinculado a un cliente** (desvinculalo primero y volvé a cargarlo).
- **Ver familiares**: la lista muestra solo los últimos 4 dígitos (•••• 0101), quién los cargó y cuándo. Solo el dueño de la línea ve los números completos. El dueño quita los suyos y quien tiene este permiso puede **Quitar** cualquiera, también los heredados: el chat de ese número deja de estar oculto. **Quitar** y **Liberar** preguntan antes, porque quien lee la línea vuelve a ver ese chat (administradores y quien cubre al dueño por vacaciones). Si no se puede leer la lista, o la de posibles dueños, Pricing dice por qué.
- **Activar**: empieza a leer la línea. Si no tiene familiares cargados, pregunta antes (**Activar igual**). **Desactivar** pregunta antes y deja de leerla.

El orden para la línea de un vendedor: crearla con su dueño, cargar sus familiares, activarla y recién después vincular el celular (desde el aviso de la Bandeja o desde **Estado de WhatsApp**).

El dueño de una línea que no tiene el permiso de configuración no ve esta pestaña: marca y desmarca sus familiares desde cada chat en la Bandeja. Un número cargado que nunca tuvo chat solo se quita desde esta pestaña: lo quita el dueño, si tiene el permiso de configuración, o cualquiera que lo tenga.
