# Preparación

Área: Operaciones
Ruta: Operaciones → Preparación
Permiso: Pedile a un administrador acceso a Preparación (cada pestaña pide su propio permiso).

## Para qué sirve

Sirve para organizar la preparación de pedidos: ver los productos a preparar, imprimir pedidos pendientes, gestionar códigos postales, envíos Flex, checkeo de colecta y pistoleado. También permite marcar productos como pre-armados y banearlos de la vista de producción.

## Cómo se usa

Arriba dice **Envíos Pendientes** y, si tenés permiso, el botón **Corregir ^LH**. Debajo están las pestañas (según permisos): **Preparación**, **Pedidos Pendientes**, **Códigos Postales**, **Envíos Flex**, **Checkeo Colecta**, **Pistoleado** y **Etiquetas ML**.

En **Preparación** ves tarjetas con estadísticas (items distintos, unidades total, paquetes total y por tipo de envío), la última actualización y los filtros: **Vista Produccion**, vista lista/cards, tipo de envío y búsqueda. La tabla lista los productos con código, descripción, cantidad, paquetes, tipo de envío y acciones. Podés marcar un producto como pre-armado (**🔧 Pre-armar**) y, en vista producción y con permiso, banearlo (🚫).

Los botones **Actualizar** y **Sincronizar ERP** recargan los datos. **🚫 Banlist** abre la lista de productos baneados. **+ Pre-armado** agrega un pre-armado manual.

En **Pedidos Pendientes** cada pedido puede mostrar dos avisos:

- **En edición**: el pedido se está editando en GBP; las cantidades pueden estar duplicadas hasta que se guarde.
- **Revisar cantidades**: la suma de las líneas supera el total del pedido en GBP. Revisá el pedido en GBP antes de prepararlo.

Las pestañas **Envíos Flex**, **Pistoleado** y **Etiquetas ML** piden identificación del operador con PIN cuando están cargadas en **Config Operaciones → Tabs con PIN**.

Un envío cargado desde **CRM → Venta por fuera** aparece en **Envíos Flex** como cualquier otro y dice **Facturado** o **Sin facturar**. Si se anula la venta y el paquete no se pistoleó ni salió, desaparece de las listas y de los conteos. Si alguien pistolea igual esa etiqueta, la app avisa **Venta anulada** y no guarda nada: separá el paquete. Pasa lo mismo si ya habían pistoleado una parte de los bultos: el envío sigue en la lista, para ir a buscarlos, pero los que faltan no se pistolean.

Con las ventas de **MercadoLibre** pasa lo mismo: si la venta o el envío ya figuran cancelados y alguien pistolea la etiqueta para despacharla, **Pistoleado** avisa **Venta cancelada en Mercado Libre: el paquete no se despacha. Separalo** y no guarda nada. Ese paquete tampoco cuenta como pendiente de pistolear. En **Envíos Flex** se sigue viendo, con el estado **Cancelado**. Si un paquete tiene varias ventas y solo se canceló una, se pistolea igual, porque las otras tienen que llegar.

La lista de **Envíos Flex** se actualiza sola cuando cambian las etiquetas o llega un envío de MercadoLibre: como mucho una vez cada 5 segundos, aunque lleguen muchos cambios juntos. Si la pestaña del navegador está oculta, no se actualiza hasta que volvés a ella.

**Ventas canceladas:** un envío Flex de una venta cancelada, devuelta entera y sin entregar cuesta **$0**. Debajo del costo tiene el tilde **«Fueron hasta la casa del cliente: la logística lo cobra igual»**: con el tilde, el costo cuenta en la columna, en **Costo total**, en el Excel y en el Total Gauss de la venta. Viene puesto cuando MercadoLibre informa una visita, y lo podés cambiar. Al pasar el mouse por el texto se ve quién lo decidió y cuándo. Hace falta el mismo permiso que para editar el costo.

### En el celular

- Las pestañas y las tablas se corren de costado con el dedo; en las tablas queda fija la columna que nombra la fila.
- En **Preparación**, **Códigos Postales**, la **Banlist** y **Envíos Flex**, tocá una fila para verla completa, con sus botones. En **Pedidos Pendientes** tocar la fila sigue abriendo el detalle del pedido, y en **Checkeo Colecta**, sus productos.
- En **Envíos Flex**, tocar el **Costo** lo edita ahí mismo, sin abrir la fila. Si salís sin cambiar el número, no se guarda nada.
- El tilde de las ventas canceladas se toca ahí mismo, debajo del costo.
- Las ventanas (**Corregir ^LH**, **Banlist**, **+ Pre-armado**) entran en la pantalla con sus botones siempre a mano.

### Códigos Postales

Arriba se elige entre **Códigos postales** y **Zonas por logística**.

**Códigos postales** los muestra agrupados por cordón y, dentro de cada cordón, por barrio, con cuántos códigos y envíos tiene cada grupo. Tocá un grupo para abrirlo.

- Los que no tienen cordón están en **Sin asignar**, primeros en la lista. Los que no tienen barrio, en **Sin barrio**.
- El buscador encuentra un código postal o un barrio y lo muestra abierto.
- El barrio es el que informa MercadoLibre. Con el lápiz se corrige el de un código postal o el nombre de un barrio entero, también en sus códigos que nunca tuvieron un envío. Con el nombre de otro barrio del mismo cordón, quedan juntos. **Volver al nombre de Mercado Libre** deshace la corrección.
- Un barrio con códigos en dos cordones aparece en los dos.

**Zonas por logística** dice qué zonas hace cada logística: una fila por cordón, que se abre en sus barrios y códigos postales, y una columna por logística.

- Destildá lo que una logística no hace. Se guarda en el momento y se puede volver a tildar cuando quieras.
- Tildar o destildar un cordón vale para todos sus barrios. Una raya en la casilla quiere decir que hace solo una parte.
- Lo que nadie tocó lo hacen todas, también un código postal nuevo.
- **Deshacer** vuelve atrás el último cambio. **Historial** muestra quién cambió qué y cuándo.
- Un envío que ya tenía la logística asignada la conserva.
- Para cambiar la matriz hace falta el permiso de gestionar logísticas o el de configurar Envíos Flex. Sin él, se ve pero no se cambia.

### Etiquetas ML

Imprime las etiquetas de envío de MercadoLibre sin entrar al panel de ML, agrupadas para preparar más rápido.

- Muestra los envíos **Flex**, **Turbo** y **Colecta** que ML tiene listos para imprimir y que hay que despachar **hoy**. Los de Full no se imprimen desde acá.
- Cada envío muestra su día de despacho, el que da ML: **Despacho 16/12**. Los atrasados (de un día anterior que todavía no salieron) se siguen mostrando, en rojo y con **atrasado**. Los de un día posterior no se mezclan con los de hoy: están en **Ver etiquetas de mañana**.
- **Ver etiquetas de mañana (N)**, arriba de la lista, sirve para **adelantar**: muestra solo las que se despachan mañana, y N es cuántas quedan para imprimir de ese tipo de envío (**Todos**, **Flex**, **Turbo** o **Colecta**), sin contar los demás filtros. Si mañana no hay (domingo o feriado), muestra las del próximo día que tenga y el botón dice cuál: **Ver etiquetas del sábado 02/01**. **Ver las de hoy** vuelve a la lista de hoy.
- Los envíos que ya salieron no aparecen en la vista de mañana: no se cuentan ni se incluyen en el lote. Los que solo se imprimieron y todavía esperan el retiro siguen como **ya impresos**.
- En la vista de mañana los filtros, la búsqueda, la selección, **Reimprimir** y **Descargar** funcionan igual. Al imprimir, **¿Para cuándo?** ya viene con **Mañana** marcado (se puede cambiar).
- Un lote nunca mezcla las de hoy con las de mañana: sale solo lo del día que estás viendo, y el servidor también lo controla. Si un envío cambió de día mientras tanto, no se imprime y el aviso dice **No es de esta lista: se despacha el 29/12**.
- **ML todavía no la habilita** lista aparte, al final de la vista de mañana, los envíos cuya etiqueta Mercado Libre todavía no deja imprimir, con el día en que la habilita. No se pueden tildar ni imprimir.
- Arriba de la vista de mañana dice cuántas quedan para imprimir y cuántas **ya están impresas**, también las que se imprimieron en la página de Mercado Libre. Para verlas, tildá **Incluir ya impresos**. Si se perdió el papel de una de esas, **Reimprimir** se la vuelve a pedir a Mercado Libre; si Mercado Libre ya no la da, la pantalla lo dice.
- Si ML no mandó el día de despacho, el envío dice **Sin fecha de despacho**. Ningún **Imprimir lote** ni **Imprimir producto** lo incluye: para imprimirlo, tildalo y usá **Imprimir seleccionadas** o su botón de impresora. Si en un lote solo quedan envíos así, el botón se apaga y dice por qué.
- Están agrupados por tamaño (**Chico**, **Mediano**, **Grande** y **Sin medidas**) y, dentro de cada tamaño, por producto, con cuántos envíos y unidades hay. Los envíos con más de un producto van a **Varios productos**.
- El tamaño sale de las medidas de GBP del envío completo (volumen y peso de cada producto por su cantidad). Los cortes se cambian en **Config Operaciones → Tamaños de bulto**.
- Filtrá por **Todos / Flex / Turbo / Colecta** y por tamaño. **Incluir ya impresos** muestra también los que ya se imprimieron, para reimprimir.
- **Todos** sirve para ver, no para imprimir: con **Todos** elegido todos los botones de imprimir quedan apagados y dicen **Elegí Flex, Turbo o Colecta para imprimir**. Cada impresión sale de un solo tipo de envío; el servidor también rechaza una impresión sin tipo o con tipos mezclados.
- **Tipo de domicilio** filtra por **Comercial**, **Particular** o **Sin dato**, según lo que el comprador cargó en ML. Sirve para cualquier tipo de envío.
- Con **Flex** o **Turbo** elegido aparece **Zona**: **CABA**, **Cordón 1**, **Cordón 2**, **Cordón 3** o **Interior / sin zona**. Sale del código postal del comprador, con la misma tabla de **Códigos Postales** que usa Envíos Flex. Si el código postal no tiene cordón, va a **Interior / sin zona**. Colecta no tiene zona.
- Cada envío muestra su tipo de domicilio y, en Flex y Turbo, su zona.
- Filtrar no cambia cómo se agrupa: sigue siendo tamaño y producto. **Agrupar por zona** (solo con Flex o Turbo) y **Agrupar por tipo** suman ese nivel dentro de cada tamaño, cada uno con su **Imprimir lote**. Vienen apagados.
- **Imprimir lote** imprime todas las etiquetas de un tamaño (o de una zona o tipo, si los agrupaste); **Imprimir producto**, las de un producto. Abrí un producto con la flecha para elegir envíos sueltos y usá **Imprimir seleccionadas**, o el botón de impresora de cada envío.
- Una etiqueta ya impresa no se vuelve a imprimir sin querer: **Imprimir lote**, **Imprimir producto** e **Imprimir seleccionadas** dejan afuera las ya impresas (se pueden tildar, pero solo para descargarlas). Para volver a imprimirla, el envío tiene **Reimprimir**: pide confirmación, no pregunta **¿Para cuándo?** (sale con la fecha de su primera impresión, que el aviso muestra; si nunca se cargó, la pide) y queda en el historial como reimpresión. Si un lote ya estaba todo impreso, su botón se apaga. Si mientras tanto otro usuario (o un doble clic) ya la imprimió, el servidor no la repite y el aviso dice cuántas **ya estaban impresas: no se volvieron a imprimir**.
- De cada etiqueta de MercadoLibre impresa desde acá, con el botón de impresora de **Envíos Flex** o con **Reimprimir** de **Checkeo Colecta**, queda una **copia** guardada unos días (7 de entrada; se cambia en **Config Operaciones → Tamaños de bulto**). Volver a imprimirla la renueva. Sirve cuando se pierde un paquete ya despachado y MercadoLibre ya no da su etiqueta.
- **Descargar**, al lado de **Reimprimir**, baja la copia en un archivo `.zpl`. Para bajar varias en un solo archivo, tildalas y usá **Descargar seleccionadas**. Si alguna no tiene copia, el aviso dice **Sin copia guardada** y cuál es. Las de envíos cancelados no se descargan: el aviso dice cuáles quedaron afuera, y las demás bajan igual.
- **N° de envío** busca uno o varios envíos por su número (separados por coma, espacio o renglón). Es la forma de encontrar uno **ya despachado**, que no está en la lista: aparece mientras su copia siga guardada. La búsqueda no tiene en cuenta los demás filtros, salvo **Flex / Turbo / Colecta**.
- **Reimprimir** usa primero la copia guardada, sin pedirle la etiqueta a MercadoLibre, y el aviso lo dice: **Es la copia guardada**. Si no hay copia, se la pide a MercadoLibre. Si MercadoLibre tampoco la da, el aviso dice por qué. Un envío cancelado no se reimprime. En un lote mezclado salen primero las etiquetas que dio MercadoLibre y después las copias.
- El botón de impresora de cada envío en **Envíos Flex** y el botón **Reimprimir** de cada fila en **Checkeo Colecta** hacen lo mismo, de a una etiqueta. El de **Checkeo Colecta** aparece con el permiso de la pestaña **Etiquetas ML**. Las etiquetas de los envíos manuales salen como siempre.
- Antes de imprimir, la app le pregunta a MercadoLibre cómo está cada envío en ese momento. Si la etiqueta ya se imprimió desde MercadoLibre, no se vuelve a imprimir y el aviso dice **Ya impresa desde ML: para volver a imprimirla usá Reimprimir**. Si ML ya no tiene el envío listo para enviar (por ejemplo, lo canceló al dividir un paquete), tampoco se imprime: el aviso dice **El envío no está listo para imprimir**. Si ML no contesta a tiempo, esa etiqueta no se imprime y el aviso dice **No se pudo confirmar con ML si ya está impresa; reintentá**: volvé a imprimir en un rato o, si sabés que hace falta, usá **Reimprimir**.
- Si MercadoLibre está saturado o no contesta, la app reintenta sola unas veces, con esperas cortas, antes de avisar. El lote sale entero en una sola impresión. Si después de esos reintentos alguna etiqueta sigue sin salir, se imprimen las demás, el aviso dice cuáles fallaron y por qué, y aparece un único botón **Reintentar las que fallaron (N)** que imprime solo esas.
- La lista se corrige sola: lo impreso desde MercadoLibre y los envíos cancelados salen de pendientes en unos minutos, aunque nadie imprima desde acá.
- **Historial de impresiones** lista cada impresión: fecha y hora, quién, el modo (**Lote**, **Selección** o **Individual**), el tipo de envío, si fue reimpresión, los filtros y el preset que estaban puestos, y cuántas etiquetas. Filtrá por **Usuario** y por **Desde** / **Hasta** (al abrirlo muestra los últimos 7 días). **Ver** abre una impresión con sus envíos, cuáles se imprimieron y cuáles no.
- Si elegiste envíos sueltos, los botones **Imprimir lote** quedan apagados para no confundirse: imprimí la selección con **Imprimir seleccionadas** o destildá los envíos para volver a imprimir lotes.
- Cada impresión (menos una reimpresión que ya tiene fecha) pregunta antes **¿Para cuándo?**: **Hoy** (viene marcado; en la vista de mañana viene **Mañana**), **Mañana** o **Elegir fecha** (no deja elegir un día pasado). Es la fecha con la que se cargan las etiquetas, igual que al subirlas a mano: en **Envíos Flex** (Flex y Turbo) es su fecha de envío, y las de Colecta van a la colecta de ese día en **Checkeo Colecta** (la última pendiente, o una nueva). Una reimpresión no la cambia: el envío conserva la fecha de su primera impresión.
- **Precio ML** filtra por el precio de venta de MercadoLibre, con mínimo y máximo (los dos son opcionales). Es el total de los productos del envío (precio por cantidad, sumando todas las órdenes del paquete), sin el costo de envío. Cada envío muestra su precio; los que no tienen precio de ML dicen **sin precio** y se muestran igual con el filtro puesto.
- **Preset**: guarda todos los filtros juntos (tipo, tamaño, domicilio, zona, agrupar, ya impresos y el rango de precio) y, si querés, una **mensajería**. Los presets son compartidos: todos los ven y los aplican; solo quien tiene **Configurar operaciones envío** (`envios_flex.config`) los crea, cambia o borra. La mensajería se elige de la lista de logísticas de Envíos Flex, en **Mensajería del preset**.
- Con un preset que tiene mensajería, al imprimir esa mensajería se asigna a los envíos impresos en Envíos Flex, una vez que la etiqueta salió (impresa o descargada). Si alguno ya tenía otra mensajería, pregunta una vez cuántos cambiarían: **Cambiar a …** (pide el permiso **Asignar logística**, `envios_flex.asignar_logistica`) o **Mantener la actual**. Solo reciben la mensajería los envíos que ML imprimió en esa impresión, y hay que terminarla (imprimir o descargar) dentro de los 15 minutos. Cada asignación queda en el historial de logística del envío (quién, cuándo y la anterior). Los envíos que no están cargados en Envíos Flex (Colecta, o con la carga automática apagada) no reciben mensajería y el aviso lo dice.
- Si la mensajería elegida no hace alguna zona, arriba de la lista dice, por ejemplo, **12 envíos de zonas que ELITE no hace**. **Ver cuáles** muestra el número, la zona y los productos de cada uno. Quedan aparte: elegí otra mensajería, o tocá **Asignar igual** y vuelven a la lista, marcados, para imprimirlos y asignarlos con esa. Vale para Flex y Turbo; Colecta no tiene zonas. Reimprimir funciona siempre.
- Si Zebra Browser Print pide permiso o falla el envío, la impresión queda en un aviso con **Reintentar** y **Descargar .zpl**. Podés seguir imprimiendo otros lotes: cada uno queda con su propio aviso.
- Se imprime directo en la Zebra con **Zebra Browser Print**, el mismo programa que usa MercadoLibre para imprimir. Arriba de la lista dice qué impresora se usa; si la PC tiene varias, elegila ahí y queda guardada en esa PC.
- La primera vez, Browser Print pregunta si deja usar la impresora a Pricing: aceptá el aviso en la PC y tocá **Reintentar**. Si falla el envío a la impresora, **Reintentar** o **Descargar .zpl**: la etiqueta nunca se pierde.
- Si la PC no tiene Browser Print, la etiqueta se descarga como archivo, como antes, y aparece **Cómo instalar Zebra Browser Print** con los pasos para una PC nueva.
- Imprimir respeta los filtros: solo salen las etiquetas que estás viendo.
- Al imprimir, ML marca esos envíos como impresos y salen de la lista.
- Si está prendido **Al imprimir, cargar automáticamente** (Config Operaciones), las etiquetas Flex quedan cargadas en **Envíos Flex** y las de Colecta en un lote de **Checkeo Colecta**, igual que subiendo el archivo. Reimprimir no las duplica. Para cargarlas hace falta el permiso de subir etiquetas: sin él se imprimen y el aviso lo dice.

## Filtros y columnas

Preparación: tipo de envío y búsqueda por código/descripción. Vista lista o cards. Vista producción filtra EAN con guion y notebooks/PC armada.

Columnas: Producto, Cantidad, Paquetes, Tipo Envío, Acciones.

## Botones y acciones

- **Actualizar**: recarga.
- **Sincronizar ERP**: sincroniza con el ERP.
- **Pedidos Pendientes → Sync ERP**: trae de GBP los pedidos de los últimos 7 días. Si otra sincronización los está escribiendo, espera hasta 25 segundos y, si no terminó, avisa **Ya se están sincronizando los pedidos. Probá de nuevo en un minuto.** Si algo no se pudo traer, también lo dice.
- **🚫 Banlist**: gestiona productos baneados.
- **+ Pre-armado**: agrega un pre-armado manual.
- **🔧 Pre-armar**: marca unidades pre-armadas.
- **🚫**: banea de la vista de producción (con motivo).
- **Envíos Flex → Asignar** (logística, con etiquetas seleccionadas): si alguna ya tiene otra logística, pregunta antes: **Sobrescribir todas** o **Solo las sin logística** (cambia las vacías y las que están en «A designar», y dice cuántas salteó).
- **Envíos Flex → Deshacer último cambio** (con etiquetas seleccionadas): cada una vuelve a la logística que tenía antes de su último cambio; al final dice cuántas volvieron y por qué no volvieron las demás.
- **Envíos Flex → Generar PDF**: abre un menú para elegir la **Mensajería** y el **Domicilio** (**Comercial** viene marcado, también **Particular** o **Sin dato**). **Generar** pide a MercadoLibre, en un solo PDF, las etiquetas Flex de las fechas de la pantalla con esa mensajería y ese domicilio, y muestra cuántas **Generadas**, cuántas **Ya tenían PDF** (no se vuelven a pedir) y cuántas **Fallaron** (ML no las devolvió; se vuelven a pedir la próxima vez). **Descargar PDF** baja el archivo; las que ya tenían PDF muestran abajo el botón del PDF donde están (**PDF del** fecha y hora). Imprimir o subir un ZIP ya no guarda PDF solo.
- **Envíos Flex → Masivas**: lista las últimas asignaciones masivas de logística (quién, cuándo, a qué logística, cuántas etiquetas) y **Deshacer** revierte una entera.

## Preguntas frecuentes

**¿Por qué no veo todas las pestañas?**
Cada pestaña pide un permiso propio.

**¿Por qué un envío aparece en «Sin medidas»?**
Alguno de sus productos no tiene peso o volumen cargado en GBP. Completalo en GBP y en el próximo sync se clasifica solo.

**¿Qué pide PIN?**
Las pestañas Envíos Flex y Pistoleado piden que el operador se identifique con PIN.

**Un pedido mostraba el doble de unidades (por ejemplo 4 + 4 en vez de 4), ¿por qué?**
Cuando un pedido se vuelve a grabar en GBP, GBP crea las líneas de nuevo. Antes la app mostraba las líneas viejas junto a las nuevas. Ahora, cuando GBP devuelve el pedido, las líneas que ya no están en GBP (reemplazadas al regrabar o quitadas al editar) quedan marcadas (no se borran) y no se muestran ni se suman.

**¿Por qué me pregunta si asigno igual un envío a una logística?**
Porque esa logística tiene apagada la zona del envío en **Códigos Postales**. No lo impide: la app dice qué zona es y vos elegís. **Asignar igual** se la asigna, y el historial guarda quién lo hizo. Si no, elegí otra logística. Pregunta al asignar en **Envíos Flex**, al cargar un envío a mano o desde una venta y al pistolear, una vez por envío; si al pistolear tocás **No asignar**, el envío no se asigna ni se pistolea y el registro lo dice. Al asignar varios juntos, los demás se asignan y esos quedan tildados, con **Asignar igual** arriba. Si el envío va por un transporte, cuenta la zona del transporte. Un envío que ya tenía esa logística la conserva, y uno sin código postal o con uno que no está cargado nunca se pregunta.

**Asigné una logística masiva por error, ¿cómo la vuelvo atrás?**
En Envíos Flex, **Masivas**, buscá la asignación y hacé clic en **Deshacer**. Las etiquetas que alguien cambió después de esa asignación no se tocan: se informan aparte. Necesitás el mismo permiso que para asignar logística.
