# Handoff — ML-Publicar ABM refresh (Pricing)

**Endpoint:** `POST /api/integraciones/ml-publicar/abm/refresh`  
**Permission:** `integrations.ml_publicar_abm_refresh`  
**Feasibility:** [`feasibility-gbp-force-sync-listas-pvp.md`](./feasibility-gbp-force-sync-listas-pvp.md)

## Auth (service user + JWT)

1. Create (or reuse) a Pricing user for Coolify Publicar (local auth).
2. Grant `integrations.ml_publicar_abm_refresh` (role ADMIN already gets it via migration `20270161_ml_publicar_abm`, or user override).
3. Login:

```http
POST /api/auth/login
Content-Type: application/json

{"username":"<service_user>","password":"<secret>"}
```

Response: `access_token` + `refresh_token`. Send `Authorization: Bearer <access_token>` on refresh calls. Rotate via `POST /api/auth/refresh` when the access token expires.

There is **no** dedicated M2M header (Chicho veto). Do not use `X-Internal-Token` from Coolify (localhost-only).

## Request

```json
{
  "item_id": 12345,
  "item_code": "7790000000000",
  "include_stock": true,
  "include_tax": false
}
```

- **`item_id` is the main key** (Publicar `gbp_item_id`). Always send it when known.
- `item_code` is secondary (validation / cold load). If only `item_code` arrives, Pricing resolves `item_id` from `tb_item` **before** calling GBP, then queries SOAP by `itemID`.
- `item_code` matching is **case-insensitive** (mirror + GBP row scan).
- `include_stock` / `include_tax` default **false**. Validar/Reconsultar: send `include_stock: true`.

## Response (GbpLookup adapter hints)

| Pricing field | → Publicar |
|---------------|------------|
| `raw` | `snapshot.item` |
| `brand_desc` | Marca / `item_brand` |
| `images` / raw `item_WebSite_url4Image*` | `image1…10` |
| `prices_final_pesos` | `prices` (keys `"4"`,`"17"`,…`"12"`,…) |
| `usd_rate_by_list` | FX per list (optional; was draft `cotizacion_dolar_by_list`) |
| `dimensions` | weight / wide / large / higth |
| `raw` | whitelisted typed scriptItem keys only (no costs) |

## Errors

| HTTP | code | Publicar |
|------|------|----------|
| 401 | MISSING_TOKEN / INVALID_TOKEN | re-login |
| 403 | INSUFFICIENT_PERMISSIONS | grant permiso |
| 404 | ABM_NOT_FOUND | miss / `abm_missing` |
| 409 | CONFLICT | code mismatch |
| 502 | GBP_UPSTREAM_ERROR | network/GBP error |
| 504 | GBP_UPSTREAM_TIMEOUT | timeout |
| 200 | partial | `prices_final_pesos["4"]=null` + `meta.lists_missing` OK |

## Ops notes

- Upserts `tb_item` only. **Does not** write PVP into `precios_ml`.
- Live SOAP uses `pItem=<item_id>` and **keeps only rows matching that `item_id`** (never trusts `data[0]` from another item). Live spike on VPS still recommended (`GBP_PARSER_URL` default `:8002`).
- Rate limit: `30/minute` per client IP on this endpoint.
- Migration: `alembic upgrade head` → `20270161_ml_publicar_abm`.
