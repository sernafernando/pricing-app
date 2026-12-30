# Compras

Área: Administración
Ruta: Administración → Compras
Permiso: Cualquiera de los permisos de Compras abre la página; cada pestaña pide el suyo (administracion.ver_ordenes_compra, administracion.ver_cuentas_corrientes, deposito.recibir_mercaderia, tesoreria.gestionar_cheques, administracion.eliminar_compras_basura).

## Para qué sirve

Gestiona las compras y pagos a proveedores: pedidos, órdenes de pago, notas de crédito, cuentas corrientes, reconciliación, catálogo, depósito, cheques, match de OC y papelera.

## Cómo se usa

Arriba dice **Compras**. Las pestañas (según permisos) son: **Pedidos**, **Órdenes de Pago**, **Notas de Crédito**, **CC Proveedores**, **Reconciliación**, **Catálogo SD**, **Depósito**, **Cheques**, **OC Match** y **Papelera**.

Cada pestaña carga su propio contenido. La pestaña activa se puede cambiar por la URL (?tab=...).

### En el celular

- Cada tabla se corre de costado con el dedo dentro de su recuadro; la primera columna queda fija.
- En **Pedidos**, **Órdenes de Pago**, **Cheques** y las demás listas, tocá una fila para verla completa, con todas sus columnas y sus botones.
- En **Depósito** los datos y botones de cada pedido (**Docs**, **Coordinar retiro** y los demás) ocupan varias líneas, y las solapas de arriba se corren de costado.

## Filtros y columnas

Varían por pestaña.

En **Pedidos** y **Depósito** podés filtrar por número de pedido, **Nº OC** (poh_id, campo aparte), **Producto / EAN** en líneas de la OC vinculada, **Nº factura** (contains sobre la factura del pedido y documentos vinculados; si una factura está en varios pedidos, aparecen todos), y **Creado por** (selector de usuarios que ya crearon pedidos). El número de pedido y el de OC no se mezclan: un `503` en OC no trae el pedido `P-…-00503`.

En **Órdenes de Pago** también hay **Nº factura** (contains): busca OPs cuyos ítems o pedidos vinculados mencionen ese número, y se combina con estado, empresa, proveedor y fechas.

En **Pedidos**, la columna **Estado** es el eje de **pago** (`pagado_en` / saldo): un pedido controlado y saldado muestra **Pagado** (o **Parcial**); **Proceso** sigue mostrando la logística (p. ej. **Controlado**). En **Órdenes de Pago**, la columna **Pedidos** muestra los `P-…` desde que se crea la OP; hasta imputar el pago aparecen atenuados con la leyenda **sin imputar**.

## Botones y acciones

Varían por pestaña.

### Adjuntos

En el detalle de un pedido, una orden de pago o una nota de crédito local podés adjuntar archivos PDF, JPG, PNG, WebP, Word o Excel de hasta **15 MB por archivo**.

## Preguntas frecuentes

**¿Por qué no veo todas las pestañas?**
Cada pestaña pide un permiso propio.

**¿Se puede abrir una pestaña específica por link?**
Sí, usando ?tab= en la URL (por ejemplo ?tab=ordenes-pago).

**¿Qué hace Actualizar OC?**
En el detalle del pedido, **Actualizar OC** vuelve a traer del ERP el contenido de las órdenes de compra ya vinculadas (ítems, cantidades, precios y flag de procesado en GBP). En pedidos `controlado` o `con_faltantes` requiere el permiso **Actualizar OC controlada** (`administracion.actualizar_oc_controlada`, de entrada solo ADMIN); sin él, el botón queda bloqueado. Solo se escriben las líneas que cambiaron en GBP: una línea sin cambios conserva su control tal cual. Si en GBP **suben** una cantidad, las unidades de más quedan pendientes y un pedido controlado vuelve a recepción para que Depósito las reciba; el control ya hecho nunca se baja. Si **bajan** una cantidad, se toma la nueva; si queda por debajo de lo ya recibido (ingresos del control, recepción parcial guardada en Depósito o confirmado en GBP), el exceso queda como **sobrante** de la línea y el saldo no queda negativo. Las líneas borradas en GBP sin nada recibido se **quitan**; si tenían recepción, quedan en 0 y todo lo recibido es sobrante. Las líneas nuevas se **agregan**. El sync automático de compras aplica la misma regla para las cantidades, pero **no ve las líneas borradas en GBP**: si reemplazaron un ítem por otro, la línea vieja sigue figurando hasta que alguien toca **Actualizar OC**, que es lo que la limpia. Los sobrantes se ven en el detalle de la OC (columna **Sobrante**) y en Depósito; Depósito no puede borrarlos ni modificarlos, solo quien tiene el permiso nuevo (**Corregir** / **Quitar**). Un sobrante nunca puede quedar por debajo del exceso real (lo recibido menos lo que pide la OC), para que el saldo no quede negativo, ni superar lo recibido. Subirlo declara unidades recibidas como sobrante: vuelven a quedar pendientes y un pedido controlado vuelve a recepción. **Quitar** solo se puede cuando ya no hay exceso, por ejemplo si GBP volvió a subir la cantidad. Cada corrección recalcula el estado del pedido: si el sobrante vuelve al exceso real y no queda nada pendiente, el pedido vuelve a `controlado`. Al terminar, el aviso resume qué cambió en cada OC y cada cambio, incluidos los sobrantes, queda en el historial del pedido (quién, cuándo, línea, antes y después). El **saldo pendiente** de cada línea baja a 0 cuando GBP marcó la línea como procesada (`pod_isprocessed`), aunque `pod_confirmedqty` siga en 0 — eso es el proceso administrativo del ERP, distinto del control de depósito en Pricing. En Depósito, **Revertir control** (permiso `deposito.recibir_mercaderia`) vuelve el pedido a `recibido` y borra las tandas de control para recontrolar.

**¿Cómo se controla una compra con productos que llevan serie?**
Mientras la carga de series está encendida (ver **Seriar productos**), al abrir la compra en Depósito pistoleás el EAN de una caja y te lleva a su línea; ponés cuántas llegaron y **Guardar y seguir después** lo deja guardado. **Seriar 6** o **Faltan 4 de 6** guarda lo contado y abre la carga de series de esa compra. La compra queda **Controlada** sola cuando están todas las unidades y todas sus series; hasta entonces sigue en *Sin controlar*. **Marcar con faltantes** se puede usar aunque falten series: esas unidades no se venden hasta tenerlas. **Deshacer el control y sacar las series** saca todas las series de la compra juntas y deja la compra sin controlar; lo puede hacer un administrador, o quien tenga ese permiso.

**¿Se pueden registrar retiros/recepciones parciales en Depósito?**
Sí, en pedidos **con OC** todavía en *Por recibir* / *Por retirar* (chip de Proceso en Pedidos, según `requiere_envio`). Por cada línea cargás cuánto se retiró/recibió y confirmás con **Guardar este retiro** / **Guardar esta recepción** (no cierra el pedido). Con parciales guardados, el chip de Proceso en Pedidos y el badge de Depósito pasan a verde **Recibiendo** / **Retirando**. Cuando el acumulado cubre el total, Guardar se deshabilita y hay que pulsar **Marcar pedido como recibido/retirado completo** para pasar a *Sin controlar*. **Deshacer recibido/retiro** vuelve al eje por recibir/retirar y borra ese progreso.

**¿Se puede vincular más de una factura ERP a un pedido?**
Sí. En el detalle del pedido, **Facturas del ERP** lista cada factura vinculada con su **número de factura** (y el id interno GBP como dato secundario), permite **Desvincular** una por una y **Vincular otra**. La misma factura también puede quedar documentada en varios pedidos; el sell-in de líneas solo se arma cuando esa factura queda ligada a un solo pedido.

**¿Se puede cambiar la fecha de pago estimada después de aprobar?**
Sí. En **Ver detalle**, con permiso de gestionar órdenes de compra, **Editar** en Fecha pago estimada (también en borrador / pagado parcial / pagado). Órdenes de pago usa esa fecha para priorizar vencimientos; sirve si el pago se difiere de común acuerdo o si el originador no la cargó.

**¿Qué es “Pendiente vínculo ERP”?**
Cuando marcás **Cargada en ERP**, tras la ventana de arrepentimiento el sistema refresca el espejo de facturas y trata de vincular por número. Acepta formas equivalentes (p. ej. `0047-00289132` en la constancia y `00289132` en el ERP). Si no hay una CT única (todavía no llegó al espejo, o el número es ambiguo), la constancia queda pendiente. Filtralo en Pedidos → Estado → **Pendiente vínculo ERP**, o usá el badge en el detalle para abrir **Vincular** a mano; al vincular la CT correcta el badge se limpia aunque el formato del número no sea idéntico.

**¿Por qué no me deja pagar un pedido?**
Porque está **cancelado**: no se le puede imputar plata, ni desde una orden de pago que ya estaba cargada, ni moviendo una imputación. Si se corrigió, editá la orden de pago y elegí el pedido nuevo. Si alguien lo cancela o lo corrige justo mientras lo pagás, se hace una cosa por vez: la segunda persona ve el motivo y no se mueve plata.

**¿Por qué me dice que la orden de pago “ya está distribuida”?**
Porque **Distribuir automáticamente** ya repartió todo su importe: un segundo clic no reparte nada, y tampoco se puede pagar así, para que la misma plata no quede imputada dos veces. Para pagarla, **cancelala** (libera lo que se había distribuido, en los pedidos y a cuenta) y cargá una nueva. Solo se distribuye una orden de pago **pendiente**.

**¿Qué pedidos se pueden eliminar definitivamente?**
Con el permiso **administracion.eliminar_compras_basura**, los que están en borrador, y los cancelados una vez cumplido el período de retención, si nunca se aprobaron ni tienen imputaciones o movimientos en la cuenta corriente del proveedor. Sus lecturas de **OC Match** se borran con el pedido, también si hay una en curso. Si tiene sell in, se anula al eliminarlo, salvo que ya esté cobrado o compartido con otro pedido vigente: en ese caso no se puede eliminar. Tampoco se puede eliminar un pedido con etiqueta de retiro, mercadería recibida o parciales cargados en **Depósito**, ni una orden de pago anulada que generó dinero a cuenta o tiene cheques asociados: en esos casos no aparece el botón y, si el dato se cargó mientras tanto, el mensaje dice cuál es el motivo.

**¿Por qué el botón Cerrar del detalle del pedido queda siempre a la vista?**
En **Ver detalle**, el contenido largo (líneas, facturas, OC) hace scroll adentro del modal; la barra de acciones con **Cerrar** queda fija abajo del diálogo para no tener que bajar hasta el final.
