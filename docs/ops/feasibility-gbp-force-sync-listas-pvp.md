# Factibilidad: GBP force-sync por ítem + listas PVP en Pricing

**Pedido:** Gabe · 2026-12-18  
**Branch:** `chore/estudio-gbp-force-sync-listas-pvp`  
**Modo:** estudio (sin implementación ni PR)  
**Brief:** [`BRIEF-estudio-gbp-force-sync-listas-pvp.md`](./BRIEF-estudio-gbp-force-sync-listas-pvp.md)

## Clarificación de producto (Gabe · 2026-12-18)

Intención **real** (corrige el alcance del brief original):

| Qué sí | Qué no |
|--------|--------|
| Consumidor: **ML-Publicar** (máquina), consulta **por ABM** (`item_code` / `productos_erp.codigo`) | No cambiar lo que Pricing **muestra a usuarios** (PVP calculado / columnas `productos_pricing`) |
| Datos **100% frescos de GBP** en esa consulta: ABM completo (dimensiones, etc.) + **listas PVP 12/18/19/20/21 de GBP** | No sync masivo ni cron nuevo; **consulta por consulta** |
| Disponible en Pricing **para API de consulta** lo antes posible tras editar en GBP | No activar el override UI de `pvp_precios_ml` (escribir PVP en `precios_ml` lo dispararía) |

Clave técnica: `tb_item` ya guarda dimensiones + `raw` JSONB del `scriptItem` (`backend/app/models/tb_item.py:30-38`). `POST /erp-sync/items?item_code=` ya puede pull por código, pero **no** trae PVP ni garantiza respuesta lista para ML-Publicar.

### Addendum ML-Publicar (mismo Gabe · 2026-12-18)

Reemplazar `GbpClient.lookup` (Reconsultar/Validar) en **un solo round-trip** Publicar→Pricing. Además de PVP en response:

- Traer también precios web **4/17/14/13/23** (`prli_price_Final_Pesos`) por ítem (`pItem`/`itemID`), live-only.
- Explicitar qué campos ABM salen de `scriptItem` vs otras llamadas GBP.
- Auth **servicio** (Coolify Publicar → Pricing), no JWT de operador.
- Live-only en el hit de force: **alcanza** (sin mirror PVP).

## Veredicto (leer primero)

| Pregunta | Respuesta |
|----------|-----------|
| ¿Alcanza para reemplazar `GbpClient.lookup` en 1 RTT? | **Sí**, con un endpoint nuevo orquestador. |
| ¿Gaps bloqueantes? | SOAP `pItem=<id>` **nunca usado en prod** (solo `pItem=-1`) — spike obligatorio. Auth: **sin** token M2M nuevo (decisión Chicho). |
| ¿Live-only PVP/web? | **Sí** (acordado Publicar). No mirror. No `precios_ml` PVP. |
| ¿Esfuerzo MVP? | **M ~1.5–3 d** (endpoint + user de servicio + 10 precios + maestro + tests + doc). Spike `pItem` incluido. |
| **Decisión Chicho** (bridge `#gwatea8u`) | Ver subsección «Decisiones Chicho» bajo MVP v2. |

Detalle del contrato: sección siguiente.

---

## MVP v2 — contrato propuesto para ML-Publicar

Objetivo: **un** HTTP Publicar→Pricing que internamente refresque GBP y devuelva maestro + 10 listas en pesos finales. Sin cron. Sin tocar UI PVP.

### Path + método

| Propuesta | Motivo |
|-----------|--------|
| `POST /api/integraciones/ml-publicar/abm/refresh` | Side-effect (pull GBP + upsert `tb_item`) → **POST**, no GET cacheable. Prefijo `integraciones/` agrupa el canal Publicar→Pricing. |

Alternativa aceptable: `POST /api/gbp/abm/refresh`. Evitar extender `POST /erp-sync/items` (admin JWT only, sin precios, shape distinto — `erp_sync.py:34`, `:201-226`).

Query/body keys (al menos uno obligatorio):

```json
{
  "item_code": "7790000000000",
  "item_id": 12345
}
```

- Preferido: `item_code` (ABM).
- Opcional: `item_id` si Publicar ya tiene `gbp_item_id` (salta resolución; si ambos vienen, `item_id` gana y se valida que el code coincida o se ignora el code con warning en log).

### Auth — **decisión Chicho (`#gwatea8u`)**

**No** crear `ML_PUBLICAR_SERVICE_TOKEN` / `X-Service-Token`. Usar la **autenticación de usuarios existente** con un **usuario de servicio** y sus permisos (JWT de ese user desde Coolify Publicar).

Nota técnica: `X-Internal-Token` localhost sigue sin servir para Coolify→Pricing público (`deps.py:277-285`); el camino aprobado es login/JWT del service user, no un header M2M nuevo.

### Orquestación interna (1 RTT Publicar; N calls Pricing→gbp-parser)

```text
1) scriptItem(itemCode|itemID)     → upsert tb_item (dims, images, raw)
2) resolve item_id
3) parallel SOAP PriceListItems_funGetXMLData
     pPriceList ∈ {4,17,14,13,23,12,18,19,20,21}, pItem=item_id
     → leer prli_price_Final_Pesos (+ Cotizacion_Dolar opcional)
4) enrich local (no GBP): brand_desc desde tb_brand; IVA desde tb_item_taxes+tb_tax_name
5) opcional (flag): stock live SOAP ItemStorage_funGetXMLData(stor=1, item=item_id)
6) response JSON (nada de PVP a precios_ml)
```

**Spike `pItem=<id>`:** el servicio envía `pItem=item_id` y **solo acepta filas cuyo `item_id` coincide** (si GBP ignora el filtro, la lista queda en `lists_missing`, nunca se toma `data[0]` ajeno). Live spike en VPS sigue recomendado antes de tráfico real (`GBP_PARSER_URL` default `:8002`). Fallback no cableado: `scriptPriceListItems` (sin `Final_Pesos`).

Timeout sugerido endpoint: **90s total** para todo el bloque GBP (`scriptItem` + listas + flags); precios en paralelo con semáforo (4) para no saturar GBP.

### Campos ABM: qué sale de dónde

| Campo que Publicar suele necesitar | ¿En `scriptItem` / `tb_item`? | Notas |
|------------------------------------|-------------------------------|--------|
| `item_id`, `item_code` (ABM) | Sí | Typed |
| `item_desc` | Sí | Typed |
| Medidas / peso | Sí | `item_weight`, `item_volume`, `item_wide`, `item_large`, `item_higth` — `tb_item_row.py:16` |
| Fotos `image1…10` | Sí | `item_WebSite_url4Image1`…`10` — `:17`; también en `raw` |
| `brand_id` | Sí | Typed |
| Nombre marca | **No** en scriptItem | Join local `tb_brand.brand_desc` (ya sync maestros) |
| IVA % | **No** en scriptItem | `scriptItemTaxes` + `tb_tax_name.tax_percentage` (local o pull puntual `itemID`) |
| Stock | **No** en scriptItem | SOAP `ItemStorage_funGetXMLData` → `Stock`, o `scriptItemStorage.itst_cant` |
| Costo | **No** | `scriptItemCostList` (fuera del MVP lookup salvo que Publicar lo pida) |
| `item_ML_title` / `item_ML_desc` / vendor / guarantee | Solo en **`raw`** JSONB | Fixture: `test_tb_item_full_row_sync.py`; maestro lee `raw` — `producto_maestro.py` |
| `raw` completo | Sí | Fila entera del script — `tb_item_row.py:85-86` |

**Conclusión payload:** el MVP incluye tipado + `raw` + `brand_desc` local + mapa de 10 precios. Stock e IVA **solo si flags** (`include_stock` / `include_tax`); default **omitidos** (Chicho).

### Shape JSON mínimo de respuesta (propuesta)

```json
{
  "item_id": 12345,
  "item_code": "7790000000000",
  "item_desc": "…",
  "brand_id": 10,
  "brand_desc": "TP-LINK",
  "dimensions": {
    "weight": 0.5,
    "volume": null,
    "wide": 10.0,
    "large": 20.0,
    "higth": 5.0
  },
  "images": {
    "1": "https://…",
    "2": null
  },
  "prices_final_pesos": {
    "4": 100000.0,
    "17": 110000.0,
    "14": null,
    "13": null,
    "23": null,
    "12": 95000.0,
    "18": null,
    "19": null,
    "20": null,
    "21": null
  },
  "usd_rate_by_list": { "4": 1000.0 },
  "tax_percentage": 21.0,
  "stock": null,
  "raw": { },
  "meta": {
    "gbp_item_refreshed": true,
    "lists_ok": [4, 17, 12],
    "lists_missing": [14, 13, 23, 18, 19, 20, 21],
    "source": "live_gbp"
  }
}
```

- `null` en una lista = GBP no devolvió precio (ítem sin esa lista), **no** error hard.
- `raw` = scriptItem completo (Publicar arma fila tipo c78 desde acá si hace falta).

### Errores HTTP

| Caso | Código | Body (idea) |
|------|--------|-------------|
| Sin `item_code` ni `item_id` | 422 | validation |
| JWT ausente o inválido | 401 | |
| ABM inexistente en GBP (`scriptItem` vacío) | 404 | `{"code":"abm_not_found","item_code":"…"}` |
| Timeout / 5xx gbp-parser / SOAP | 502 o 504 | `{"code":"gbp_upstream_timeout"}` / `gbp_upstream_error` |
| Ítem sin lista **4** todavía | **200 parcial** (**Chicho**) | `prices_final_pesos["4"]=null` + `meta.lists_missing` incluye 4 |
| `item_id` + `item_code` inconsistentes | 409 | `code_mismatch` |

### Decisiones Chicho (bridge `#gwatea8u` · 2026-12-18)

1. **Endpoint OK** — `POST /api/integraciones/ml-publicar/abm/refresh`; PVP solo en vivo; no escribir `precios_ml`; no cron.
2. **Auth** — sin token M2M nuevo; usuario de servicio + permisos (auth de usuarios existente).
3. **Sin lista 4** — 200 parcial (`null` + `meta.lists_missing`).
4. **Stock e IVA** — solo con **flags**; por defecto **no**.
5. **Spike** `pItem=<id>`: código con `pItem=item_id` + **filtro por `item_id` en respuesta** (resguardo si GBP ignora `pItem`). Live spike en VPS/prod recomendado antes de tráfico (`GBP_PARSER_URL` default `http://localhost:8002`). Fallback no cableado: `scriptPriceListItems` (sin `Final_Pesos`).
6. **Nombres nuevos en inglés** (path/campos/código).
7. **Implementación:** `POST /api/integraciones/ml-publicar/abm/refresh` + permiso `integrations.ml_publicar_abm_refresh` + handoff [`handoff-ml-publicar-abm-refresh.md`](./handoff-ml-publicar-abm-refresh.md).

### ACK ML-Publicar (Herdr `ml-publicar` · 2026-12-18) — **autoriza implementar**

**SÍ alcanza** para reemplazar `GbpClient.lookup` en Reconsultar/Validar (y Completar). Spike `pItem=<id>` + implementación **autorizados**.

Notas de uso (no bloquean):

1. **Stock:** Validar/Reconsultar mandarán `include_stock=true`; default off OK. Dims ya en `scriptItem`.
2. **Auth:** service user + JWT. Handoff debe documentar **path de login** + **permiso/rol** que gatea el endpoint.
3. **Adapter:** JSON → `GbpLookup` (`raw`→`snapshot.item`, `brand_desc`→Marca/`item_brand`, images→`image1…10`, `prices_final_pesos`→`prices`). `raw` completo alcanza; **no** pedirán consulta78.
4. **Errores:** 404 → miss; 502/504 → error red GBP-equiv; 200 parcial sin lista 4 OK.
5. Fuera de alcance: Cargar masivo / padrón refresh / cron.

### Live-only vs mirror

**Live-only en response alcanza** (confirmado Publicar). No tabla PVP aparte. No escribir `precios_ml` para 12/18–21. Upsert de `tb_item` **sí** (side-effect útil y barato; dims/fotos quedan frescos también para Pricing interno).

### Fuera de alcance (sin cambio)

- Cron nuevo.
- Cambiar PVP UI / `productos_pricing`.
- Escribir PVP en `precios_ml`.
- Reemplazo total de export 64 / c78 masivo.

### Esfuerzo / orden de implementación (cuando se autorice)

1. Spike 15–30 min: `pItem=<id>` vs `-1` (mismas keys).
2. Usuario de servicio + permiso (sin token M2M nuevo).
3. Endpoint orquestador + response model Pydantic v2 (nombres en inglés).
4. Tests: 404 ABM, 401, 200 parcial sin lista 4, flags stock/tax off by default, no escribe `precios_ml` PVP.
5. Doc contrato + handoff a Publicar.

Estimación: **1.5–3 días** Pricing; Publicar cambia `GbpClient.lookup` → este POST en PR aparte.

### Preguntas cerradas por Chicho

- ¿Mirror PVP / cron / UI? → No.
- ¿Auth M2M nueva? → No; service user JWT.
- ¿Sin lista 4? → 200 parcial.
- ¿Stock/IVA? → flags; default off.

---

## 1. Mapa del sync actual

### 1.1 Ventana 6–21

Solo crontab (VPS), no Coolify en este repo:

| Cadencia | Job | Rol |
|----------|-----|-----|
| `*/10 6-21` | `sync_completo.py` | ERP + **todas** las listas web en `precios_ml` |
| `*/5 6-21` | `sync_all_incremental.py` | Maestros + **lista 4** en `tb_price_list_items` |

Evidencia: `crontab_fixed.txt:10`, `:16`; docstring cron en `backend/app/scripts/sync_completo.py:14-18`.

Fuera de 06–21: no hay incremental de ítems/precios GBP por cron.

### 1.2 Pipelines (dos caminos)

```text
GBP ──scriptItem / lastUpdate*──► tb_item ──(query local + lista 4)──► productos_erp
GBP ──scriptPriceListItems──────► tb_price_list_items (cron: solo prli_id=4)
GBP ──SOAP PriceListItems_*─────► precios_ml (cron: 4,17,14,13,23; pesos finales)
```

- **Incremental ítems:** `scriptItem` con `lastUpdate` **y** `lastUpdateByProcess` (OR en ERP), default **15 min** — `backend/app/scripts/sync_erp_master_tables_incremental.py:270-297`.
- **No hay flag booleano `modificado`.** El “GBP marcó modificado” del brief = watermark de fechas en GBP.
- **Lista 4 mirror:** `sync_all_incremental` llama solo `price_list_id=4` — `backend/app/scripts/sync_all_incremental.py:51-52`, `:101-105`.
- **Precios ML web:** `PRICELISTS = {4,17,14,13,23}` vía SOAP `pItem=-1` (lista completa) — `backend/app/services/sync_precios_ml.py:6`, `:28-29`. Invocado desde `sync_completo` — `sync_completo.py:87-101`.
- **Catálogo ERP:** join **obligatorio** a lista 4 — `backend/app/services/erp_sync.py:86-87`. Ítem sin fila en lista 4 no entra a `productos_erp`.

### 1.3 Tablas relevantes

| Tabla | Forma | Qué guarda hoy |
|-------|--------|----------------|
| `tb_item` | 1 fila / ítem | Mirror `scriptItem` (`item_LastUpdate`, `item_lastUpdate_byProcess`) |
| `tb_price_list_items` | PK `(comp_id, prli_id, item_id)` | Precio crudo + `curr_id`; cron solo lista **4** — `backend/app/models/tb_price_list_items.py:11-21` |
| `precios_ml` | 1 fila `(item_id, pricelist_id)` | `precio` = `prli_price_Final_Pesos` + `cotizacion_dolar` — `backend/app/models/precio_ml.py:6-15` |
| `productos_pricing` | 1 fila / ítem, **columnas** | Web + PVP (`precio_pvp*`); PVP suele ser **cálculo Pricing**, no sync GBP — `backend/app/models/producto.py:53-79` |

Mapeo canónico listas ↔ columnas: `backend/app/services/pricing_columns.py:17-32`.

### 1.4 “Force” / on-demand hoy (gaps)

| Superficie | Qué hace | Gap vs pedido |
|------------|----------|---------------|
| `POST /productos/{item_id}/force-sync` | Export **64 completo**, filtra en Python → `productos_erp` | No refresca `tb_item` / listas / `precios_ml`. Auth solo JWT — `productos_sync.py:18-46` |
| `POST /erp-sync/items?item_id=` | `scriptItem` por `itemID` → `tb_item` | Admin; **no** precios ni `productos_erp` — `erp_sync.py:201-226` |
| CLI `sync_price_list_items --item-id` | `scriptPriceListItems` + `itemID` | Sin wrapper HTTP — `sync_price_list_items.py:11-12`, `:48-53` |
| `POST /sync-ml/precios` | SOAP listas web **completas** | No por SKU; no PVP — `sync_ml.py:45-63` |

gbp-parser ya permite filtros por ítem: `scriptItem` (`itemID`/`itemCode`) — `gbp_parser.py:123`; `scriptPriceListItems` — `:146+`; SOAP `PriceListItems_funGetXMLData` (`pPriceList`+`pItem`) — `:223-229`; `wsItem_funGetXMLDataById` — `:208-213`.

---

## 2. Track A — force refresh por ítem

### Objetivo

Endpoint nuevo: pull on-demand del ítem consultado (código/EAN/NN_→EAN, alta reciente) sin esperar cron ni watermark de 15 min / ventana 6–21.

### Opciones

| Opción | Enfoque | Pros | Contras |
|--------|---------|------|---------|
| **A1 (recomendada)** | Orquestador interno: `scriptItem(itemID\|itemCode)` → upsert `tb_item`; `scriptPriceListItems` y/o SOAP `pItem=item_id` para listas necesarias; opcional patch `productos_erp` desde mirror | Reusa allowlist gbp-parser; costo GBP acotado a 1 SKU; alineado a auth `get_admin_or_localhost` | Hay que definir qué “completo” significa (solo maestro vs + precios web vs + stock) |
| **A2** | Extender `POST /erp-sync/items` para encadenar precios | Menos endpoints | Mezcla admin sync masivo con UX producto; sigue sin `productos_erp`/`precios_ml` |
| **A3** | Reusar `force-sync` actual (export 64) | Ya existe | **No viable:** descarga catálogo entero; no listas; frágil |
| **A4** | Consumidor sigue leyendo GBP en vivo (sin persistir) | Cero sync | No mejora mirror Pricing; TN ya dejó de llamar gbp-parser en publish; duplica lógica |

### Auth / permisos

Patrón cercano: `get_admin_or_localhost` en `POST /sync-ml/precios` (`sync_ml.py:45-49`). gbp-parser: JWT o localhost + token (`gbp_parser.py` + `deps`).  
Si el botón es de usuario producto (no solo admin/ops): definir `tienePermiso` dedicado; hoy el `force-sync` legacy **no** chequea permiso de escritura.

### Riesgos Track A

- Ítem nuevo sin `lastUpdate` en GBP: el incremental **no lo ve**; el pull por `itemID`/`itemCode` sí.
- `productos_erp` depende de join lista 4: si el alta aún no tiene precio lista 4, el force no materializa fila ERP.
- Timeout / rate vs SOAP si se encadenan muchas listas por request.
- No confundir con “recalcular PVP Pricing”: eso es otro flujo (`calcular-pvp-masivo`).

### Esfuerzo

- MVP A1 (maestro + lista 4 + opcional `precios_ml` web por `pItem`): **S (~0.5–1.5 días)** incluyendo tests de contrato del endpoint.
- Full (stock + costo + 5 web + 5 PVP + rewrite hash ERP): **M**.

### Alternativa sin feature

Seguir consultando GBP en vivo desde el consumidor (como hace OC mirror / traza en otros dominios). Válido como parche puntual; no cierra el gap de mirror ni de validación post-alta en Pricing.

---

## 3. Track B — listas PVP 12 / 18 / 19 / 20 / 21

> **Tras clarificación Gabe:** no se necesita cron ni cambiar UI. PVP GBP es **dato para ML-Publicar**, independiente del PVP colocado en Pricing. **Prohibido** (para este caso) llenar `precios_ml` con 12/18–21: eso activa el override de pantallas (`pvp_precios_ml.py`).

### Schema actual vs propuesto (revisado)

| Pieza | Hoy | Propuesta para este pedido |
|-------|-----|------------------------------|
| IDs mapeados | Ya en `PVP_PRICELIST_TO_CAMPO` — `pricing_columns.py:26-32` | Sin cambio |
| `productos_pricing.precio_pvp*` | Cálculo app / edición usuarios | **No tocar** |
| `precios_ml` | Solo 4/17/14/13/23 | **No agregar PVP aquí** (override UI) |
| Entrega PVP GBP | No existe canal separado | Live en response del endpoint ABM, o mirror/tabla **que la UI no lea** |
| `tb_price_list_items` | Solo lista 4 en cron | Opcional por `itemID` en el pull on-demand |
| UI | Override si hay filas PVP en `precios_ml` — `pvp_precios_ml.py:1-7`, `:37-44` | Se preserva: usuarios siguen viendo PVP de Pricing |

**Migración Alembic:** probablemente **no** necesaria si solo se escriben filas nuevas en `precios_ml`. Sí hace falta si se elige mirror en `tb_price_list_items` para 5 listas (volumen + índices ya OK por PK).

### Impacto sync

- Extender `PRICELISTS` / callers de `sincronizar_precios_ml` (+ cron `sync_completo`).
- Volumen: **5 pulls SOAP full** (`pItem=-1`) adicionales cada ~10 min en 6–21, o sync incremental por fecha/`itemID` si se prefiere `scriptPriceListItems`.
- Preferir SOAP `prli_price_Final_Pesos` (como web) para no reimplementar TC; no mezclar con BNA de `/sync-tipo-cambio` sin regla explícita.

### Consumidores

- Listing / detalle Productos vía `fetch_pvp_precios_ml` / `pvp_precios_mostrados`.
- FE `priceWrites.js` y exports ya conocen IDs 12/18–21.
- Cálculo masivo PVP en Pricing escribe columnas y a veces `pricelist_id=12` en flujos de app — posible **conflicto de fuente de verdad** si GBP también escribe `precios_ml`.

### Riesgos Track B

1. **Override UI** al primer row PVP en `precios_ml` (comportamiento fail-open hacia GBP).
2. **Volumen / latencia** de 5 listas full en el mismo cron.
3. **TC dual:** GBP `Cotizacion_Dolar` vs BNA en app.
4. **Semántica PVP:** ¿GBP es la lista comercial oficial o Pricing sigue siendo autor? Mezclar sin regla rompe markups.

### Esfuerzo

- Sync-only a `precios_ml` + tests + doc de override: **M (~1–3 días)**.
- + mirror `tb_price_list_items` + backfill + reconciliación con `productos_pricing`: **L**.

---

## 4. Recomendación (superseded by MVP v2)

La sección **«MVP v2 — contrato propuesto para ML-Publicar»** es la fuente de verdad post-addendum.

Resumen ejecutivo:

1. `POST /api/integraciones/ml-publicar/abm/refresh` con `item_code` y/o `item_id` (**OK Chicho**).
2. Auth: **usuario de servicio** + JWT/permisos existentes (**no** token M2M nuevo).
3. `scriptItem` → upsert `tb_item`; 10 SOAP `Final_Pesos` en paralelo; response live-only; stock/IVA solo con flags.
4. Sin lista 4 → **200 parcial**.
5. Spike `pItem=<id>` antes de implementar; nombres en inglés.

### Dependencias

- gbp-parser + SOAP.
- Usuario de servicio en Pricing + credenciales en Coolify Publicar.
- PRs futuros a `main`, ≤400 líneas / chain (Pricing endpoint; Publicar client aparte).

---

## Evidencia clave (atajos)

- Cron 6–21: `crontab_fixed.txt:10`, `:16`
- Watermark 15 min: `backend/app/scripts/sync_erp_master_tables_incremental.py:270-297`
- Listas web sync: `backend/app/services/sync_precios_ml.py:6`, `:28-46`
- Lista 4 incremental: `backend/app/scripts/sync_all_incremental.py:51-52`
- Mapa PVP IDs: `backend/app/services/pricing_columns.py:26-32`
- Override UI PVP: `backend/app/services/pvp_precios_ml.py:1-7`, `:37-44`
- Force-sync legacy: `backend/app/api/endpoints/productos_sync.py:18-46`
- Pull ítem admin: `backend/app/api/endpoints/erp_sync.py:201-226`
