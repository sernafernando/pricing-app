# Handoff — ML-Publicar padrón (`tb_item` mirror)

**Endpoint:** `GET /api/integraciones/ml-publicar/padron`  
**Permission:** `integrations.ml_publicar_padron` (own permiso; migration `20270162_ml_publicar_padron`)  
**Source:** Pricing `tb_item` only. It **does not** call SOAP `Item_funGetXMLData`.

## Auth

Same JWT flow as [`handoff-ml-publicar-abm-refresh.md`](./handoff-ml-publicar-abm-refresh.md): login with the Publicar service user, then `Authorization: Bearer <access_token>`.

The migration grants the new permiso to ADMIN and copies it to every role and user that already holds `integrations.ml_publicar_abm_refresh` (the Coolify service user), so no manual grant is needed. The ABM refresh permiso alone does **not** open this endpoint.

## Query params

| Param | Default | Notes |
|-------|---------|--------|
| `updated_since` | (omit = full scan) | ISO datetime; rows with `item_lastUpdate_byProcess` **strictly after** it. See Timezone |
| `cursor` | (first page) | Opaque keyset cursor: send the previous `next_cursor` |
| `page_size` | `500` | Max `1000` |
| `include_stock` | `false` | `stock` is omitted (`null`) unless `true` |

Order is `(item_lastUpdate_byProcess ASC, NULLS LAST, item_id ASC)`. Pagination is keyset, not OFFSET, so an item updated while Publicar is syncing never makes the next page skip rows. An item updated mid-sync can show up again on a later page: upsert by `item_id`.

Only `comp_id = 1`. There is no `total` (no COUNT).

## Timezone

`tb_item` stores the ERP wall-clock (naive, Argentina local time). `item_lastUpdate_byProcess` in the response is that naive value. For `updated_since`:

- with an offset (`...Z`, `...-03:00`): converted to Argentina time;
- without an offset: taken as Argentina time.

Rows with a NULL `item_lastUpdate_byProcess` are never returned by a delta (`updated_since`). They only appear on a full scan, at the end.

## Response

```json
{
  "items": [
    {
      "item_id": 4739,
      "item_code": "010343954151",
      "item_desc": "...",
      "item_disabled": false,
      "item_not4sale": false,
      "active": true,
      "stock": null,
      "item_lastUpdate_byProcess": "2026-01-02T10:00:00",
      "raw": { "item_id": "4739", "brand_id": "7" }
    }
  ],
  "page_size": 500,
  "has_more": true,
  "next_cursor": "MjAyNi0wMS0wMlQxMDowMDowMHw0NzM5"
}
```

### `raw` is an allowlist

`raw` carries only these `scriptItem` keys: `item_id`, `item_code`, `item_desc`, `cat_id`, `subcat_id`, `brand_id`, `item_liquidation`, `item_expser`, `item_disabled`, `item_not4Sale`, `item_not4sale`, `item_cd`, `item_LastUpdate`, `item_lastUpdate_byProcess`, `item_weight`, `item_volume`, `item_wide`, `item_large`, `item_higth`. Costs, prices and anything else never leave Pricing (covered by a test).

### Flags / stock

| Field | Source |
|-------|--------|
| `item_disabled` | `raw.item_disabled` (GBP bool parse; default false) |
| `item_not4sale` | `raw.item_not4Sale` or `raw.item_not4sale` |
| `active` | `not item_disabled and not item_not4sale` (added **on top of** the two flags) |
| `stock` | `raw.stock`, only with `include_stock=true`; **no** `tb_item_storage` join |

`active` is provisional: it is added alongside the two flags, and the owner still has to confirm "add vs replace" before merge. If it ends up replacing the flags, `item_disabled` / `item_not4sale` go away, so do not depend on the flags long term until that is confirmed.

`scriptItem` rows in the mirror often carry no `stock`; Publicar should treat `null` as "unknown here". Live stock stays in ABM refresh.

## Suggested Publicar client loop

1. Keep the last max `item_lastUpdate_byProcess` of a **fully** consumed sync (omit it for a cold full scan).
2. `GET .../padron?updated_since=<iso>&page_size=500`
3. Upsert each item by `item_id`.
4. While `has_more`, repeat with `cursor=<next_cursor>` (keep the same `updated_since`).
5. Only after the last page, advance the watermark.

## Errors / limits

| HTTP | Notes |
|------|--------|
| 401 | re-login |
| 403 | grant `integrations.ml_publicar_padron` |
| 422 | bad `cursor` / `page_size` |
| 200 | empty `items` is a valid idle delta |

Rate limit: `60/minute` per client IP.

## Ops

- Staleness equals Pricing's ERP sync lag, not a 3h SOAP dump.
- The endpoint is a sync `def` on `get_db` (threadpool), filtering and ordering on the bare `item_lastUpdate_byProcess` column so `idx_tb_item_lastupdate_byprocess` applies.
- After deploy: `alembic upgrade head` (seeds the permiso and copies the service user's grant).
