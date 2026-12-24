# Proveedores

Área: Administración
Ruta: Administración → Proveedores
Permiso: Pedile a un administrador acceso a Proveedores (administracion.ver_proveedores).

## Para qué sirve

Gestiona los proveedores de la empresa y sincroniza la lista desde el ERP.

## Cómo se usa

Arriba dice **Proveedores** con un buscador y un botón **Sync ERP** (que actualiza la lista desde el ERP). La tabla lista los proveedores con sus datos; se puede buscar por nombre.

El botón **Sync ERP** lanza el sync y muestra el progreso; la pantalla espera hasta 90 segundos la confirmación. Al terminar se actualiza la lista.

## En el celular

- La ventana de **Nuevo** y la de editar muestran un campo debajo del otro.

## Filtros y columnas

En las marcas que le compramos a un proveedor no aparecen las marcas sin ningún producto en stock, salvo que estén en **Admin → Marcas sin stock**.

Filtro: búsqueda por nombre, solo activos.

Columnas: datos del proveedor (razón social, CUIT, etc.).

## Botones y acciones

- **Sync ERP**: actualiza proveedores desde el ERP.

### Datos fiscales (AFIP)

Con el permiso **Consultar AFIP** (administracion.consultar_afip), el botón **Consultar AFIP** del detalle trae de ARCA los datos del CUIT (Padrón A13) y la condición ante IVA (Constancia de Inscripción).

- La condición IVA ya guardada no se reemplaza. Si ARCA informa otra, aparece el aviso "ARCA informa …; se mantiene la condición guardada (…)".
- Si ARCA no permite saber la condición (la constancia tiene errores, la clave no está activa o el servicio no responde), se muestra "Condición IVA desconocida" con el motivo. Si ARCA responde con la clave activa y sin ningún impuesto ni monotributo, la condición es "Consumidor Final (ARCA: sin impuestos activos)".

### Mails

Con el permiso **Ver mail** (mail.ver), el detalle del proveedor muestra los mails vinculados a él en tus buzones. Tocá uno para abrirlo en **CRM → Mail**.

## Preguntas frecuentes

**¿De dónde salen los proveedores?**
Se sincronizan desde el ERP.

**¿Cuánto tarda la sincronización?**
La pantalla espera hasta 90 segundos la confirmación; si no llega, el sync puede seguir en el servidor y conviene actualizar la página más tarde.
