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
