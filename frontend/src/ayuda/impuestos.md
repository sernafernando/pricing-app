# Impuestos

Área: Administración
Ruta: Administración → Impuestos
Permiso: Pedile a un administrador acceso a Proveedores (administracion.ver_proveedores).

## Para qué sirve

Gestiona los impuestos (IVA, retenciones, percepciones, otros) con sus alícuotas y configuración AFIP. En la pestaña **Padrón ARCA** compara la condición de IVA guardada de clientes y proveedores con la que informa ARCA.

## Cómo se usa

Arriba dice **Impuestos**. Los impuestos se agrupan por tipo en tablas con nombre, jurisdicción, alícuota, no inscripto, convenio ML, mínimos y a qué aplica. El filtro **Tipo** permite filtrar por IVA/Retención/Percepción/Otro. El filtro **Solo activos** muestra u oculta los inactivos.

Si tenés permiso de gestión de proveedores, podés crear, editar y deshabilitar/habilitar impuestos.

### Pestaña Padrón ARCA

- **Consultar ARCA automáticamente**: viene apagado. Encendido, entre la 1 y las 6 de la mañana consulta en ARCA a los clientes con ventas y a los proveedores con compras recientes. También consulta al abrir la ficha de un cliente si el dato está vencido.
- **Volver a consultar cada (días)**: cuánto vale una respuesta de ARCA antes de pedirla de nuevo (30 por defecto). También la usa la corrección de clientes de los pedidos de Tienda Nube, aunque la consulta automática esté apagada.
- **Con movimiento en los últimos (días)**: qué clientes y proveedores entran en la consulta de la noche (90 por defecto).
- Debajo se ve cuántos CUIT tuvieron movimiento, cuántos están al día, en cuántos ARCA no respondió y cuándo fue la última respuesta.
- **Diferencias con ARCA**: clientes y proveedores cuya condición de IVA guardada no coincide con la de ARCA. Desde acá no se cambia ninguna condición. **Marcar revisada** la pasa a **Revisadas**; vuelve sola a **Pendientes** si cambia la condición guardada o la de ARCA. Si las dos pasan a coincidir, sale de la lista.

Los clientes de la lista los ven quienes tienen acceso a Clientes. Encender la consulta, cambiar los días y marcar diferencias necesita el permiso **Gestionar el padrón de ARCA**.

## En el celular

- Las tablas de impuestos y la de **Padrón ARCA** se deslizan de costado con el nombre fijo. Tocá una fila para verla completa, con sus botones.
- **Nuevo** muestra un campo debajo del otro.

## Filtros y columnas

Filtros: tipo, solo activos.

Columnas: Nombre, Jurisdicción, Alícuota, No Inscr., Conv. ML, Mínimos, Aplica a y Acciones.

En **Padrón ARCA**: filtros por estado (Pendientes, Revisadas) y por tipo (Clientes, Proveedores). Columnas: Tipo, Nombre, CUIT, Condición guardada, Según ARCA, Detectada, Revisada por (en Revisadas) y Acciones.

## Botones y acciones

- **Nuevo**: crea un impuesto (si tenés permiso).
- **Editar**: modifica un impuesto.
- **Deshabilitar/Habilitar**: oculta o muestra un impuesto.

- **Marcar revisada / Volver a pendientes**: mueve una diferencia de ARCA entre las dos listas (si tenés permiso).

## Preguntas frecuentes

**¿Qué pasa si ARCA no responde?**
Nada se frena y se conserva el último dato. La consulta se reintenta más tarde.

**¿Qué tipos de impuesto hay?**
IVA, Retención, Percepción y Otro.

**¿Qué significa "aplica a"?**
Indica si el impuesto aplica a compras, ventas o ambos.
