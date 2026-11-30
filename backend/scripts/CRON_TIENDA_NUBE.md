# Sincronización de Tienda Nube

El catálogo de Tienda Nube (productos, variantes, precios, publicado, vínculo con el ERP por SKU, nombre y
descripción) lo sincroniza el handler del worker `tienda_nube.sync`
(`backend/app/workers/handlers/tienda_nube_sync.py`), cada 15 minutos de 6 a 21 h. Ya no hay línea de cron ni script.

- Lógica compartida con `POST /api/tienda-nube/sync`: `backend/app/services/tienda_nube_sync_shared.py`
  (`sincronizar_catalogo`).
- Los vínculos producto ↔ Tienda Nube hechos a mano (`producto_tn_vinculos`) se aplican al final de cada pasada:
  siempre ganan sobre el match por SKU.
- Estado y último resultado: tabla `worker_job_state`, fila `tienda_nube.sync`.
- Para correrlo ya: `POST /api/tienda-nube/sync` (permiso `admin.gestionar_tn_publicacion`).

## Órdenes de Tienda Nube (directo de la API, sin ERP)

Las órdenes de Tienda Nube las trae el handler del worker `tienda_nube.orders`
(`backend/app/workers/handlers/tienda_nube_orders.py`) desde `GET /v1/{store}/orders`, cada 10 minutos, todo el día.
No hay línea de cron y no se lee ninguna tabla del ERP/GBP.

- Tablas: `tn_orders` (una fila por orden, con medio de pago, cuotas, cupones, envío, cliente y el JSON completo en
  `raw`), `tn_order_items` (líneas, con el producto nuestro en `item_id`), `tn_order_fulfillments` (envíos) y
  `tn_order_events` (historial: una fila por cada cambio).
- Primera corrida con `tn_orders` vacía: trae toda la historia de la tienda (backfill). Después pide solo lo que TN
  cambió desde el último `updated_at` guardado menos 15 minutos.
- Un fetch parcial o fallido no guarda nada; el próximo intervalo reintenta la misma ventana.
- Producto de cada línea: la variante en `tienda_nube_productos` (que ya incluye los vínculos manuales), si no el SKU
  contra `productos_erp.codigo` (exacto, sin o con un 0 adelante). Una vez asignado, no cambia.
- Estado y último resultado: tabla `worker_job_state`, fila `tienda_nube.orders`.
- Modo sombra: ninguna pantalla lee estas tablas todavía.
- Cliente de cada orden (después de guardar las órdenes, en la misma corrida): se vincula con nuestro cliente
  (`tb_customer`, la tabla de clientes que sincronizamos de GBP) en `tn_orders.cliente_id`, con
  `cliente_match_source` y `cliente_match_confidence`. Orden: documento (1,00), CUIT ↔ DNI (0,90), email (0,80),
  teléfono (0,60). Si un dato apunta a varios clientes queda `ambiguo`, sin vincular. Un vínculo nunca se pisa; las
  órdenes sin vincular se reintentan una vez por día.
- `tb_customer` no se escribe nunca. El email, teléfono o dirección que TN trae y nuestro cliente tiene vacío se
  guarda en `cliente_datos_tn`, con la orden y la fecha.
- Los emails de TN se guardan sin espacios y en minúsculas. El documento se busca por el índice de
  `tb_customer.cust_taxnumber` en los formatos que guarda GBP (solo dígitos, CUIT con guiones, DNI con puntos o ceros a
  la izquierda); email y teléfono se buscan solo para las órdenes que no encontró ningún documento.
- Reporte para administradores (solo conteos, sin datos del cliente): `GET /api/tienda-nube/ordenes/clientes-reporte`,
  con órdenes por método, sin procesar, clientes vinculados y cuántos de ellos GBP marca inactivos.
- Un documento de puros ceros no cuenta como documento: esa orden se busca por email o teléfono. Si una orden falla por
  datos raros queda como `error` (se reintenta una vez por día) y el resto del lote sigue.
