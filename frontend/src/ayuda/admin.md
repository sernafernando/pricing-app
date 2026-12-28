# Admin

Área: Gestión
Ruta: Gestión → Admin
Permiso: Pedile a un administrador acceso al panel de administración (admin.ver_panel).

## Para qué sirve

Panel de administración con pestañas: General, Empresas, Comisiones, Subcategorías, Constantes Pricing, Tiendas Oficiales, Marcas sin stock, Borrado Clásica, Usuarios (permisos), Roles, Mail (solo con el permiso para administrar buzones) y Usuarios GBP (solo con el permiso para cargar los usuarios de GBP de los vendedores).

## Cómo se usa

Arriba están las pestañas **General**, **Empresas**, **Comisiones**, **Subcategorías**, **Constantes Pricing**, **Tiendas Oficiales**, **Marcas sin stock**, **Borrado Clásica**, **Usuarios**, **Roles**, **Mail** si tenés el permiso **Administrar buzones de mail** (mail.administrar), y **Usuarios GBP** si tenés el permiso **Usuarios de GBP por vendedor** (gbp.ws_vendedores, solo administradores).

En **General** se puede sincronizar todo (tipo de cambio, productos ERP, etc.) y hay limpieza masiva de rebate/web transferencia (con confirmación por palabra). En las demás pestañas se gestionan empresas, comisiones, subcategorías, constantes de pricing, tiendas oficiales, permisos de usuarios y roles.

### Constantes Pricing: Costo D

En **Constantes Pricing**, además de Varios y las comisiones, está **Costo D (%)**: el recargo que se suma al Precio Costo en las ventas por fuera y de Tienda Nube (Costo D = Precio Costo × (1 + Costo D %)). También es el % de todos los precios de **Tienda**, en lugar de Varios y con las mismas fórmulas: Gremio y Sugerido = costo SI × (1 + Costo D %) × (1 + markup), y en Web Transf. es el % que se descuenta del precio sin IVA. Al cambiar el Costo D vigente, los precios Web Transf. guardados se recalculan solos en unos minutos. Varios sigue en los precios de Mercado Libre. Funciona como las demás constantes: **+ Nueva Versión (Futuro)** carga un valor nuevo desde una fecha y la versión que regía ese día termina ese mismo día (ese día ya usa el valor nuevo). Cada venta usa el % vigente a la fecha de su comprobante. Arranca en 6,5% (el 1,065 de siempre).

**Fecha pasada.** La fecha puede ser pasada (por ejemplo, si el % cambió hace meses):

- Si la fecha es anterior a otra versión, **solo cambia el Costo D**: el formulario muestra únicamente el **Costo D (%)**, y los demás valores (Varios, tiers, comisiones) quedan como estaban en la versión que regía ese día. Para cambiar Varios o los tiers, cargá aparte una versión nueva con la fecha de hoy.
- Si hay versiones después de esa fecha, la pantalla pregunta si el Costo D nuevo se aplica también a ellas, y muestra cómo queda cada período con cada respuesta:
  - **Aplicar también a las posteriores**: todas las versiones siguientes pasan a tener ese Costo D.
  - **Solo hasta la próxima versión**: la nueva rige hasta que empieza la siguiente, y las siguientes quedan como estaban.

**Qué se recalcula.** Al guardar un % distinto (una versión nueva, **Editar Valores Actuales** o eliminar una versión), se recalcula lo que ya estaba guardado para esas fechas:

- el costo, la ganancia y el markup de las ventas por fuera de GBP y de Tienda Nube (un costo cargado a mano no se toca);
- el sell in / sell out de esas ventas;
- el consumo de los grupos de offsets con un % sobre el costo.

Métricas y Operaciones por Fuera lo muestran al instante; el costo de las ventas guardadas se va actualizando en unos minutos.

### Usuarios: notificaciones que recibe

Al elegir un usuario, debajo de sus permisos aparece **Notificaciones que recibe**: cada tipo de notificación con **Recibe** / **No recibe**. Silenciar un tipo hace que dejen de crearse esas notificaciones para ese usuario y marca como leídas las que tenía sin leer; activarlo lo suma aunque su rol no lo reciba. Solo se ve con el permiso **Gestionar notificaciones de cualquier usuario** (notificaciones.gestionar). Cada usuario ve sus propias preferencias en **Notificaciones → Preferencias** y solo las cambia con **Gestionar mis notificaciones** (notificaciones.gestionar_propias).

### Permisos propios de cada módulo

Estos módulos tienen un permiso propio. Se lo podés sacar a un rol o a un usuario como a cualquier otro permiso:

- **Mis pendientes**: `pendientes.ver`
- **Calendario**: `calendario.ver`. También controla el ícono del calendario en la barra de arriba.
- **Cumpleaños**: `cumpleanos.ver`. También controla el globo de cumpleaños de la barra de arriba.
- **ML Ads**: `ml_ads.ver`. Además sigue pidiendo **Ver ganancia** de Métricas ML, porque muestra montos.
- **Novedades**: `novedades.ver`
- **Ayuda**: `ayuda.ver`
- **Notificaciones**: `notificaciones.ver`. Controla la campana, los avisos emergentes y lo que se lee de la página **Notificaciones**.

Sin el permiso, el módulo no aparece en el menú y su dirección no abre. Los eventos de Odoo en la ficha de un cliente o de un legajo no dependen de **Calendario**: siguen pidiendo el permiso de esa ficha.

### Usuarios: vendedor de GBP

Al elegir un usuario aparece **Vendedor de GBP**: qué vendedor de GBP es esa persona. Escribí parte del nombre en **Buscar vendedor...** y elegilo en la lista; se guarda al momento. **Sin vendedor** lo quita. Se ofrecen los vendedores habilitados de la empresa, nunca uno genérico (**Vendedor ML**, **Vendedor Web**, **VENDEDOR TN**). En la lista de usuarios se ve el vendedor de cada uno y el buscador también lo encuentra por ese nombre. Sus clientes son los que ve en **Mis clientes** (Métricas → Por fuera → Clientes). Solo se ve con el permiso **Vincular usuarios con vendedores de GBP** (usuarios.vincular_vendedor). Nunca se escribe en GBP y cada cambio queda auditado (quién, cuándo, vendedor anterior y nuevo).

### Marcas sin stock

Una marca sin ningún producto en stock no aparece en los filtros ni en los selectores de marca de ninguna pantalla. Sus productos, ventas e historial se siguen viendo; solo deja de ofrecerse como opción. Si un filtro guardado o un link ya la tiene elegida, el filtro sigue funcionando y la marca se ve tildada.

En esta pestaña está la lista de marcas que se siguen mostrando aunque se queden sin stock:

- **Agregar una marca**: escribí parte del nombre; la búsqueda incluye todas las marcas, también las ocultas, y cada una dice si hoy tiene stock (**con stock** / **sin stock**). Tocá **Agregar**.
- La tabla muestra cada marca de la lista, si hoy tiene stock, quién la agregó y cuándo. El tacho la quita: si no tiene stock, se vuelve a ocultar.

En **Métricas ML**, **Métricas** y **Ventas ML** una marca sin stock también se muestra si vendió en el período y con los filtros que estás viendo.

Una marca oculta por falta de stock puede seguir teniendo un PM asignado: **Gestión PMs** no la muestra y no la deja editar hasta que la agregues a esta lista o vuelva a tener stock. En **Markups Tienda** una marca sin stock que ya tiene un markup configurado se sigue mostrando.

Se necesita el permiso **Administrar marcas sin stock visibles** (admin.marcas_visibles).

### Borrado Clásica

Todos los días a las 06:30, después de la foto de stock de las 06:00, el sistema borra solo el precio Clásica (con sus cuotas y el de Web Transferencia) de cada producto que cumpla **una** de estas condiciones:

- lleva **N días sin stock** (ERP + Full), o
- todas sus publicaciones de Mercado Libre (las vinculadas y las que el ERP tiene publicadas, sin contar las cerradas) llevan **N1 días pausadas**, aunque tenga stock, y nadie guardó el precio Clásica después de que se pausó la última, o
- el precio Clásica **no varió en N2 días** (90 por defecto): la fecha es el último cambio de precio que figura en el historial del producto. Si el historial no tiene ningún cambio de precio, se cuenta desde que se cargó el precio (la última vez que se guardó). También cuenta como cambio cuando se movió el precio que paga el comprador en la publicación de la que sale el precio Clásica (la activa más barata), lo haya movido una persona o una promoción: al entrar, al cambiar o al terminar. Vale la fecha más reciente. Estar en una promoción sin que el precio se mueva no renueva los días. Con N2 = 0 esta condición no se usa.

Antes de borrar, el mismo proceso pone en cada producto el precio Clásica de su **publicación Clásica activa más barata** (ver la ayuda de **Productos**). El borrado cuenta como una decisión manual: el precio no vuelve a ponerse solo hasta que esa publicación cambie de precio o de estado.

En esta pestaña se definen los valores globales: **Días sin stock (N)**, **Días con todas las publicaciones pausadas (N1)**, **Días sin variación de precio (N2, 0 = no borrar)** y qué hace el borrado:

- **Solo borrar el precio**.
- **Borrar y poner precio con markup promedio (últimas 10 operaciones en Clásica)**: borra el precio y pone el precio Clásica (y las cuotas) con el promedio simple del markup de las últimas 10 ventas no canceladas del producto en publicaciones **Clásica** de Mercado Libre (las de Premium no cuentan). Si tuvo menos de 10, usa las que haya. Si no tuvo ninguna venta en Clásica, usa el **markup de seguridad**, y así lo dicen la etiqueta (**Seg.**), su detalle y la lista de borrados.
- **Borrar y poner precio con markup de seguridad**: borra el precio y pone el precio Clásica (y las cuotas) con el **Markup de seguridad (%)** que se define acá.

El **Markup de seguridad (%)** siempre se puede editar, aunque la acción global sea otra, porque un producto puede elegir la acción de seguridad. El precio que pone el borrado se marca en Productos y Tienda con una etiqueta junto al precio Clásica: **Prom.** (markup promedio) o **Seg.** (markup de seguridad); el precio normal no lleva etiqueta. Cualquier cambio posterior del precio (a mano o por otra vía) la saca. Cada producto puede tener sus propios valores (botón **Borrado automático Clásica y restaurar**, en el panel del producto de **Publicaciones ML**, pestaña **Precios**, y en el de **Tienda**, pestaña **Acciones**); un campo vacío usa el valor global. Los valores globales solo los guarda un administrador.

Si un día de la ventana no tiene foto de stock (por ejemplo, porque falló el proceso), ese producto no se borra por stock ese día. Las publicaciones cuentan como pausadas desde su último cambio de estado registrado; si no tienen ninguno, desde que el sistema las vio por primera vez.

**Precio puesto después de la pausa**: si una persona guarda el precio Clásica (en Productos o Tienda, con una acción masiva, desde la IA o con **Restaurar**) cuando todas las publicaciones ya estaban pausadas, el precio no se borra por la pausa mientras sigan pausadas. No importa si después una promoción o la publicación más barata cambiaron ese precio solas; un cambio automático por sí solo no cuenta. Vale la fecha y la hora, y con varias publicaciones cuenta la última que se pausó. Si alguna se reactiva y se vuelve a pausar, la cuenta empieza de nuevo: hay que volver a guardar el precio. Las condiciones de stock y de N2 días sin variación se siguen aplicando igual.

Abajo está **Precios Clásica borrados**: cada borrado (automático o el manual de poner 0 en Clásica) con su motivo, el precio y el markup que tenía y el markup aplicado. El buscador de arriba encuentra por **código o EAN, nombre o marca** en toda la lista, no solo en la página que se ve, y al lado dice cuántos borrados hay; acepta los mismos atajos que la búsqueda de productos (por ejemplo **marca:tp-link** o **notebook\***). Con **Solo sin restaurar** destildado busca también entre los ya restaurados. Desde el panel de un producto, **Ver borrados** abre esta lista con todos los de ese producto (si tenés acceso a Administración). **Restaurar** vuelve a poner los precios como estaban, y solo sirve si el producto **ya no cumple ninguna** de las dos primeras condiciones (tiene stock y sus publicaciones no llevan N1 días todas pausadas). Si todavía cumple alguna, el botón aparece deshabilitado y al lado dice por qué. Tampoco se puede restaurar si el producto ya tiene precios nuevos cargados después del borrado (Clásica, cuotas o Web Transferencia; el precio que puso el propio borrado con el markup sí se reemplaza) o si hay un borrado más reciente del mismo producto. Los días se cuentan siempre sobre las últimas fotos de stock: si después de restaurar el producto vuelve a cumplir una condición, el próximo borrado diario lo vuelve a borrar.

### Mail

Acá se cargan los buzones de mail de la empresa (Ferozo) y se elige quién ve cada uno.

- **Nuevo buzón**: completá dirección, nombre, servidor IMAP, servidor SMTP, usuario y contraseña. IMAP usa el puerto 993 (SSL) y SMTP el 465 (SSL) o el 587 (STARTTLS).
- La contraseña se guarda cifrada y no se vuelve a mostrar nunca. En la tabla solo dice **Contraseña cargada**.
- **Cargar varios**: pegá las filas copiadas de la planilla, con el encabezado (columnas **Cuenta**, **Mail** y **PW**, en cualquier orden; las demás columnas se ignoran), o subí un CSV. Tocá **Revisar**: cada fila dice si se crea o por qué no (mail inválido, ya existe, repetido en la lista, falta la contraseña o el dominio no está en **Dominios**). Después tocá **Crear**: se crean las que estaban bien, cada una con los servidores de su dominio, la dirección como usuario y la contraseña cifrada, sin asignar a nadie. Si una fila falla, las demás se crean igual. Hasta 500 filas por vez. No prueba la conexión: usá **Probar** en cada buzón.
- **Editar** (lápiz): dejá la contraseña vacía para no cambiarla. Si cambiás el servidor, el puerto o el usuario, tenés que volver a cargar la contraseña.
- **Probar** (enchufe): entra al buzón por IMAP y SMTP y avisa si anduvo. Si falla, el punto del estado se pone rojo y el error queda en la tabla. También busca la carpeta de enviados.
- **Asignar** (personas): se abre un panel a la derecha, con la dirección del buzón arriba. Marcá los usuarios y los roles que lo ven y tocá **Guardar asignaciones**.

Se necesita el permiso **Administrar buzones de mail** (mail.administrar).

### Usuarios GBP

GBP le pone a cada cliente nuevo el vendedor del usuario de GBP que lo crea. Por eso **Nuevo cliente** (en **Clientes**) entra a GBP con el usuario del vendedor elegido, y cada vendedor necesita el suyo cargado acá.

- **Nuevo usuario**: elegí el **Vendedor**, escribí el **Usuario de GBP** y la **Contraseña de GBP**. En la lista de vendedores no aparecen los que ya tienen usuario: hay uno por vendedor.
- La contraseña se guarda cifrada y no se vuelve a mostrar nunca. En la tabla solo dice **Contraseña cargada**.
- **Editar** (lápiz): la contraseña aparece como **Cargada**; tocá **Cambiar** para escribir una nueva. Si cambiás el usuario, tenés que volver a cargar la contraseña. Destildá **Activo** para que no se puedan crear clientes con ese vendedor.
- **Probar conexión** (enchufe): entra a GBP con ese usuario, sin cambiar nada, y avisa si anduvo. Si falla, el punto del estado se pone rojo y el error queda en la tabla.
- Cada alta y cada cambio queda en la auditoría (quién y cuándo), sin la contraseña.
- **Para → Canal Tienda Nube**: el usuario de GBP con el que Pricing crea los pedidos de Tienda Nube (ver **Vinculaciones TN → Pedidos → Envío a GBP**). Hay uno solo, y se elige el **Vendedor de los pedidos**; puede ser un vendedor que ya tiene su propio usuario.

Se necesita el permiso **Usuarios de GBP por vendedor** (gbp.ws_vendedores), que solo tienen los administradores.

## En el celular

- Las pestañas y las tablas se deslizan de costado; el nombre de cada fila queda fijo. Tocá una fila para verla completa, con sus botones.
- En **Comisiones**, **Nueva Versión** entra entera en la pantalla: **Cancelar**, **Guardar** y la X quedan siempre a la vista.

## Filtros y columnas

Varían por pestaña.

## Botones y acciones

- **Sincronizar todo**: sincroniza tipo de cambio y productos ERP.
- Limpieza masiva de rebate/web transferencia (con confirmación por palabra).
- CRUD de empresas, comisiones, subcategorías, constantes, tiendas, usuarios y roles.
- **Marcas sin stock**: agregar o quitar marcas de la lista de marcas que se muestran aunque no tengan stock.
- **Mail**: cargar buzones, probar la conexión y asignarlos a usuarios y roles.
- **Usuarios GBP**: cargar el usuario de GBP de cada vendedor, cambiar su contraseña, activarlo o desactivarlo y probar la conexión.

## Preguntas frecuentes

**¿Quién puede acceder al panel?**
Quien tenga el permiso admin.ver_panel.

**¿Por qué no aparece una marca en un filtro?**
Porque ninguno de sus productos tiene stock. Agregala en **Admin → Marcas sin stock** para que se siga mostrando.

**¿Qué es la limpieza masiva?**
Borra todos los rebates o web transferencias (con confirmación por palabra).

## Grupos de comisión

En **Subcategorías**, **Nuevo Grupo** pide el nombre y la **comisión %** (clásica, lista 4). Esa comisión se carga en todas las versiones de comisiones, también en las anteriores, así las ventas pasadas de las subcategorías que muevas al grupo nuevo siguen calculándose bien. Si el nombre ya existe, avisa y no crea nada.

Para cambiar el nombre de un grupo, tocá el lápiz al lado del nombre, escribí el nuevo y confirmá. No puede quedar vacío ni repetir el de otro grupo.

En **Gestión de Comisiones**, **Nueva Versión** y la edición de la versión actual muestran todos los grupos, también los nuevos. Un grupo que todavía no tiene comisión aparece vacío, y la versión no se guarda hasta que lo completes. Si un grupo no tiene comisión en las versiones anteriores, arriba aparece **Grupos sin comisión en versiones anteriores**: cargá su % y tocá **Completar versiones anteriores**. Las versiones que ya tenían su comisión no cambian.
