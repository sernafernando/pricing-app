# Admin

Área: Gestión
Ruta: Gestión → Admin
Permiso: Pedile a un administrador acceso al panel de administración (admin.ver_panel).

## Para qué sirve

Panel de administración con pestañas: General, Empresas, Comisiones, Subcategorías, Constantes Pricing, Tiendas Oficiales, Marcas sin stock, Usuarios (permisos) y Roles.

## Cómo se usa

Arriba hay nueve pestañas: **General**, **Empresas**, **Comisiones**, **Subcategorías**, **Constantes Pricing**, **Tiendas Oficiales**, **Marcas sin stock**, **Usuarios** y **Roles**.

En **General** se puede sincronizar todo (tipo de cambio, productos ERP, etc.) y hay limpieza masiva de rebate/web transferencia (con confirmación por palabra). En las demás pestañas se gestionan empresas, comisiones, subcategorías, constantes de pricing, tiendas oficiales, permisos de usuarios y roles.

### Constantes Pricing: Costo D

En **Constantes Pricing**, además de Varios y las comisiones, está **Costo D (%)**: el recargo que se suma al Precio Costo en las ventas por fuera y de Tienda Nube (Costo D = Precio Costo × (1 + Costo D %)). Funciona como las demás constantes: **+ Nueva Versión (Futuro)** carga un valor nuevo desde una fecha y la versión anterior termina ese mismo día (ese día ya usa el valor nuevo). Cada venta usa el % vigente a la fecha de su comprobante: las ventas anteriores a esa fecha no cambian. La fecha puede ser pasada (por ejemplo, si el % cambió hace meses).

Al guardar un % distinto (una versión nueva, **Editar Valores Actuales** o eliminar una versión), se recalcula solo lo que ya estaba guardado para esas fechas: el costo, la ganancia y el markup de las ventas por fuera de GBP y de Tienda Nube, y el sell in / sell out de esas ventas. Métricas y Operaciones por Fuera lo muestran al instante; lo recalculado se va actualizando en unos minutos. El consumo de los **offsets** no se recalcula solo: si un offset tiene ventas de esas fechas, pedile a sistemas que lo recalcule. Arranca en 6,5% (el 1,065 de siempre).

### Usuarios: notificaciones que recibe

Al elegir un usuario, debajo de sus permisos aparece **Notificaciones que recibe**: cada tipo de notificación con **Recibe** / **No recibe**. Silenciar un tipo hace que dejen de crearse esas notificaciones para ese usuario y marca como leídas las que tenía sin leer; activarlo lo suma aunque su rol no lo reciba. Solo se ve con el permiso **Gestionar notificaciones de cualquier usuario** (notificaciones.gestionar). Cada usuario ve sus propias preferencias en **Notificaciones → Preferencias** y solo las cambia con **Gestionar mis notificaciones** (notificaciones.gestionar_propias).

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

## Filtros y columnas

Varían por pestaña.

## Botones y acciones

- **Sincronizar todo**: sincroniza tipo de cambio y productos ERP.
- Limpieza masiva de rebate/web transferencia (con confirmación por palabra).
- CRUD de empresas, comisiones, subcategorías, constantes, tiendas, usuarios y roles.
- **Marcas sin stock**: agregar o quitar marcas de la lista de marcas que se muestran aunque no tengan stock.

## Preguntas frecuentes

**¿Quién puede acceder al panel?**
Quien tenga el permiso admin.ver_panel.

**¿Por qué no aparece una marca en un filtro?**
Porque ninguno de sus productos tiene stock. Agregala en **Admin → Marcas sin stock** para que se siga mostrando.

**¿Qué es la limpieza masiva?**
Borra todos los rebates o web transferencias (con confirmación por palabra).
