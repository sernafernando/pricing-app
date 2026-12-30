# Clientes

Área: CRM
Ruta: CRM → Clientes
Permiso: Pedile a un administrador acceso a Clientes.

## Para qué sirve

Sirve para buscar y consultar los clientes de la empresa, dar de alta clientes nuevos, ver sus datos completos, editar la información de contacto y la dirección, y exportar el listado a una planilla de Excel.

Algunos botones dependen de permisos: **Nuevo cliente** aparece solo con el permiso para crear clientes (clientes.crear, que tienen vendedores y administración), **Ver ranking** solo con el de las métricas de ventas por fuera, y **Editar** en el detalle solo con el de editar datos de clientes (clientes.editar). El resto de las acciones las ve todo el que tiene acceso.

## Cómo se usa

Al entrar ves el título **Clientes** y, si hay resultados, un contador con el total de clientes.

1. Buscá por nombre, CUIT o DNI (con o sin puntos, guiones o espacios; un DNI también encuentra el CUIT que lo contiene), dirección, email, ciudad o número de cliente en el buscador Buscar por nombre, CUIT/DNI, dirección, email, ciudad o N° cliente.... El **Exportar** a Excel usa la misma búsqueda.
2. Afiná con los filtros de **Provincia**, Cond. Fiscal, **Sucursal** y **Vendedor**.
3. Si necesitás más opciones, abrí **Avanzados**.
4. Hacé clic sobre el nombre de un cliente para abrir su ficha completa.
5. Para descargar el listado, usá **Exportar**.

Mientras carga, la tabla dice Cargando clientes.... Si algo falla, aparece **Error al cargar clientes** con una cruz para cerrar el aviso.

## Filtros y columnas

En la barra principal tenés el buscador y los selectores **Provincia**, Cond. Fiscal, **Sucursal** y **Vendedor**. El botón **Avanzados** abre un panel con:

- Casilla **Solo activos** (viene tildada).
- **MercadoLibre**: **Con ML** o **Sin ML**.
- **Email**: **Con Email** o **Sin Email**.
- **Teléfono**: **Con Tel** o **Sin Tel**.
- **ID desde:** con el campo **Min**.
- **ID hasta:** con el campo **Max**.

Cuando hay filtros aplicados, el botón dice **Avanzados \*** y aparecen etiquetas con cada filtro activo. Podés quitar uno con la cruz de su etiqueta o limpiar todo con **Limpiar**.

La tabla muestra las columnas **ID**, **Nombre**, **CUIT/DNI**, **Email**, **Teléfono**, **Ciudad**, **Provincia**, Cond. Fiscal, **Vendedor**, **ML** y **Estado**.

- En **Nombre** podés hacer clic para ver el detalle (el cursor lo indica con **Click para ver detalle**).
- En **ML** aparece una marca **ML** cuando el cliente tiene cuenta de MercadoLibre; si pasás el mouse por encima ves su usuario.
- En **Estado** dice **Activo** o **Inactivo**.

Si no hay coincidencias, la tabla muestra **No se encontraron clientes**.

Abajo está la paginación: a la izquierda ves el rango y el total (por ejemplo, **1–50 de 120**), en el medio los botones de primera página, anterior, siguiente y última, y a la derecha **Por página:** con las opciones **25**, **50**, **100** y **200**. Si no hay resultados, dice **Sin resultados**.

En el **celular**, corré la tabla de costado para ver las demás columnas: el **Nombre** queda siempre a la vista. Tocá el nombre para abrir la ficha del cliente.

## Botones y acciones

### Crear en Odoo

En el detalle de un cliente, con el permiso de calendario y tareas de Odoo, arriba aparece **Crear en Odoo**. Crea una **tarea** o un **evento** en Odoo ya atado a ese cliente, con el título «Seguir a …» y un enlace en la descripción que vuelve a esta ficha. En una tarea se elige el **Proyecto** (y, si hace falta, **Vence**), y queda asignada a vos. En un evento se eligen **Inicio** y **Fin**, y con **Los invitados pueden editar** (apagado de entrada) los invitados que sumes después en Odoo también pueden cambiarlo.

### Nuevo cliente

Con el permiso para crear clientes, arriba a la derecha aparece **Nuevo cliente**. Abre la ventana **Nuevo cliente**:

1. Primero el documento: elegí el **Tipo de documento** (DNI, CUIT o CUIL), escribí el **Número de documento** (con o sin puntos o guiones) y tocá **Buscar**.
2. Si ese documento ya tiene cliente, aparece con su número, su nombre y **Ver ficha**: no se puede crear otro con el mismo documento. Para buscar otro documento cambiá el número y tocá **Buscar** de nuevo.
3. Si no existe, se completa el resto. **Nombre**, **Condición fiscal** y **Vendedor** son obligatorios; con DNI la condición fiscal viene en **Consumidor Final**. **Teléfono** y **Email** son opcionales. Para buscar otro documento tocá **Cambiar documento**: se borra lo que ARCA completó para el anterior y queda lo que escribiste a mano.
   - Con DNI, la ventana busca la persona en ARCA (padrón A13) y completa **Nombre**, **Calle y número**, **Localidad**, **Código postal** y **Provincia** que estén vacíos. Si el DNI tiene varios CUIT/CUIL, aparecen para que elijas cuál es. Si ARCA no tiene datos o no responde, lo avisa y se cargan a mano. Revisá los datos antes de crear.
   - Con CUIT o CUIL también se buscan el nombre y la dirección en ARCA. La condición fiscal la elegís vos.
   - Con DNI nunca se consulta la condición fiscal en ARCA: queda en **Consumidor Final**, que siempre es válida para cualquier comprador. Si hace falta otra, se cambia a mano.
4. Tildá **Para envío** si el cliente es para un envío: ahí **Calle y número**, **Localidad**, **Código postal** y **Provincia** son obligatorios. Si no es para envío, la dirección es opcional.
5. Tocá **Crear cliente**. Se crea primero en GBP, que da el número de cliente, y después en Odoo con el mismo número. Al terminar se ve el número nuevo y **Ver ficha**, que abre su ficha; el listado se actualiza solo.

- **Vendedor**: es el vendedor real del cliente y queda guardado en Pricing. En GBP el cliente nuevo queda con el vendedor «Pricing»; el vendedor correcto va en el pedido. Si tenés un vendedor asignado y no tenés el permiso para asignar vendedor (clientes.asignar_vendedor), aparece el tuyo y no se puede cambiar. Si no tenés vendedor asignado, o tenés ese permiso, elegís cualquiera de la lista; si tenés uno asignado, viene elegido el tuyo.
- Si GBP rechaza el alta, no se crea nada y se ve el motivo.
- Si Odoo no respondió, el cliente queda creado igual y se avisa que Odoo se completa automáticamente en unos minutos, con el mismo número.
- **Largo de los datos**: **Calle y número** hasta 500 caracteres, **Localidad** hasta 255, **Teléfono** hasta 100 y **Código postal** hasta 20. Si alguno se pasa, la ventana avisa cuál y no se crea nada.
- Si no se pudo confirmar el alta en GBP, o GBP creó el cliente pero no se pudo guardar en Pricing, la ventana lo avisa. No lo cargues de nuevo: se completa solo en unos minutos. Mientras tanto, al buscar ese documento se ve el aviso de alta sin confirmar.
- **Revisar en GBP** (en ese aviso) consulta GBP en el momento, sin crear nada:
  - Si GBP tiene clientes con ese documento, tocá **Vincular N° …** en el que corresponde: queda en Pricing con ese número.
  - Si GBP responde que no tiene ninguno, tocá **Liberar documento** para poder darlo de alta otra vez. Recién se puede a los 30 minutos del alta, porque antes GBP puede estar creándolo.
  - Si GBP ya le había dado número al cliente, el documento no se libera aunque GBP no lo muestre: la ventana dice el número y se sigue reintentando.
  - Si GBP no responde bien, no se cambia nada: probá más tarde.
  - Queda registrado quién vinculó o liberó.
- Cuando cada uno trabaja en Odoo a su nombre, para crear un cliente hace falta tu clave de Odoo. Si no tenés una activa, la ventana lo dice al abrirla: tocá **Activar mi clave** y seguí. Si te falta el permiso Calendario y tareas de Odoo, que es el que da la clave, pedíselo a un administrador. Mientras tanto podés buscar un documento.
- Mientras la creación de clientes no esté habilitada, la ventana lo avisa y **Crear cliente** queda apagado; igual podés buscar un documento.

### Ver ranking

Con el permiso para ver las métricas de ventas por fuera, arriba a la derecha aparece **Ver ranking**: abre **Reportes → Métricas**, canal **Por fuera**, en la vista **Clientes**, el ranking de los clientes que más compran, con sus filtros de período, vendedor y marca. Ahí, con el botón **Marca** de arriba de la tabla, el ranking muestra qué clientes más compran una o varias marcas.

### Exportar

El botón **Exportar** abre la ventana **Exportar Clientes**. Ahí se explica: Seleccioná los campos a incluir. Se exportarán N clientes con los filtros aplicados. Podés usar **Seleccionar todos** o **Deseleccionar todos**, y tildar los campos que quieras incluir.

- **Cancelar** cierra la ventana.
- **Exportar XLSX** descarga la planilla. Mientras trabaja dice Exportando... y queda deshabilitado si no hay ningún campo tildado.
- Si falla, aparece **Error al exportar clientes**.

### Ver y editar un cliente

Al hacer clic en el nombre se abre la ficha **Cliente #N** con estas secciones:

- **Datos Principales**: ID Cliente, Nombre Comercial, Razón Social, CUIT/DNI, Email y Estado.
- **Contacto**: Teléfono y Celular.
- **Dirección**: Dirección, Ciudad, Código Postal y Provincia.
- **Información Fiscal y Comercial**: Condición Fiscal, Sucursal y **Vendedor del cliente**: el asignado en Pricing (si tiene uno) junto al de GBP. Los clientes creados desde Pricing figuran en GBP con el vendedor «Pricing»: acá se ve el real. Con el permiso **Asignar o cambiar el vendedor de clientes** se cambia el de cualquier cliente; el vendedor del cliente también puede pasárselo a otro. Cada cambio queda auditado y nunca se escribe en GBP. Si un cliente creado acá con DNI como **Consumidor Final** quedó en GBP con otra condición, vale la nuestra y un aviso dice cuál tiene GBP: hay que corregirla en GBP. Si después la cambian allá, o le ponen un CUIT en lugar del DNI, vale la de GBP. El listado, su filtro y la exportación muestran la de GBP.
- **MercadoLibre**: ID ML y Usuario ML, solo si el cliente tiene cuenta vinculada.
- **Auditoría**: Fecha de Alta y Última Actualización. Si GBP reemplazó un dato que habían corregido acá, también muestra el valor corregido, el que entró, quién lo corrigió y cuándo.

Arriba de las secciones, con el permiso para ver los chats de WhatsApp, aparece **Chats de WhatsApp** si el cliente tiene algún chat que podés leer: abre en **CRM → WhatsApp** su chat más reciente, con el panel del cliente al lado.

Con el permiso para editar datos de clientes (clientes.editar, que tiene todo el que ya veía Clientes), el botón **Editar** habilita para modificar **Nombre Comercial**, **Email**, **Teléfono**, **Celular**, **Dirección**, **Ciudad** y **Código Postal**. Mientras editás aparecen **Guardar** y **Cancelar**. Al guardar bien muestra **Cliente actualizado correctamente**; si falla, **Error al actualizar cliente**. Para salir de la ficha usá **Cerrar** o la cruz de arriba.

Cuando cada uno trabaja en Odoo a su nombre, para cambiar los datos de un cliente hace falta tu clave de Odoo:

- Vale para editar la ficha y para agregar o quitar un teléfono o un email, también al vincular un chat, una llamada o un mail. Si no tenés una clave activa, no se guarda nada y aparece el aviso: tocá **Activar mi clave** y volvé a guardar. En la ficha, lo que escribiste sigue ahí.
- El cambio queda enseguida en Pricing y pasa solo a Odoo, a tu nombre. Mientras no pasó, la ficha dice **Falta pasar a Odoo**, qué dato es y quién lo hizo.
- Si el contacto del cliente tiene un usuario de Odoo, pasa todo menos el email: la ficha lo dice, y lo cambia un administrador en Odoo. Con ese email se recupera la contraseña de la cuenta.
- Si esa persona se quedó sin su clave o su permiso de Odoo, el cambio espera. Pasa solo cuando los tenga, o lo pasa otra persona con **Pasarlo a mi nombre**: en Odoo queda a nombre de quien toca el botón. Hace falta el permiso para editar datos de clientes o, si lo que falta es el cliente nuevo entero, el de crear clientes.

Los clientes nuevos y los cambios hechos en GBP entran solos, también los de la noche. Un dato que corregiste acá se mantiene mientras GBP conserve el que tenía en ese momento: si después lo cambian en GBP, entra el nuevo. Cada dato va por separado: corregir el email no frena los cambios de teléfono.

### Mails

Con el permiso **Ver mail** (mail.ver), la ficha del cliente muestra los mails vinculados a él en tus buzones. Tocá uno para abrirlo en **CRM → Mail**.

## Preguntas frecuentes

**¿El cambio se guarda apenas escribo?**
No. Primero tenés que entrar en **Editar**, modificar los campos y después usar **Guardar**.

**¿Qué pasa si cancelo la edición?**
Se descartan los cambios y los campos vuelven a los valores que tenía el cliente.

**¿La exportación incluye todos los clientes o solo los que veo?**
Incluye los clientes que coinciden con la búsqueda y los filtros que tengas aplicados en ese momento.

**¿Cómo veo también los clientes inactivos?**
Por defecto está tildado **Solo activos**. Destildalo en el panel **Avanzados** para que aparezcan también los inactivos.

**¿Qué significa que el botón diga Avanzados \*?**
Que tenés al menos un filtro avanzado aplicado.
