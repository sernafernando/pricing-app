# Runbooks - Pricing App

Last update: 2026-09-24
Audience: On-call / solo developer

## 1) API Degraded or Down

### Symptoms

- API returns 5xx or timeout.
- `/health` fails.
- Frontend cannot authenticate or load products.

### First 15-Minute Response

1. Confirm service health (`/health`, process status, recent deploy).
2. Check application logs for startup/runtime exceptions.
3. Check DB connectivity and credential validity.
4. Validate recent config changes (`.env`, CORS, auth settings).
5. If caused by latest release, perform safe rollback.

### Quick Checks

- Is process running and bound to expected port?
- Did DB connection fail or pool saturate?
- Is JWT config (`SECRET_KEY`, `ALGORITHM`) consistent?
- Did CORS/auth middleware change unexpectedly?

### Safe Mitigation

- Roll back to previous known-good revision.
- Disable only non-critical background jobs if they overload service.
- Do not disable auth/permission checks as a temporary workaround.

### Escalation

- Owner: API maintainer.
- Escalate if outage exceeds 15 minutes or data integrity is at risk.

---

## 2) ML Sync Delayed or Stuck

### Symptoms

- Dashboard shows stale ML metrics.
- Order/publication sync lag increases.
- Sync scripts repeatedly fail.

### First 15-Minute Response

1. Identify failing sync job and error class.
2. Verify external dependency availability (ML API/webhook DB).
3. Validate credentials/tokens and expiration state.
4. Check if retries are causing duplicates or lock contention.
5. Execute controlled backfill for missing range only.

### Quick Checks

- Are sync scripts running on expected cadence?
- Is refresh token flow operational?
- Any schema drift between app and source tables?
- Are idempotency keys/guards being respected?

### Safe Mitigation

- Pause failing job temporarily if it causes repeated bad writes.
- Run incremental sync first, then targeted backfill.
- Avoid manual SQL fixes without migration or audit note.

### Recovery Validation

- Lag returns under expected threshold.
- No duplicate rows introduced.
- Metrics and orders align with source system.

### Escalation

- Owner: Integration maintainer.

### ML orders that failed to write (quarantine)

An ML order whose write fails is kept in `ml_orders_ops_cuarentena` with its
raw payload and retried automatically by the `ml_orders.quarantine_retry`
worker handler (woken by `pg_notify('ml_orders_quarantine')` and on every
safety poll), with a backoff of `min(1 min * 2^attempts, 6 h)`. Transient
failures (pool, connection, timeouts, locks, deadlocks; stored as
`[transient] ...`) are retried forever. Any other failure (`[permanent] ...`)
is a bug: it stops after 5 attempts and logs one `stopped retrying
order_id=...` error. To see what is waiting:
`SELECT order_id, intentos, ultimo_intento_at, left(error, 120) FROM ml_orders_ops_cuarentena ORDER BY ultimo_intento_at;`
Once the bug is fixed, reset the counter (`UPDATE ml_orders_ops_cuarentena SET intentos = 1 WHERE order_id = ...;`)
and the worker picks it up within a few minutes.

### ML ingestion gaps that only reach the log

The divergences screen is gone, so these cases are reported only in the
logs of the sweep, the backfills and the activity drain. Search for the
quoted text:

- **Unenumerable window** (`sweep:` / `backfill:` ERROR, `... has more than
  950 orders updated in it even at the 0:01:00 minimum bisect span`): ML's
  search cannot list more than 950 orders for one window, and the sweep
  stops splitting at one minute. That minute is skipped and the cursor
  moves on (holding it would stall the sweep forever, because orders that
  ML never updates again keep it over the cap). The log line carries the
  exact bounds. `backfill_ml_orders_ops` cannot recover it: it walks the
  same search with the same floor. Its orders land through the `orders_v2`
  activity drain, or through the sweep once ML updates each one again.
  The count per pass is `windows_unenumerable`.
- **Out-of-window order** (`sweep: order_id=... is out of window`
  WARNING): ML reported an update for an order created before the rolling
  window. It is never ingested, by design.
- **Cost sync given up** (`backfill_ml_payments_costs: shipment_id=... gave
  up on cost sync after 5 attempt(s)` ERROR, logged once per shipment):
  ML never settled that shipment's costs, and it is no longer a candidate.
  The counter is `ml_shipments_ops.cost_sync_attempts`.
- **Unresolved activity order** (`activity_receiver: order_id=... unresolved`
  WARNING, logged on the first miss): `get_order` returned nothing for an
  activity event. The debt is a row of `ml_orders_ops_cuarentena` with no
  `raw_order` (error `[transient] get_order returned nothing to the activity
  receiver`); the replay skips it, and it is deleted when the order lands in
  `ml_orders_ops` (the sweep, the drain or the backfill ingesting it). An order
  already quarantined with its payload keeps that row. The
  `ml_orders.quarantine_retry` worker also asks ML for it again, past the same
  backoff and with no attempt cap: an order ML gives back goes through the
  receiver's `process_batch`, and its row is deleted only once the order is in
  `ml_orders_ops` (a write error is quarantined with its payload for the
  replay; an order left out for any other reason, such as outside the window,
  keeps its row and is asked again after each backoff, at most every 6 h); one ML answers
  a 404 `order_not_found` for is deleted (`activity_receiver: ML has no order_id=...;
  dropped from the quarantine` WARNING); any other answer counts the attempt
  and waits. Its job detail reports `refetched`, `refetch_landed`, `dropped`
  and `refetch_failed`.

**Existing `ml_ops_divergence` rows.** Every other row in that table (the
old alarms) no longer has a reader, and nothing writes, resolves or purges
them any more: the detector is gone, and so is the 30-day purge of
`window_not_enumerable` rows (`ML_ORDERS_OPS_UNENUMERABLE_RETENTION_DAYS`).
Nothing writes to that table any more. The `cost_sync:` rows were copied to
their new column, and the copies left behind are inert. The open
`activity_unresolved` debts were moved to the quarantine, and the sweep pass
moves any open one still found there (recorded by the old code during the
deploy). The rows stay until D3 drops the table.

---

## 3) ML Questions Bot (Auto-Responder)

### Overview

Pipeline: ingest → draft → publish, one MercadoLibre account per env.

- **Ingest**: `ingestion_service.py` polls the ML questions webhook DB
  cross-database and creates `ml_bot_question` rows (state `received`).
- **Draft**: `drafting_service.py` builds context (`context_builder.py`),
  calls the LLM via `llm_provider.py` (`OpenAICompatProvider`, `LlmProvider`
  protocol) rotated across a roster by `provider_rotation.py`, applies the
  soft denylist, and moves the row to `waiting` (a provider/parse error
  routes to the `waiting` fallback message, `answer_source=fallback`;
  `failed` is reserved for unexpected errors after exhausting retries).
- **Publish**: `publisher_service.py` runs a wait-window background loop,
  claims `waiting` rows (CAS on `status`, `waiting -> publishing`), and
  publishes the answer via `ml_api_client.py`, moving the row to
  `published` or `failed`.
- **API**: `routers/ml_bot.py` under `/api/ml-bot` — questions
  list/take-over/answer/publish-now/hold, config CRUD, toggle, few-shot
  examples CRUD. SSE channel `ml_bot:questions` fires a reload hint on
  terminal state transitions only (intermediate retries deliberately do not
  emit, see `publisher_service.py` docstring) (`routers/sse.py`).
- **Panel**: `/ml-preguntas` (`frontend/src/pages/MLQuestions.jsx`).

### Enabling the Bot

1. Set `GROQ_API_KEY` in the environment (`backend/app/core/config.py`).
2. The DB migration seeds `ml_bot_config` with its default clave/valor rows
   automatically — no manual seeding needed. Provider secrets live in
   `.env`, never in `ml_bot_config`.
3. Toggle the bot on from the panel (`ml_bot.on_off` permission) or via
   `POST /api/ml-bot/toggle` (`{"enabled": true}`).

### Migration Convention: Updating `ml_bot_config` Defaults

`ml_bot_config` values are **panel-editable**: operators customize them at
runtime. This creates a tension when a new migration wants to update a
default that was previously seeded — we want to fix stale defaults on
prod without clobbering an operator's intentional customization.

**Seeding a new key** (never existed before): use `ON CONFLICT DO NOTHING`.
Fresh deploys get the default; existing prods either get the default (if
absent) or keep whatever was already there (customizations preserved).

```sql
INSERT INTO ml_bot_config (clave, valor, descripcion, tipo)
VALUES (:clave, :valor, :descripcion, :tipo)
ON CONFLICT (clave) DO NOTHING
```

**Rewording a default** for a key that was seeded by a previous migration
with different wording: use a conditional `UPDATE` that pisas only if the
value still matches the OLD default. This is the "smart replace" pattern
that keeps operator customizations intact:

```sql
UPDATE ml_bot_config
SET valor = :new_default
WHERE clave = :clave
  AND valor = :old_default_exact_string  -- only overwrite the stale default
```

If the operator had edited the wording, `valor <> :old_default_exact_string`
and the UPDATE is a no-op — customization preserved. If the operator never
touched it, the row still holds the old default text, matches, gets
updated to the new wording. Idempotent across re-runs.

Case in point: PR #880 (July 2026) added a new fallback wording as the
default for `warm_fallback_template`, but the migration used `ON CONFLICT
DO NOTHING` — which correctly preserved operator customizations but ALSO
preserved the old default from the July 6 seed, so prod kept rendering
the old "¡Hola! Gracias por tu consulta..." text. The fix was an
operator-run UPDATE with the WHERE-matches-old-default guard. Future
default reworks should ship the smart UPDATE inside the migration itself:

```python
def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            """
            UPDATE ml_bot_config
            SET valor = :new
            WHERE clave = :clave AND valor = :old
            """
        ),
        {
            "clave": "warm_fallback_template",
            "old": (
                "¡Hola! Gracias por tu consulta. Nuestro horario de atención "
                "es de {business_hours_start} a {business_hours_end}. "
                "Te respondemos apenas abramos."
            ),
            "new": (
                "¡Hola! No tengo esa información en este momento. "
                "Volvé a escribirnos {attention_hours} y con gusto te "
                "averiguamos. ¡Gracias!"
            ),
        },
    )
```

**Rule of thumb**: `ON CONFLICT DO NOTHING` is for adding rows; a
match-the-old-default `UPDATE` is for changing wordings. Never
`ON CONFLICT DO UPDATE SET valor = EXCLUDED.valor` blindly — that
overwrites customizations without warning.

### Supervised Mode (Trial Period)

`ml_bot_config` key `auto_publish_enabled` gates the bot's automatic
publish path (`publisher_service.run_ml_questions_publish_cycle`). No
migration seeds this key — the value is cast via the shared `_cast_bool`
truthy convention (`"true"`/`"1"`/`"yes"`/`"si"`/`"sí"`, case-insensitive,
trimmed); **absent, empty, or anything else (any other value) is treated
as `false` (supervised)**, the same fail-safe pattern as `bot_enabled`: the
bot never auto-publishes unless explicitly enabled.

- **Supervised (default)**: the background publish loop skips the
  automatic due-row selection entirely (logged at `debug`,
  `stats["supervised_skip"] = True`). Drafts still land in `waiting` as
  normal — an operator reviews them on the panel and clicks
  "Publicar ahora" (`POST /api/ml-bot/questions/{id}/publish-now`), which
  reuses the same publish pipeline and is **unaffected** by this gate.
  Stale-claim reclaim (crash recovery, not publishing) also always runs.
- **Auto (production)**: set `auto_publish_enabled=true` from the panel's
  config tab (`ml_bot.config` permission) or
  `PUT /api/ml-bot/config/auto_publish_enabled` (`{"valor": "true", "tipo": "bool"}`)
  to let due `waiting` rows publish automatically again.

**Trial workflow**: deploy → turn the bot on (`bot_enabled=true`) with
`auto_publish_enabled` left absent/false → operators review and approve
every drafted answer from the panel (edit if needed, then publish-now) →
once confident in draft quality, flip `auto_publish_enabled=true` from the
panel to let the bot publish unattended.

The panel shows a badge next to the bot toggle ("Publicación automática:
ON/OFF — modo supervisado") for `ml_bot.config` holders, and while
supervised, `waiting` rows show "esperando aprobación" instead of a
countdown (same config-tab-only visibility limitation as the existing
bot-status badge).

### LLM Provider Rotation

The bot rotates draft requests across multiple OpenAI-compatible free-tier
APIs so no single provider takes 100% of the traffic, with per-question
failover if one is rate-limited/down (`provider_rotation.py`).

1. Env keys (`.env`, secrets only — never in `ml_bot_config`):
   `GROQ_API_KEY`, `CEREBRAS_API_KEY`, `OPENROUTER_API_KEY`. A provider is
   only used if its key is set AND it's `enabled` in the roster.
2. Roster: `ml_bot_config` key `llm_providers`, a JSON list, panel-editable
   via `PUT /api/ml-bot/config/{clave}`:
   ```json
   [
     {"name": "groq", "model": "openai/gpt-oss-120b", "enabled": true},
     {"name": "cerebras", "model": "gpt-oss-120b", "enabled": true},
     {"name": "openrouter", "model": "openrouter/free", "enabled": true}
   ]
   ```
   `model` is optional per entry (falls back to each provider's default in
   `provider_rotation._known_provider_specs`), but **pin it explicitly and
   verify the id exists at that provider before saving**. A model id the
   provider does not recognise answers 4xx, which is treated as a permanent
   error (no retry) and fails over — so a typo'd or retired id silently
   removes that provider from rotation and hands its share to the others.
   That exact failure shipped once: the original seed carried
   `cerebras/llama-3.3-70b` and `openrouter/meta-llama/llama-3.3-70b-instruct:free`,
   neither of which exists, and Groq quietly answered 100% of questions
   (fixed in migration `20260727_fix_llm_ids`).

   To check an id before saving it:
   ```bash
   curl -s -H "Authorization: Bearer $CEREBRAS_API_KEY" \
     https://api.cerebras.ai/v1/models | jq -r '.data[].id'
   curl -s https://openrouter.ai/api/v1/models | jq -r '.data[].id'   # no auth needed
   ```

   Unknown `name`s are skipped with a warning; missing/malformed JSON fails
   safe to a Groq-only roster (the pre-rotation MVP behavior).

   Note both replacement models are reasoning models: completion tokens
   include reasoning tokens, so Cerebras' 30k tokens/minute cap binds before
   its 5 requests/minute cap at our payload sizes.
3. Rotation cursor: `ml_bot_config` key `llm_rotation_cursor` (int,
   auto-managed) — round-robin, advances once per drafted question.
4. Failover: if the chosen provider raises, the next available provider in
   rotation order is tried (at most one full cycle) before routing to the
   warm fallback. Which provider answered is logged (`drafting_service`
   logs, `INFO` level) — no DB column added for this (logging only, MVP).

### Answer Shaping (Concision, Closing, Company Signature)

`answer_shaping.py` post-processes every REAL bot answer (never the warm
fallback) with four panel-editable `ml_bot_config` keys, all applied
deterministically AFTER the LLM call — never inside the prompt's own JSON
output — so `drafted_answer` always shows the operator exactly what will be
published:

1. `answer_max_chars` (int, default `300` when absent/malformed/non-positive):
   injected dynamically into the system prompt ("Respondé en menos de N
   caracteres...") AND enforced fail-closed at parse time
   (`llm_provider.parse_llm_output`) — an answer over the limit is rejected
   like any other schema violation and routes to the warm fallback, never
   published over-limit.
   ```
   PUT /api/ml-bot/config/answer_max_chars
   {"valor": "250", "tipo": "int"}
   ```
2. `answer_closing_text` (string, absent/empty = off): a closing greeting
   appended to real answers only.
   ```
   PUT /api/ml-bot/config/answer_closing_text
   {"valor": "¡Gracias por tu consulta!", "tipo": "string"}
   ```
3. `answer_company_signature` (string, DEFAULT signature): used ONLY for
   publications WITHOUT an official store (`item.official_store_id` absent).
   ```
   PUT /api/ml-bot/config/answer_company_signature
   {"valor": "Somos Gauss Online", "tipo": "string"}
   ```
4. `answer_signatures_by_store` (JSON object, per-store override): applies
   ONLY to publications WITH an official store — the default signature is
   never used for these. Key = `official_store_id` as a string, value = the
   signature text (`""` = explicitly no signature for that store).
   ```
   PUT /api/ml-bot/config/answer_signatures_by_store
   {"valor": "{\"2645\": \"Somos la tienda oficial TP-Link\"}", "tipo": "json"}
   ```
   **Fail-safe rules**: an official-store item with NO entry in this map
   gets NO signature at all (better unsigned than signed with the wrong
   store's text); malformed JSON disables per-store signatures entirely
   (logged warning) without affecting the default signature for
   non-official items.

Assembly order: `LLM answer` + `"\n\n" + closing` (if any) + `"\n" +
signature` (if any). `answer_max_chars` values above 1500 are clamped to
1500 (with a warning logged) so closing/signature always have room; each
optional component is appended only if it fits within the 2000-char ML
cap, otherwise it is dropped WHOLE (never sliced mid-text) — the assembled
text never ends mid-component. Verify signature discrimination against a
real official-store item during the trial (check the drafting log line —
`ml-bot drafting: question <id> official_store_id=... signature_path=...`).

### Context Enrichment (Item Title + Description)

`context_builder.py` includes the ML listing's own `title` and description
(`plain_text`, fetched via `ml_client.get_item_description`) in the scoped
context passed to the LLM (`titulo`/`descripcion` in the prompt's
`CONTEXTO_PERMITIDO` JSON), on top of the existing allowlisted spec
attributes — fixes a real production case where the bot said "no tenemos
info" about the OS even though the title/description stated it.

- `description_max_chars` (int, default `1500`, clamped to `[100, 4000]`):
  truncates the fetched description before it reaches the prompt.
  ```
  PUT /api/ml-bot/config/description_max_chars
  {"valor": "1000", "tipo": "int"}
  ```
- Fetch failure (network/404/timeout) or an absent description never blocks
  drafting — the row still drafts normally, just without that section.
- Trust boundary: title/description are seller-authored (same trust class as
  the allowlisted spec attributes) and are NOT scanned/dropped for
  price/address-like content — the "never reveal price/stock/address"
  guarantee is enforced on the LLM's OUTPUT (system prompt rule + the
  existing answer denylist), not by hiding seller-authored listing text.

### Business Hours vs Attention Hours (schedules-v2)

Two separate, independently-editable `ml_bot_config` keys — the bot's
WORKING schedule (gates eligibility) is not the same as the ATTENTION hours
text it tells buyers:

1. **`work_schedule`** (JSON, per-day, panel-editable): governs
   `policy.is_within_business_hours` (the bot-eligibility gate, R-201/R-202)
   and the R-602 repeat-buyer-after-midnight window
   (`policy.resolve_last_working_day_end`). Keys are ISO weekdays `"1"`
   (Monday) through `"7"` (Sunday); an absent day means non-working. Example
   matching a Mon-Fri 09-18 + Saturday 09-13 real-world schedule:
   ```
   PUT /api/ml-bot/config/work_schedule
   {
     "valor": "{\"1\": [\"09:00\", \"18:00\"], \"2\": [\"09:00\", \"18:00\"], \"3\": [\"09:00\", \"18:00\"], \"4\": [\"09:00\", \"18:00\"], \"5\": [\"09:00\", \"18:00\"], \"6\": [\"09:00\", \"13:00\"]}",
     "tipo": "json"
   }
   ```
   Boundary semantics are unchanged: `[start, end)` per day (start counts as
   in-hours, end does not). **Fail-safe cascade**: if `work_schedule` is
   absent/empty, or malformed in any way (invalid JSON, not a JSON object,
   a day key outside `1`-`7`, a bad `"HH:MM"` time, or `start >= end` for a
   day), the bot logs a warning and falls back to the legacy
   `business_days` (JSON list of ISO weekdays) + `business_hours_start` /
   `business_hours_end` (single `"HH:MM"` pair, same hours every business
   day) keys — full backward compatibility for deployments that never set
   `work_schedule`.
2. **`attention_hours_text`** (free text, panel-editable): what the bot
   TELLS buyers about when they'll get a human response — independent of
   the gate above, so it can read naturally even for an irregular schedule:
   ```
   PUT /api/ml-bot/config/attention_hours_text
   {"valor": "de lunes a viernes de 9 a 18hs y sábados de 9 a 13hs", "tipo": "string"}
   ```
   Flows into two places:
   - The LLM's `business_vars` (`context_builder.load_business_vars`), so a
     real bot answer can reference it naturally.
   - The `{attention_hours}` placeholder inside `warm_fallback_template`,
     resolved at fallback-render time (`drafting_service._build_fallback_message`):
     replaced with the configured text when set; cleanly removed — along with
     its immediate surrounding whitespace, never a double space or an orphan
     `" ."` — (never a literal `"{attention_hours}"`, never a crash) when
     absent/empty. Braces inside the configured text itself (e.g. a stray
     `"{"` from a typo) are escaped before substitution and never crash
     rendering. Recommended: write the template so the placeholder forms a
     self-contained clause (e.g. `"Escribinos {attention_hours} y te
     respondemos."`) so it still reads naturally when the value is unset.

### Permissions

`ml_bot.ver` (view the panel / `GET /questions`), `ml_bot.responder` (act on
questions), `ml_bot.on_off` (toggle), `ml_bot.config` (config + examples
CRUD).

### Interpreting Failed Rows

- `failed` at drafting: an unexpected error (bug, DB error) after exhausting
  the bounded retry budget — check drafting_service logs, retry is manual
  (edit + publish-now from the panel). An LLM/provider or schema-parse
  error does NOT produce `failed` — it routes to the `waiting` warm
  fallback message instead (`answer_source=fallback`).
- `failed` at publish: CAS conflict or ML API error — the panel's
  publish-now action re-runs the publish pipeline for that row.
- `taken_over` / `pending_morning`: awaiting a human operator, not a bug.

### Known Limitations (accepted, tracked as follow-ups)

- Cursor tracking uses `NULL`/`''` interchangeably in one ingestion path —
  low-risk collision, not yet unified.
- Single ML account per environment (no multi-account support).
- No standalone `GET /toggle-status`; reading bot on/off currently requires
  `ml_bot.config` in addition to `ml_bot.on_off`.
- Panel status filter accepts a single value (no multi-status/OR filter).
- The soft denylist warning on manual edits does not block human-authored
  content — it is advisory only, by design.

### Escalation

- Owner: ML Bot maintainer.
- Escalate if data mismatch persists after one controlled backfill.

---

## 4) Deploy Notifications (wabot / WhatsApp)

### Overview

`deploy.sh` announces itself to the internal WhatsApp group through the wabot
service: one message right before the backend restarts, one when it finishes. Sending is
best-effort via `scripts/notify-wabot.sh`, which always exits 0 — a WhatsApp
outage can never break or delay a deploy.

Messages sent:

| Moment | Content |
| --- | --- |
| Heads-up (`--minutes N` only) | A deploy is coming in ~N minutes; the app may be unresponsive |
| Right before the backend restart | The app may not respond for ~`RESTART_ETA_MIN` min, "we'll tell you when it's up". Nothing is sent earlier: during the pull, the migrations and the build the app works normally |
| Start (`--skip-backend` only) | Only the frontend is updated, estimated duration |
| End (OK) | Backend confirmed up via health check, real duration, and — only when the frontend was rebuilt — the Ctrl+Shift+R reminder |
| End (degraded) | Deploy finished but `/health` never answered; tells people **not** to use the app yet |
| Failure / Ctrl+C | Which step it died on and how long it ran, so nobody waits for an "it's up" that will never arrive |
| Vetoed from the group (`--minutes` only) | Someone replied `stop`; nothing was touched and the deploy exited 75 |
| Cancelled during the heads-up wait | Nothing was touched and the announced deploy is off — cancelling before any work started must not read like a half-applied deploy |

### The Panic Button (`stop`)

During a `--minutes N` window anyone in the ops group can reply `stop` and the
deploy aborts **before** touching the repo or any service. `stop` is the only
command the bot listens to: it can cancel an announced deploy and nothing else,
so being in the group is the whole authorization model.

| Behaviour | Detail |
| --- | --- |
| Match | The whole message, trimmed, case-insensitive. "no pares el stop" does **not** veto |
| Where | The ops group only. A DM to the bot is ignored |
| Which deploy | The most recent still-live announcement. Each one carries its own id and TTL, so a `stop` cannot hit yesterday's or tomorrow's deploy |
| Once the window closes | The bot answers `Ese deploy ya arrancó, no se puede frenar.` — it never claims to have stopped something already running |
| Nothing announced | `No hay ningún deploy anunciado ahora mismo.` |
| After a veto | Single-shot. Nothing reschedules itself; re-run `./deploy.sh` by hand |

Exit codes, so a log tells you what actually happened:

| Code | Meaning |
| --- | --- |
| `75` | Vetoed from the group. Nothing was touched |
| `130` | Ctrl+C during the wait. Nothing was touched |
| `1` | The deploy genuinely failed; the message names the step |

#### If you see the red "NO SE PUEDE CONSULTAR EL FRENO" banner

wabot is not answering, so the deploy **keeps going** — that is deliberate: a
wabot outage must never block deploys, the same rule the notifications follow.
But the group already saw the announcement and believes their `stop` works, so
the banner repeats on every failed poll. Ctrl+C if you would rather play it safe,
then check the service (`ssh wabot 'systemctl status wabot'`).

#### Emergency deploys that cannot be stopped

```bash
./deploy.sh --minutes 5 --unstoppable
```

Announces and waits exactly the same, but no polling happens and the group
cannot veto it. The announcement says so in plain words, and a `stop` gets an
explicit refusal — an announcement that looked stoppable while quietly ignoring
`stop` would be worse than having no panic button at all.

#### Known limitation

A `stop` sent inside an ephemeral, view-once, or edited message is **not seen**.
Only plain text messages are read. This fails towards "the deploy goes ahead",
so a veto that must land should be sent as an ordinary message.

### Announcing a Deploy in Advance

```bash
./deploy.sh --minutes 5     # heads-up now, deploy starts 5 minutes later
```

`--minutes N` sends the heads-up message, then polls wabot every 10s
(`VETO_POLL_SECONDS`) until the window closes, so a `stop` from the group is
picked up within seconds. `--minutes=N` works too. A non-numeric value exits
before anything is announced.

The announcement goes through `scripts/announce-deploy.sh`, which both sends the
message and registers the deploy id wabot will hold the veto against; the poll
goes through `scripts/check-deploy-veto.sh`, whose exit codes are `0` proceed,
`10` vetoed, `20` cannot tell. The verdict travels in the HTTP status code, never
in the JSON body, because `jq` is optional on this host and a body parser that
guesses wrong would run a deploy somebody asked to stop.

### Required Setup on the Server (one time)

Without `WABOT_TOKEN` the helper logs a warning to stderr and sends nothing.
The deploy still succeeds, so a missing token fails **silently** from the
group's point of view. Verify it after any server rebuild.

The token lives in the project's own `.env`, which is where the wabot contract
says the caller's token belongs. Resolution order, first hit wins:

| # | Source | Use it when |
|---|---|---|
| 1 | `$WABOT_TOKEN` in the environment | One-off runs and overrides |
| 2 | `<project>/.env` | **Default for this deploy** |
| 3 | `<project>/backend/.env` | The token already lives with the backend config |
| 4 | `/etc/wabot-client.env` | Callers outside the project tree (cron in another path) |

Only the `WABOT_*` keys are read out of those files — they are never sourced,
so the DB credentials and third-party tokens sitting next to them never enter
the helper's environment.

```bash
# Read the current token from the service itself — never copy it between docs
ssh wabot 'grep WABOT_TOKEN /etc/wabot.env'

# Add it to the project .env on the deploy host (192.168.1.219)
cd /var/www/html/pricing-app
printf "WABOT_URL=http://192.168.1.232:3000\nWABOT_TOKEN='<value>'\nWABOT_TIMEOUT=8\n" >> .env

# Confirm the helper reaches the service.
# Invoke it through `bash`: the repo versions .sh files as 100644, so the file
# arrives from git without the executable bit and `./notify-wabot.sh` would fail.
bash scripts/notify-wabot.sh "prueba de deploy notifications"
```

If the token is missing the helper prints **every path it looked at**, so a
token sitting in the wrong file is visible immediately instead of looking
identical to no token at all:

```
notify-wabot: WABOT_TOKEN not set, skipping. Looked in: $WABOT_TOKEN,
  /var/www/html/pricing-app/.env (readable, no WABOT_TOKEN key)
  /var/www/html/pricing-app/backend/.env (readable, no WABOT_TOKEN key)
  /etc/wabot-client.env (not readable)
```

Only `192.168.1.219`, `192.168.1.228` and `192.168.1.230` are allowed through
the firewall to wabot (TCP 3000). From any other host the call times out and
the helper prints `unreachable (timeout or firewall)`.

### Tuning

| Variable | Default | Purpose |
| --- | --- | --- |
| `RESTART_ETA_MIN` | `2` | Minutes without answer announced right before the backend restart |
| `DEPLOY_ETA_MIN` | `5` | Estimated minutes announced at the start of a `--skip-backend` deploy |
| `HEALTHCHECK_URL` | `https://pricing.gaussonline.com.ar/health` | Polled to confirm the backend is really up |
| `HEALTHCHECK_TIMEOUT` | `120` | Seconds to wait before declaring the backend degraded |

Do **not** point `HEALTHCHECK_URL` at `http://192.168.1.219:8000/health`: that
path is not mounted on the raw backend port and answers 404, which would
report a permanent false outage.

Use `./deploy.sh --no-notify` for test or repeated deploys so the group is not
spammed.

### Frontend Build: Memory and the `dist` Swap

**Incident, 2026-11-22 (04:31-05:33 UTC):**
- The OOM killer killed `vite build` twice: exit 137, after `rendering chunks...`.
- Old services were holding ~9 of the server's 16 GB.
- Vite empties its `outDir` when it starts, and the `outDir` was the published `frontend/dist`, so the site was down until a build finished.

**How the deploy builds now:**

- **Build into `dist.new`, publish only on success.** `dist` keeps serving the previous version during the whole build. After a build that exits 0 and leaves `dist.new/index.html`, `dist.new` and `dist` are swapped atomically with `mv --exchange` (coreutils >= 9.5). Older coreutils fall back to two renames in a row. The previous build stays in `dist.prev`.
- **A failed build never touches `dist`.** On an OOM, a heap error or Ctrl+C, the failure message says "El frontend publicado no se tocó". Whatever the build left is in `dist.new`, and the next build empties it.
- **Check memory first.** `MemAvailable` is checked before `git pull`, migrations or `dist`:
  - Below `BUILD_MIN_FREE_MB`, the deploy is cancelled. The group is told "No se tocó nada", and the terminal lists the five biggest processes by RSS.
  - It is checked again right before the build, because memory can drop during `pip` or migrations. A failure there stops before the build, with `dist` intact.
- **Smaller peak.** Node's heap is set to the free memory minus a reserve. Since 2026-12-14 the build minifies with esbuild (`vite.config.js`, `src/buildMinify.js` strips `console.*` and `debugger`); before, terser ran as a pool of worker threads, each with its own heap, capped at 2 by `BUILD_TERSER_WORKERS`.

**Measured peaks.** These are summed RSS of the whole process tree, on Node 24.22.1 with the same lockfile. The terser rows are history (2026-11-22, xenon).

| Terser workers | Node heap | Peak RSS | Time |
| --- | --- | --- | --- |
| 11 (vite default on 12 CPUs) | default (~4288 MB) | ~8.0 GB | 76 s |
| 4 | default | ~6.1 GB | 72 s |
| 2 | 3072 or 4096 MB | ~5.8 GB | 83 s |
| 2 | 2560 MB or less | build dies: heap out of memory | — |
| esbuild, no terser (CT109, 2026-12-14; terser x2 there: ~6.5 GB, 2m21s) | 4096 MB | ~4.7 GB | 1m22s |


| Variable | Default | Purpose |
| --- | --- | --- |
| `BUILD_MIN_FREE_MB` | `6600` | `MemAvailable` needed to build. Never lower than the reserve plus the smallest working heap (3072 MB): a lower value is raised to that |
| `BUILD_MAX_HEAP_MB` | `4096` | Cap of Node's `--max-old-space-size` for the build |
| `BUILD_MEM_RESERVE_MB` | `3500` | Available memory left out of the heap: ~2.8 GB the build uses outside it, plus a margin |

**If the deploy is cancelled for memory:**
1. Look at the listed processes: old or hung services, stale `vite` or `node` processes.
2. Free the memory.
3. Run `./deploy.sh` again.

Lowering `BUILD_MIN_FREE_MB` only moves the failure into the build, and `dist` stays safe there too.

**To roll the frontend back by hand:**

```bash
cd frontend && mv -T --exchange dist.prev dist
# coreutils < 9.5 (no --exchange): mv dist dist.bad && mv dist.prev dist
```

### Backend Restart: How Long Pricing Is Down

Pricing is down only between the stop of pricing-api and its first answer. Measured on the five deploys of
2026-12-18 to 2026-12-22: 122 s each, 90 s stopping and 32 s starting.

- **Stop.** uvicorn waits for every open connection and for the work left behind an answer already sent
  (`BackgroundTasks`), and only then closes. Two things held it until systemd killed it:
  - The live-update (SSE) streams never ended by themselves. They end on SIGTERM since 2026-12-23 (`app/core/sse.py`).
  - The ML activity drain behind `POST /ml-ventas-ops/activity/ping` runs almost all the time: in the first stop with
    the streams fixed (2026-12-23), three processes closed in 1 s and the one draining took 37 s. It now asks
    `app/core/shutdown.py` between its calls to ML and stops there. The cursor does not move past the page in progress,
    so the next drain asks for it again; an order is never stored without the payments it came with.
  - A new long `BackgroundTasks` that can resume later has to ask `raise_if_stopping()` between two steps too.
- **Limit of the stop: 60 s** (`TimeoutStopSec` in the pricing-api drop-in), a safety net: every request in progress may
  finish. It is not lower on purpose: in 14 days of logs, 649 writes that succeeded took over 15 s and the longest took
  57 s. uvicorn's `--timeout-graceful-shutdown` is not used: it cancels the request while its thread may still be
  writing to the database. `deploy.sh` says the limit before it waits, and how long the stop took.
- **What still can take long:** a supplier order being read by Gemini (its job is marked as failed after 45 minutes if
  it is killed, and can be retried), and `sync_sale_orders`, which every 10 minutes keeps one process from noticing the
  signal for some seconds (5 s in that same stop).
- **Workers** (pricing-worker, pricing-worker-ml) do not wait: 6 s and 3 s in that deploy.
- **Start.** Importing the app takes about 15 s. Generating the OpenAPI document, which the MCP tool catalog needs,
  took each worker another 15 s. `deploy.sh` now generates it once before the restart, into
  `backend/.openapi-cache.json` (`app/core/openapi_cache.py`).
  - The file names its commit. If it is missing, broken or from another commit, the worker generates the document
    itself: a slower start with the right document.
  - A failure to generate it only warns, and the deploy goes on.
  - **Known limit:** the file is matched by commit only. After editing code on the server without committing, or
    updating dependencies, a restart by hand (without `deploy.sh`) serves the previous document, in the MCP tool list
    and the API docs. Run `rm backend/.openapi-cache.json` before that restart; `deploy.sh` always builds it again.

### Service Memory Limits

The apps CT has 24 GB (it had 16 GB when these limits were set). Before them, after 3 days of
uptime, pricing-api (4 uvicorn workers) held 6.5 GB and the frontend build was OOM-killed
(2026-11-22). The root cause, which requests make the workers keep that memory, is a separate
fix. These limits are only the safety net under it.

**What the repo sets.** One drop-in per service, `deploy/systemd/<unit>.service.d/memory.conf`:

| Service | Real peak seen | `MemoryHigh` | `MemoryMax` | On OOM kill |
| --- | --- | --- | --- | --- |
| pricing-api | 6.5G (76 h up); 4.2-4.3G after 7-43 h | none, on purpose | 8G | one worker dies, uvicorn starts a new one (`OOMPolicy=continue`) |
| pricing-worker-ml | 2.4-2.7G in every run | 3.5G | 4G | the process dies, `Restart=always` starts it |
| pricing-worker | 0.33-0.35G | 1G | 1.25G | the process dies, `Restart=always` starts it |
| pricing-worker-jobs | not measured yet | none, until it is measured | 4G | one job dies and is retried (`OOMPolicy=continue`) |

- **Peaks:** they come from the "memory peak" line systemd logs when it stops a service
  (`journalctl _PID=1 | grep "memory peak"`) and from the cgroup's `memory.peak`.
- **The rule:** a limit that kills or stalls the API under normal load is worse than none. Every limit
  sits above the highest real peak: pricing-api's `MemoryMax` is 1.5G above it, and the workers' `MemoryHigh`
  is at least 25% above theirs.
- **Budget:** the four `MemoryMax` add up to 17.25G. The other services on the CT peaked at about
  2.4G (journald 1.3G, ml-webhook, gbs), so the total fits the 24G CT. That holds outside a deploy:
  the frontend build (about 5.8G) needs its own room, and the build's memory check covers it
  ("Frontend Build: Memory and the `dist` Swap").
- **`MemoryHigh`:** above it the kernel throttles **every** process of the service. There is no swap,
  so memory the service keeps cannot be reclaimed, and the service can stay slow for a long time
  without being killed. That is why pricing-api has none: there, losing one worker at `MemoryMax`
  is the better failure. For the workers, which run in the background, being slow is acceptable.
- **`MemoryMax`:** above it the kernel OOM-kills the largest process of the service.
- **Every drop-in also sets:**
  - `Environment=MALLOC_ARENA_MAX=2`. glibc gives allocating threads their own heap arena (up to 8 per
    CPU), and FastAPI runs sync endpoints in a 40-thread pool, so each worker keeps many half-empty
    arenas after heavy requests.
  - `Restart=always`, which the live units already had.
- **pricing-api also sets `MALLOC_MMAP_THRESHOLD_=1048576`** (same `Environment=` line).
  - **Why:** each time glibc frees a large block it raises its mmap threshold, up to 32 MB. The next
    multi-MB buffers, such as a full Envíos Flex list or an export, then land in the per-thread heaps
    and stay there.
  - **What the fixed 1 MB threshold does:** every block above 1 MB comes from mmap and goes back to the
    OS when it is freed.
  - **Measured on the real endpoint:** 4 concurrent 17 MB `GET /api/etiquetas-envio` on a prod copy
    kept +58 MB with `MALLOC_ARENA_MAX=2` alone, and +19 MB with the fixed threshold.
  - **The workers do not get it:** there is no measured gain for them, and their memory plateaus
    instead of growing.

**How they are applied.**
- **Every deploy that restarts the backend** (not `--skip-backend`):
  - it copies each drop-in that differs to `/etc/systemd/system/<unit>.service.d/`;
  - if it copied anything, it runs `systemctl daemon-reload`;
  - the restarts that follow apply the new values.
- **Drop-ins, not whole units:** the live units differ from the copies in `deploy/systemd/` (paths,
  the `tz.conf` drop-in), and a drop-in only overrides the keys it sets.
- **Units missing on the server:** they get a warning and nothing is installed. The deploy never
  creates or enables a unit.
- **A copy that fails** only warns: the service keeps its previous settings.
- **Removing a drop-in from the repo** does not remove it from the server:
  `rm /etc/systemd/system/<unit>.service.d/memory.conf && systemctl daemon-reload`, then
  restart the unit.

**Check them on the server:**

```bash
systemctl show pricing-api -p MemoryHigh -p MemoryMax -p OOMPolicy -p Environment
cat /sys/fs/cgroup/system.slice/pricing-api.service/memory.{current,peak,events}
```

`memory.events` counts `high` (throttling) and `oom_kill`. A growing `high` means the service
lives at its soft limit: look for the cause, and do not just raise the limit.

**Measured effect of `MALLOC_ARENA_MAX=2`** (local, synthetic). The stack is the prod-pinned
fastapi 0.139.0, uvicorn 0.50.2 and Python 3.11, with 2 workers. A sync endpoint builds and
serializes an export of 75k-225k row dicts, and each round fires 40 concurrent requests. The number
is the summed RSS of the workers:

| Run | Start | Round 1 | Round 3 | Round 6 | Idle 20 s later |
| --- | --- | --- | --- | --- | --- |
| default, 1st | 103 MB | 1150 MB | 1595 MB | 1733 MB | 1732 MB |
| default, 2nd | 93 MB | 961 MB | 1546 MB | 1680 MB | 1678 MB |
| `MALLOC_ARENA_MAX=2`, 1st | 93 MB | 524 MB | 601 MB | 680 MB | 678 MB |
| `MALLOC_ARENA_MAX=2`, 2nd | 92 MB | 407 MB | 566 MB | 535 MB | 534 MB |

- **Default:** it climbs with every round and gives nothing back when idle. That is the same pattern
  as prod, where every worker keeps its heaviest request.
- **With the cap:** it plateaus at about 0.5-0.7 GB, roughly 60-70% less, and the response sizes are
  the same.
- **What this does not show:** the workload is synthetic, so it says nothing about how much the
  real endpoints keep.
- **Latency and throughput:** fewer arenas means more lock contention between allocating threads, so
  this was measured with the same load. The runs were interleaved (default, 2, 4, then again), 3 per
  value. Each run is 240 requests: 6 rounds of 40 concurrent requests on 2 workers, so the requests
  queue, and the latency includes that wait.

| `MALLOC_ARENA_MAX` | p50 (3 runs) | p95 (3 runs) | req/s (3 runs) | Mean p95 | Mean req/s | RSS at the end |
| --- | --- | --- | --- | --- | --- | --- |
| unset (default) | 16.81 / 17.17 / 20.77 s | 24.58 / 23.51 / 30.21 s | 1.98 / 1.90 / 1.59 | 26.10 s | 1.82 | 1737-1848 MB |
| 2 | 16.63 / 16.24 / 20.46 s | 23.97 / 26.72 / 26.96 s | 2.00 / 1.98 / 1.69 | 25.88 s (-1%) | 1.89 (+4%) | 586-638 MB |
| 4 | 21.97 / 17.32 / 19.58 s | 28.19 / 27.10 / 28.13 s | 1.67 / 1.89 / 1.72 | 27.81 s (+7%) | 1.76 (-3%) | 792-914 MB |

- **`MALLOC_ARENA_MAX=2`** costs nothing measurable: p95 and req/s stay within run-to-run noise (the
  third round of every value was slower, from the machine). Memory drops to about a third.
- **`=4`** keeps more memory and is no faster on this load.
- **After the deploy**, still compare the API's p95 with the week before. The real endpoints mix DB
  waits and CPU differently from this test.

**Adding `MALLOC_MMAP_THRESHOLD_=1048576`** (same load, interleaved, 3 runs each, both with
`MALLOC_ARENA_MAX=2`):

| Setting | p50 (3 runs) | p95 (3 runs) | req/s (3 runs) | Mean p95 | Mean req/s | RSS at the end |
| --- | --- | --- | --- | --- | --- | --- |
| `MALLOC_ARENA_MAX=2` | 13.99 / 12.93 / 13.49 s | 18.40 / 16.67 / 17.79 s | 2.32 / 2.54 / 2.37 | 17.62 s | 2.41 | 495-669 MB |
| + `MALLOC_MMAP_THRESHOLD_=1048576` | 13.22 / 12.80 / 14.14 s | 18.07 / 16.37 / 17.01 s | 2.33 / 2.41 / 2.40 | 17.15 s (-3%) | 2.38 (-1%) | 392-411 MB |

- **Cost:** p95 and req/s stay within run-to-run noise, far from the 10% threshold.
- **Memory:** the workers end about 25% lower, and they vary less between runs.
- **Absolute times:** they are lower than in the table above because this was a different session on
  the same machine. Compare the rows of each table with each other, not across tables.

### First Deploy After `deploy.sh` Itself Changed

`deploy.sh` runs `git pull` on itself while bash is still reading it, so the
running (old) copy can be cut short mid-execution — silently, with no error.
Whenever a deploy brings a new `deploy.sh`, pull first and deploy second:

```bash
cd /var/www/html/pricing-app
git pull            # updates deploy.sh on disk BEFORE bash starts reading it
./deploy.sh         # the internal pull is now a no-op, nothing gets rewritten
```

Skipping this can end the deploy right after the pull: no build, no backend
restart, and no notification. Tracked in `docs/tech-debt-ledger.md`.

### `git pull` Refuses to Touch `deploy.sh`

```
error: Your local changes to the following files would be overwritten by merge:
        deploy.sh
```

Usually **not** a content change: the repo versions `deploy.sh` as `100644`,
but on the server it was made executable to run it as `./deploy.sh`. With
git's default `core.fileMode=true` that mode difference counts as a local
modification. Confirm before touching anything:

```bash
cd /var/www/html/pricing-app
git diff -- deploy.sh              # empty output = only the mode differs
git diff --summary -- deploy.sh    # shows "mode change 100755 => 100644"
```

If the content diff is empty, stop tracking the mode in this clone — it is
the permanent fix and loses nothing:

```bash
git config core.fileMode false
git pull
```

If the content diff is **not** empty, someone edited the script on the server.
Save that first (`cp deploy.sh /root/deploy.sh.server`), review the diff, and
port anything worth keeping into the repo instead of discarding it. Never
`git reset --hard` or `git checkout -- .` before reading that diff.

### Quick Checks

```bash
# Is the WhatsApp session linked? 200 = ok, 503 = not linked (self-heals)
curl -s http://192.168.1.232:3000/health

# Deploy silent but succeeding? The reason is on stderr
cat /etc/wabot-client.env >/dev/null && echo "token file present"
```

### Escalation

- `503` on `/health`: the WhatsApp session is reconnecting. It recovers on its
  own; do not retry in a loop.
- Persistent `503` or `state: "qr"`: the session needs a manual QR re-scan on
  the wabot LXC (`ssh wabot`). Deploys keep working meanwhile.

---

## 5) Gentle AI Review Blocked Across Git Worktrees

### Context

This repo is developed from multiple Git worktrees (`pricing-app`,
`pricing-app-2` … `pricing-app-7`, plus ad-hoc ones). They all share a
single Git common dir, and therefore a single Gentle AI review store at
`<main-worktree>/.git/gentle-ai/`. Several editor instances routinely run
at once, one per worktree. Observed 2026-08-04: 3 live instances, 41
review lineages in the shared store.

### Symptoms

- `gentle-ai review validate` fails with `receipt_ambiguous`.
- `gentle-ai review validate` fails with `scope-changed` on a candidate
  that was already approved.
- `gentle-ai review capture-result` fails with
  `repository_context_capture_failed`, leaving the lineage in `reviewing`
  with no captured result.

### Quick Checks

```bash
# Which worktrees exist and where they point
git worktree list

# Live editor instances and their working directory
for p in $(pgrep opencode); do echo -n "$p "; readlink /proc/$p/cwd; done

# Lineages in the shared store
ls -1 <main-worktree>/.git/gentle-ai/review-transactions/v2/
```

### Known Causes and Fixes

**`receipt_ambiguous` — several worktrees hold terminal receipts.**
Confirmed. The gate cannot pick a receipt on its own. Always pass the
lineage explicitly:

```bash
gentle-ai review validate --gate pre-commit --lineage <lineage-id>
```

**`scope-changed` — a live CodeGraph index inside the reviewed worktree.**
Confirmed. `.codegraph/` holds a multi-hundred-MB SQLite database whose
watcher rewrites it every few minutes. Because the projection includes
intended-untracked paths, the frozen candidate is invalidated mid-review
and an already-approved receipt is lost. Remove `.codegraph/` from a
worktree before starting a review there, or keep the index out of
worktrees used for delivery.

**`scope-changed` — the candidate is empty, not broken.** Confirmed
2026-08-13 in a worktree with no `.codegraph/` at all, so the cause above
did not apply. After committing a `projection=workspace` review the tree
is clean, so the default projection has nothing to compare: it reports
`base_tree == candidate_tree` and `paths: []`. The receipt is fine. Pass
the base explicitly and route from the transition it returns:

```bash
gentle-ai review status --contract gentle-ai.review-integration/v2 \
  --base-ref origin/main --gate pre-pr --next-transition
```

That reports `applicability: current_target`, `receipt: present`, and the
exact `validate` command that returns `allow`.

**`scope-changed` — the receipt covers less than the PR delivers.**
Confirmed 2026-08-13. Reviewing a multi-commit range and then adding
another commit on top leaves the range covered by two chained receipts
and none matching the live gate target, so the gate refuses. This one is
the gate being right: do not force it. Rebasing onto the current `main`
produced a fresh target and `fresh_target_ready`, and a single full-range
review then passed both `pre-push` and `pre-pr` — no recovery
authorization was needed, even though status had been asking for one.

**`repository_context_capture_failed` — recovery procedure established.**
Superseded the earlier "cause NOT established" note. The root cause is
still unknown, but recovery is now known and worked first try on
2026-08-13: do NOT relaunch based on the error text. Re-query negotiated
status, and relaunch the lens reviewer only if the fresh `next_transition`
reoffers the exact same bound slot — identical `lineage`,
`expected-revision`, `target`, `repository-context`, `lens`, `order` and
`subject-hash`. If status instead reports the capture as already
committed, continue without relaunching. The preserved `rinc1_…` result is
not reusable: the same result cannot be re-admitted.

### `--base-ref` is blind to the working tree

Confirmed 2026-08-13, and this one can ship unreviewed code. `--base-ref`
pins the projection to base-against-HEAD, meaning **committed** content.
With uncommitted changes in the tree, status can report `receipt: present`
and `approved_receipt_ready` while describing the OLD content. Trusting it
and committing delivers unreviewed lines under a receipt that never saw
them.

Always confirm the authority is looking at your actual work:

```bash
# What status says it is reviewing
gentle-ai review status --contract gentle-ai.review-integration/v2 \
  --base-ref origin/main --next-transition   # read current_candidate_tree

# What your tree actually is
git add -A && git write-tree && git reset
```

If those two trees differ, status is not looking at your changes. Drop
`--base-ref` to get the workspace projection, which does see them.

### A fast-moving `main` invalidates full-range receipts

Confirmed 2026-08-13: four PRs merged into `main` during a single working
session. A full-range (`base-diff`) review binds the receipt to the base
tree, so every `main` advance changes the target and expires it. Reviewing
the workspace change and pushing promptly is more robust. When a single
receipt over the whole PR range is genuinely required, rebase and review
immediately before pushing, not hours earlier.

### Do NOT assume a queue is missing

The store lock at
`<main-worktree>/.git/gentle-ai/review-transactions/v2/LOCK` is advisory
and tolerates a dead owner. Verified on 2026-08-04: PIDs 1714802 and
1728186 both appeared as lock owners while already dead, the file
persisted, and the owner PID kept rotating; reviews completed
successfully in the same window. Do not serialize work or delete the lock
based on its contents alone — always check owner liveness first
(`ps -p <pid>`).

### Safe Mitigation

- Prefer running one review at a time per repository when practical, but
  do not treat that as a fix — it is noise reduction, not a root cause.
- Never hand-edit files under `.git/gentle-ai/`. Use the supported
  subcommands (`review status`, `review recover`, `review abandon`,
  `review reclaim`) and read their `--help` first.
- Never chain a push behind a pipe that filters gate output. `validate ...
  | rg '"result"' && git push` pushes even when the gate says
  `invalidated`, because the exit code belongs to `rg`, not to the gate.
  Read the gate result, then push as a separate step. Hit on 2026-08-13.
- Route only from the `next_transition` a status query returns. When a gate
  refuses, re-query status instead of improvising a flag: on 2026-08-13 the
  refusals were resolved by an explicit `--base-ref` and by a rebase, and
  the `recovery_authorization_required` state that status kept reporting
  turned out not to need a maintainer override at all.
- If a lineage is stuck with no captured result and cannot be recovered,
  abandon it and start a fresh review rather than forcing the gate.

### Escalation

- Owner: repository maintainer.
- Escalate upstream to `Gentleman-Programming/gentle-ai` when a failure is
  reproducible and the consumer workflow stays blocked. Scrub absolute
  paths, hostnames, usernames and tokens before filing.

## 6) Pricing Worker (generic LISTEN/NOTIFY worker)

`pricing-worker.service` is a generic, systemd-managed worker (`python -m
app.workers.run`, ventas-ml-rediseno design D4) — a dedicated process that
drains a Postgres-backed job queue via `LISTEN`/`NOTIFY` plus a safety poll.
No cron. PR2 ships the runtime with an EMPTY handler registry (idle,
correctness-neutral); PR3 registers the first real handler
(`order_metrics.drain`).

### Install / enable (owner task — see `openspec/changes/ventas-ml-rediseno/tasks.md` PR2.T9 / PR3.T10)

```bash
cp deploy/systemd/pricing-worker.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now pricing-worker
systemctl status pricing-worker
```

The unit's `User`, `Group`, `WorkingDirectory`, `EnvironmentFile` and the
venv path in `ExecStart` mirror the live `pricing-api.service`
(`www-data`, `/var/www/html/pricing-app/backend`). Check them against
`systemctl cat pricing-api` before installing on a host laid out
differently: systemd reports a wrong path or a missing user as the
unhelpful `Job for pricing-worker.service failed because of unavailable
resources or another system error`, with nothing in the journal about the
real cause.

**Do not install/enable before PR3 merges and deploys.** PR2 alone has an
empty registry and nothing enqueues into `ml_order_metrics_dirty` yet, so
enabling it earlier is harmless but pointless; PR3.T10 is the actual
install gate once the queue has real producers/consumers.

### `DATABASE_URL_DIRECT`

The worker's `LISTEN` connection MUST bypass PgBouncer (transaction mode
does not support `LISTEN` — the session is not pinned to one backend). Set
`DATABASE_URL_DIRECT` in the backend `.env` to a direct PostgreSQL DSN (not
through PgBouncer). If unset, the worker logs a WARNING and runs in
`poll_only` mode: correctness is unaffected (the safety poll still drains
the queue), but wake latency degrades from sub-second to the poll interval
(default 5s).

### Health

`GET /api/ml-ops/order-metrics/health` (permission `ml_ops.ver`) reports
`worker_alive`, `queue_depth`, `listener_mode` (`'notify'` vs `'poll_only'`)
and `worker_heartbeat_at`.

Two different "missing" figures live in that response, and confusing them
hides an empty backfill behind a clean-looking number:

- `missing_metrics_count` (top level) counts orders with NO
  `ml_order_metrics` row at all, excluding parked ones. **This is the
  figure the production gate reads**: it must reach 0 before the stored
  values can be trusted.
- `last_divergence.missing_count` comes from the divergence scan, which
  only inspects orders that ALREADY have a row. On an un-backfilled
  database it reads 0 while nothing has been computed.

**`last_divergence.divergent_count=0` only means anything when
`last_divergence.complete=true`.** A single divergence run is bounded by
the handler's own 30s deadline and cannot inspect ~77k orders in one pass
— it resumes from a persisted cursor across runs (daily wake, or repeated
`POST /divergence/run`) and only sets `complete=true` once a full lap has
traversed the whole table since it last wrapped around. `complete=false`
(or a summary written before this field existed, which reads as missing)
means the run only checked a slice — trigger it again and re-check before
trusting the number.

**The divergence handler now advances on its own, no clicking required.**
While the last lap is `complete=false`, `order_metrics.divergence` also
becomes due every 2 minutes (`CATCH_UP_INTERVAL` in
`app/workers/handlers/order_metrics.py`), on top of its plain daily 04:00
America/Argentina/Buenos_Aires slot — still no cron, driven by the same
worker safety poll/`LISTEN` loop as everything else. Once a lap finishes
(`complete=true`), it falls back to the plain once-a-day slot. `POST
/order-metrics/divergence/run` still exists for an immediate nudge (e.g. to
kick off the very first lap without waiting for 04:00), but repeatedly
clicking it to make progress on a big backlog is no longer necessary.

Parked orders (`attempts >= 5`) are never in either figure: they are
reported separately as `poisoned_count` / `poisoned_orders`. `poisoned_
count` is always the TRUE total; `poisoned_orders` is a SAMPLE capped at
50 entries for the UI list, so `poisoned_count` can read well above 50
while the list only shows the first 50 — read the count, not the list
length, to size the backlog. A gate review must still look at the sample
list explicitly for the `last_error` detail: those orders failed five
times and nothing will retry them until a real input write arrives.

### Métricas ML board: reading the persisted sale lines (`ml_sale_lines`)

The board used to derive its per-sold-line base (`sales.sale_lines`, `sales.last_sales`) on
every request: groups x orders x items x frozen costs x metrics with two window functions,
about half of a 1 s request. `order_metrics.drain` now writes that base into `ml_sale_lines`
in the same transaction that stores an order's metrics, and the board reads it when
`METRICAS_SALE_LINES_ENABLED` is on (default OFF; OFF is the old behaviour, byte for byte).

**Steps, in order**

1. Deploy the release and migrate (creates the empty table):
   `cd backend && alembic upgrade head`.
2. Do nothing else: the release bumps `CURRENT_FORMULA_VERSION` to 5, so
   `order_metrics.reconcile` (every 10 minutes) enqueues every order at the low `reconcile`
   priority and `order_metrics.drain` rewrites its metrics and lines. Live work is claimed
   first. At ~25 orders/s about 85k orders take ~1 hour (a little more than a plain
   recompute: the lines add ~2-5 ms per order). Deploy outside the peak.
3. Watch the backfill (any of these):
   - `GET /api/ml-ops/order-metrics/health` (needs `ml_ops.ver`):
     `curl -s -H "Authorization: Bearer $TOKEN" https://<host>/api/ml-ops/order-metrics/health | jq '{queue_depth, stale_formula_count, missing_metrics_count, poisoned_count, sale_lines_ready, last_divergence}'`
     `stale_formula_count` falls to 0 as the backfill drains; `sale_lines_ready` turns `true`
     when it is 0 AND no order lacks metrics AND none is parked.
   - SQL: `SELECT formula_version, count(*) FROM ml_order_metrics GROUP BY 1;`
     `SELECT reason, count(*) FROM ml_order_metrics_dirty GROUP BY 1;`
     `SELECT count(*) FROM ml_sale_lines;` (~ one row per sold item line, ~100k).
4. Check the divergence report. Run a lap (`POST /api/ml-ops/order-metrics/divergence/run`,
   needs `ml_ops.gestionar`; it also runs daily at 04:00 and every 2 minutes while a lap is
   unfinished) and wait for `last_divergence.complete = true`. Then
   `last_divergence.lines_divergent_count` should be 0, or fall to 0 on the next lap (the
   mismatches are re-enqueued, which is the self-heal). `lines_divergent_count` is the real
   signal. The queue only shows re-enqueues still pending; it empties as the drain
   recomputes them, so an empty result does not mean the lap found nothing:
   `SELECT order_id FROM ml_order_metrics_dirty WHERE reason = 'divergence';`
5. Flip the flag: set `METRICAS_SALE_LINES_ENABLED=true` in the API's environment and
   restart the API (the board reads it per request from the settings). Turning it OFF again is
   the same change in reverse; nothing else needs undoing.

**Why `sale_lines_ready` must be true first.** An order with no stored metrics (not yet
computed, or parked after repeated failures) has no persisted lines, while the live derivation
still counts its units. With the flag on those orders would drop out of the board's units, last
sale and ageing. `poisoned_orders` in the health response lists the parked ones; an input write
to an order un-parks it.

**What the table holds.** One row per sold item line, as `sale_lines` derives it with the
recompute queue ignored; the board applies the queue at read time (an order being recalculated
has no gross or Total Gauss, and its group takes no part in the markup), exactly as the live
derivation does. The same function (`sales.sale_lines`) produces both, and the test suite
checks that the board gives identical rows, totals, KPIs and facets with the flag on and off.

### Recomputing every stored Total Gauss (bumping `CURRENT_FORMULA_VERSION`)

The Total Gauss is persisted in `ml_order_metrics`. When the formula changes,
bump `CURRENT_FORMULA_VERSION` in `app/services/order_metrics/constants.py`:
that IS the backfill (no script, no cron). `order_metrics.reconcile` (every 10
minutes) enqueues every order whose `formula_version` is below the constant
and `order_metrics.drain` recomputes them. First used by
ventas-ml-varios-base-envio (2 -> 3: "% de varios" base with shipping, and the
corrected Flex bonificación).

**Load, in bounded batches** (nothing here holds more than one DB connection):

| Piece | Bound |
|---|---|
| `order_metrics.reconcile` | `RECONCILE_BATCH_SIZE = 5000` ids per set-based `INSERT...SELECT` (`order_metrics_enqueue_system`, `ON CONFLICT DO NOTHING`), one short `get_background_db` block per batch, stops at the handler deadline (30 s). Enqueueing is cheap; the next run (10 min) continues where this one stopped. |
| `order_metrics.drain` | `WORKER_BATCH_SIZE = 200` orders per claim, lease `WORKER_LEASE_SECONDS = 120`, `WORKER_BATCH_TIMEOUT_SECONDS = 60`, `statement_timeout = 30s` per compute, one short `get_background_db` block per compute and a separate short transaction per stored order. A run lasts up to 30 s and wakes on NOTIFY and on the 5 s safety poll. |

**Live work is not delayed by the recompute.** `claim_dirty` serves the queue
in two tiers: LIVE rows first (any `reason` other than `reconcile` or
`divergence`: new orders, payments, shipments, costs, config changes, manual
resync), then BULK rows (`reconcile`, `divergence`), each tier FIFO by
`enqueued_at`. A sale ingested while the history is being recomputed is
claimed on the next pass, not after it. A bulk row that a real change
re-enqueues is promoted to live (`order_metrics_enqueue` overwrites its
`reason`); `reconcile`/`divergence` never demote a live row
(`order_metrics_enqueue_system` is `ON CONFLICT DO NOTHING`). The ordering is
served by `ix_ml_order_metrics_dirty_priority` (migration
`20261009_om_dirty_priority_index`); its expression must stay identical to
`queue._TIER_SQL`. Config-table triggers (`configuracion_*`,
`logistica_costo_cordon_*`, ...) count as live: a config change that fans out
to many orders is served before a `reconcile` backlog.

The real pace depends on the host and was not measured here: read it from the
progress query below (rows per minute) instead of assuming it. Orders that
fail five times are parked (`attempts >= 5`) and listed under
`poisoned_orders` in the health endpoint.

**Progress** (run it on the production database, read-only):

```sql
-- how many orders are still on each formula version
SELECT formula_version, count(*) AS ordenes
FROM ml_order_metrics
GROUP BY formula_version
ORDER BY formula_version;

-- the queue
SELECT count(*) AS en_cola,
       count(*) FILTER (WHERE claimed_at IS NOT NULL) AS en_proceso,
       count(*) FILTER (WHERE attempts >= 5) AS parked
FROM ml_order_metrics_dirty;
```

Done when no row has `formula_version < CURRENT_FORMULA_VERSION`, the queue is
empty and `missing_metrics_count` in `GET /api/ml-ops/order-metrics/health` is 0.

`ml_group_metrics` follows by itself: storing an order's metrics recomputes
its group (`store_recompute_order_metrics` side effect), so no separate group
backfill is needed for a formula bump.

**Divergence while it runs.** `order_metrics.divergence` skips every order that
has a dirty row, and `reconcile` enqueues the whole backlog first, so the
bulk of the old rows is never compared. An old row that is NOT dirty yet (the
window between two reconcile runs) is compared against a fresh compute whose
`formula_version` is the new one, so it counts as divergent and is
re-enqueued (self-heal) -- expected during the backfill. Nothing is recorded
for an operator: the divergences panel no longer exists. If `divergent_count`
stays above 0 on a complete lap after the progress query is clean, that is a
real mismatch.

### Restart

`deploy.sh` step 6b (`scripts/restart-verify-workers.sh`) restarts and then
VERIFIES every worker, warn-not-fail: a problem never aborts the deploy, it
turns the final announcement into "CON PROBLEMAS" and names the worker.

| Worker (unit) | Heartbeat row (`worker_job_state.name`) | If the unit is missing |
|---|---|---|
| `pricing-worker` | `worker` | problem |
| `pricing-worker-ml` | `worker-ml` | warning only |
| `pricing-worker-jobs` | `worker-jobs` | warning only |

A worker passes when `systemctl is-active` says active AND its heartbeat
advanced past the value read before the restart, within
`WORKER_VERIFY_TIMEOUT` seconds (default 45; the heartbeat ticks every 5 s).
A process that is alive with a frozen heartbeat is reported as "colgado".
The deploy never enables `pricing-worker-ml` or `pricing-worker-jobs`: an installed unit that is
neither enabled nor active is left alone. Read a heartbeat by hand with
`cd backend && venv/bin/python -m app.scripts.worker_heartbeat worker-ml`
(prints the epoch seconds, or `none`).

### Item taxes (VAT) sync: `item_taxes.sync`

Handler of `pricing-worker`, in its own thread (no cron). It reads every item's taxes from the ERP at 04:00 and at minute
20 of every hour from 06 to 21, Argentina time, and once more when the worker starts. A failed run is retried after 5
minutes, then each time twice as late, up to an hour. From 00:00 to 03:59 nothing runs, not even at the start.

- **Check it:** `worker_job_state`, row `item_taxes.sync`. `detail.last_result` has the last run: its error if it failed,
  or the last real sync under `ultima`.
- **Run it now:** the "sync IVA" button in Admin, or `python -m app.scripts.sync_item_taxes`. Only one run writes at a
  time: the other one ends with "otra corrida está escribiendo".
- **A partial answer:** when the ERP returns fewer than 90% of the items we hold, what arrived is saved, but the run counts
  as failed and is retried. If every run says so, first check that the stored items the ERP dropped are not over 10%.
- **First deploy (change-over):** nothing to do before `./deploy.sh`. The cron lines and the worker can run together.
  1. Deploy. The worker syncs as soon as it restarts (between 00:00 and 03:59 it waits for 04:00).
  2. Once the row above shows a good run, back up `/etc/cron.d/pricing-app-faltantes` and remove its two
     `sync_item_taxes` lines.
  3. To go back, put the backup in place again.

### Late Mercado Libre notices (`ml_notices.watch`)

The main worker reads ml-webhook's `GET /api/ml/queue-status` every minute. The owner gets a WhatsApp when the oldest
notice has waited more than 5 minutes, or when ml-webhook has not answered for more than 5, and another when the notices
are up to date again. No notice is lost meanwhile: they wait in ml-webhook's `ml_notice_queue`.

- **Many notices:** look at ml-webhook's `worker_notices` service. It finishes them; when it is back it goes on by itself.
- **One or two:** Mercado Libre keeps failing for those. They are retried for about 15 minutes and then kept without their
  order.
- **ml-webhook does not answer:** look at the `ml-webhook` service. Mercado Libre sends again what it could not deliver,
  but only for a limited time.

While ml-webhook does not have that route (404), nothing is said.

### Scheduled jobs (`pricing-worker-jobs`)

The old cron lines, run by our own worker: same command, arguments, Argentina time and environment. The list is
`backend/app/workers/scheduled/jobs.py`; a test compares it with the server's real lines.

**How a job runs**

- Its command starts as a child process and the run is good only if it ends with code 0.
- A failed run is retried after 5 minutes, then each time twice as late, up to an hour, or at its next time if that comes
  first.
- Two copies of the same script never run at once, whoever starts them (cron, the worker or a person): the second waits up
  to 10 minutes for the first. So do different scripts that insert into the same table: the ML metrics (incremental, daily,
  7 and 30 days) and the TP-Link ones.
- The sale order tables have one more lock, a turn per table, because the API writes them too (its own 7-day sync, the
  button and the orders export). A job waits up to 4 minutes for each turn, the button 25 seconds in all. The order
  headers (sync and export) also repeat their batch once after a deadlock with anyone else, and say so in the log
  (`se repite una vez`).
- `backfill_promotions`, `pxq_tiers` and `shipping_costs` are scripts of ml-webhook: they run in the `ml-webhook` folder next
  to this repo, with its own Python. Two of them never overlap either: the script or ml-webhook itself refuses the second.
- After a restart, a run that was missed or cut runs once.
- The command gets the time it was scheduled for in `SCHEDULED_FOR`. `reprogramar_envios` (23:45) uses its date: retried
  after midnight, it still moves the shipments to the day after that date, not one day further.

**Where to see it**

```sql
SELECT name, last_run_at, last_success_at, detail->>'good_runs' AS good_runs, detail->>'failures' AS failures,
       detail->'last_result'->>'error' AS error
FROM worker_job_state WHERE name LIKE 'cron.%' ORDER BY name;
```

- `detail.last_result` also has the last lines a failed run printed. The full output: `journalctl -u pricing-worker-jobs`.
- **The owner gets a WhatsApp** after 3 failed runs in a row and when the job is back. If the whole process stops for 15
  minutes, `pricing-worker` tells them (`scheduled_jobs.watch`).

**When GBP answers without rows.** `[{"Column1": "-9"}]` is how it says "nothing in that range". In stock, whole tables
and windows of 30 days or more that is impossible, so the run fails and is retried. In a short window (orders, documents)
it is a quiet period and the run is good. Any other negative code is a failure.

**Install (once, with the owner's go, after the deploy that brings it).** Until then a deploy only warns that the unit is
missing, and cron goes on as today. No cron line is touched here. Run it as root: the server has no `sudo`.

The new unit is made from the one already running on the server, because its paths and user can differ from the repo's
copy. Same user means both take the same lock as cron.

1. Prepare. The first command must print the backend folder; the second must print `1`:

   ```bash
   BACKEND=$(systemctl show -p WorkingDirectory --value pricing-worker); echo "$BACKEND"
   UNIT=$(systemctl show -p FragmentPath --value pricing-worker)
   grep -c '^ExecStart=.* -m app\.workers\.run' "$UNIT"
   cd "$BACKEND/.." && ls backend/app/workers/scheduled/jobs.py
   ```

2. Write the unit and its memory limit:

   ```bash
   sed -e 's/^Description=.*/Description=Pricing App - scheduled jobs/' \
     -e '/^ExecStart=/s/ -m app\.workers\.run.*/ -m app.workers.run --registry scheduled_jobs --worker-name worker-jobs/' \
     "$UNIT" > /etc/systemd/system/pricing-worker-jobs.service
   install -D -m 644 deploy/systemd/pricing-worker-jobs.service.d/memory.conf \
     /etc/systemd/system/pricing-worker-jobs.service.d/memory.conf
   ```

3. Check before starting. The first command must show only the two changed lines (`Description` and `ExecStart`), the
   second nothing:

   ```bash
   diff "$UNIT" /etc/systemd/system/pricing-worker-jobs.service
   systemd-analyze verify /etc/systemd/system/pricing-worker-jobs.service
   ls "$UNIT.d"
   ```

   If `ls` shows a file other than `memory.conf`, read it: a setting the worker needs there must be copied too.

4. Start it:

   ```bash
   systemctl daemon-reload
   systemctl enable --now pricing-worker-jobs
   ```

5. Check it, one minute later. It must say `active`, and the heartbeat must be within 15 seconds of the clock:

   ```bash
   systemctl is-active pricing-worker-jobs
   (cd "$BACKEND" && runuser -u "$(systemctl show -p User --value pricing-worker)" -- \
     venv/bin/python -m app.scripts.worker_heartbeat worker-jobs); date +%s
   journalctl -u pricing-worker-jobs -n 30 --no-pager
   ```

   Starting does not run every job: each one waits for its next time. Between 6 and 22 the first ones run within 10
   minutes; the query above shows them.

6. From now on every deploy restarts and checks it with the other workers.

**A deploy that adds a group of jobs** needs no installation: they start at their next time, next to their cron lines.
At the start of an hour up to 18 jobs run together. Before such a deploy, read the process's real peak and compare it with
its `MemoryMax`; with less than half free, raise the limit first (`memory.conf` in the repo):

```bash
systemctl show pricing-worker-jobs -p MemoryPeak -p MemoryMax
```

**The jobs that never had a cron line** (approved on 2026-12-23):

- `stock_por_deposito`, every night at 3: the stock per depot of Consultas. One commit per depot; a depot the ERP does not
  answer keeps its last stock and the run fails.
- `shipping_costs`, every hour at :50: 100 active publications, the ones without a cost first and then the oldest, only if
  their cost is over 3 days old. It stops at ML's first 429: a good run with a
  warning, so there is no retry and the next hour goes on. All the active ones (about 8,700) take 4 days. Deploy
  ml-webhook first: the order and the stop at a 429 are there. In the other order nothing breaks, but until then the job
  asks ML for the same 100 every hour and does not stop at a 429.

**Retired:** the hourly `sync_ml_publications_incremental` has no job. Its line has no `cd`, so it never ran since 04/11,
and the 03:30 full run (`ml_publications_full`) covers that snapshot. Its line goes once `ml_publications_full` has a
good run.

**Take a line out of cron, one at a time.** The line and the job can run together, so there is never a gap.

1. Wait until the job's `good_runs` is at least 1 and its result is the same as cron's.
2. Back up the cron file, remove only that line, and count the lines that are left.
3. Check that the job runs well again at its next time.

**Go back:** put the cron file's backup in place first, then `systemctl disable --now pricing-worker-jobs`. The owner
gets one message saying the scheduled jobs stopped: expected.

### ML publications worker (`pricing-worker-ml`)

Same code as `pricing-worker`, its own registry
(`python -m app.workers.run --registry ml_publications --worker-name worker-ml`)
so ML pacing sleeps never delay the sales drain. Inert until an owner installs
it AND turns a flag on: with every flag off, each handler returns the disabled
outcome (no ML call, no write). Cost: about +90 MB RSS and one more DB
connection. Install: `cp deploy/systemd/pricing-worker-ml.service
/etc/systemd/system/ && systemctl daemon-reload && systemctl enable
--now pricing-worker-ml`. Operate it with `python -m
app.scripts.ml_publications_settings get|set`, `ml_publications_enqueue` and
`ml_publications_request` (run from `backend/`). Roll back: set the flag off,
then `systemctl disable --now pricing-worker-ml`.
The scan (first backfill, rescans, pause): see
`docs/ml-publications-scan-runbook.md`.

### Publication repair (`publicacion_repair.envio` / `publicacion_repair.sku`)

Handlers of `pricing-worker-ml` (every 5 minutes, no FastAPI tick and not
hooked on `sync_ml_publications_full`). They repair linked
`publicaciones_ml` rows whose `ml_items` row has drifted from policy:

- **envio**: ME2 + `local_pick_up` + colecta/Flex enable. Never writes
  `free_shipping`, `tags`, or `store_pick_up`. Skips Full and stale
  `fetched_at` (>7d).
- **sku**: PUT `SELLER_SKU` to the ERP link `codigo` when
  `ml_items.seller_sku` differs. Linked pubs only (outlet unlinked by design).

Both share the store `Pacer` (families `publicacion_repair_envio` /
`publicacion_repair_sku`) so 429/AIMD matches the rest of the ML pubs
workers. Gates: `ML_PUB_KILL_SWITCH` and `ML_ITEM_DATA_WRITE_ENABLED`
(same as the write paths). Tracker tables: `publicacion_repair_run` /
`publicacion_repair_event`. Restart `pricing-worker-ml` after deploy so
the registry picks up the handlers.

### Catalog competition refresh (`ml_publications.catalog_competition_refresh`)

When `hay_mejores_ofertas` newly flags (or fingerprint novelty), the store
enqueues the catalog MLA into `catalog_competition_refresh_pending`. This
handler drains that queue via `refrescar_competencia_catalogo` (same path as
the panel refresh), paced with the shared ML `Pacer`.

- **Default ON** (`ML_PUB_CATALOG_COMPETITION_REFRESH_ENABLED=True`): documented
  exception to the usual all-off `ML_PUB_*.enabled` env defaults (owner). No
  manual post-deploy flip is required for the drain to run.
- **Disable:** `ml_pub_settings` key `catalog_competition_refresh.enabled=false`,
  or `ML_PUB_KILL_SWITCH=true` (env-only, forces every `*.enabled` off).
- **Rate:** `catalog_competition_refresh.rate_per_min` (env default 10/min).
- **ML block breaker:** since 2026-11-23 ML answers `/products/{id}/items` with
  `403 PA_UNAUTHORIZED_RESULT_FROM_POLICIES` (PolicyAgent, also without a token). The
  first such answer opens a breaker stored in `ml_pub_settings`
  (`catalog_competition_refresh.ml_block`, `{"since", "next_probe_at"}`; `{}` = closed):
  the list is not asked while it is open (refreshes store base data, below); one probe
  for the list goes through every `catalog_competition_refresh.ml_block_retry_hours`
  (env default 3). An `ok` list fetch closes it. Open/close are logged once
  (`breaker OPEN` / `breaker CLOSED`). The read/refresh endpoints serve the newest `ok`
  snapshot when the latest row is an error (always, the same one C2 reads) and add
  `ml_blocked_since` while the breaker is open. Force-close: set the key to `{}`.
- **Base data while blocked:** with the breaker open (or after a blocked answer), each
  refresh stores a `source='price_to_win'` snapshot instead of the list: price_to_win v2
  (reused from `ml_item_competition` when it is <30 min old, else read through the render
  proxy) plus the buy-box winner of `/products/{cpid}` (gives the winner's seller_id).
  `competitors` holds only the winner; `ptw_status`, `price_to_win(_ars)` are columns.
  The drain keeps going while the breaker is open; each refresh counts its real ML calls
  against `rate_per_min` (up to 3: list probe + price_to_win + `/products`; `not_listed`
  skips `/products`). The list is asked again on each due probe. C2 reads the newest `ok` snapshot of any source (fresh = <24h): on base
  data the threshold is `price_to_win_ars` (inclusive), `winning`/`sharing_first_place`
  means we already win, and an excluded winner seller keeps C2 inert. `side_panel`
  rows (the full list read from ML's web page) have the same shape as `items_api`.
- **Side-panel capture (`source='side_panel'`, owner L54/L55):** the browser extension reads
  the sellers list of `https://www.mercadolibre.com.ar/p/{cpid}/s` in its side panel. Its
  content script on the Pricing origin then posts it into the page:
  `window.postMessage({type: 'ml-catalog-capture', catalog_product_id, competitors: [...]}, origin)`.
  - **What the page accepts:** `useSidePanelCatalogCapture`, mounted in `AppLayout`, takes only
    a message whose `event.source === window` and `event.origin === location.origin`, with the
    exact type and a valid shape. It sends that message with the user's session to
    `POST /api/promociones/catalogo-competencia/side-panel` (`promos.escribir`: the list decides C2 /
    Auto-aplicación).
  - **The reply:** the page answers `{type: 'ml-catalog-capture-result', catalog_product_id, ok, mlas | error}`.
    This capture flow never sends a token: the page posts the data with the user's session. (Since 0.8.4 the
    content script does read the page's token from `localStorage`, only to ask this same origin for
    `GET /api/extension/ml-sidepanel/version`; it never stores it or sends it elsewhere.)
  - **A list it cannot read (0.8.5, #2411):** the list is still never sent. After the ~15 s wait the panel sends a
    `parse_failed` diagnostic through the same relay: `{type: 'ml-catalog-parse-failed', diagnostic}`. The page then
    posts it to `POST /api/promociones/catalogo-competencia/side-panel/diagnostico` (`promos.ver`), which only logs
    `side-panel parse_failed {json}`.
    - **Fields:** `catalog_product_id`, `extension_version` and `reason`. The reasons are `paginated`,
      `no_row_markers`, `no_prices`, `unreadable_rows`, `marked_without_price`, `empty`, `too_many` and
      `unsettled` (read in full, but never twice alike).
    - **`counts`:** markers, prices, money amounts, unreadable, missing, and the kinds of id carriers.
    - **`root`:** the list's tag and ML class names.
    - **No seller data:** never listing ids, prices, nicknames or titles; `extra="forbid"`.
    - **To read them:** `journalctl -u pricing-api | grep "side-panel parse_failed"`.
  - **The request:** one catalog per request, at most 200 sellers, `extra="forbid"`. Each seller
    carries `item_id` (`MLA…`), `price`, and optionally `currency_id` (ARS/USD), `seller_id` (a number or text),
    `seller_nickname`, `listing_type_id`, `listing_label`, `installments`, `shipping_free` and
    `is_full`. Anything else gets a 422 and nothing is stored.
  - **Money guards:** each rejection stores nothing and is logged as `side-panel list rejected`. Any
    rejection (422 or 409) of a list with a valid catalog id also makes every earlier side-panel list
    of that catalog ineligible (`invalidar_side_panel_catalogo`). That covers all of the catalog's
    listings, active, paused or closed, matched by the row's catalog id or by `ml_items`. A 403 marks
    nothing.
    - **422:** the request's catalog id or any other catalog id of ours listed as a seller, a listing
      repeated, or a price <= 0.
    - **409:** the list's cheapest ARS price is more than 50% away from the winner of the latest
      `price_to_win` row of our listings in that catalog, or it has no ARS price to compare. The
      base really is kept (see above).
  - **`c2_eligible`** (migration `20261130_catalog_competition_c2_eligible`): only a list that passed
    the base check is `true` and may decide C2. With no base row, or a base winner without
    `price_ars`, the list is stored for display only (`false`, the response and the panel notice say
    so). C2 never uses a side-panel row unless it is `true`. `GET /catalogo-competencia/{mla}` returns
    `c2_eligible` for side-panel snapshots (`null` for ML's), and the panel says «Lista del side
    panel: solo informativa, no se usa para competir.» or «… se usa para competir.»
  - **Extension (v0.8.1, `sellers.js`):** fails closed. Any seller row without exactly one readable
    item id and price drops the whole list (console: `sellers list not sent: N of M seller rows
    unreadable`). Item ids come only from buy-form inputs, `data-item-id`, `pdp_filters=item_id:`
    links of this catalog, or listing links; a plain `/p/{catalog}` link is never a seller. Repeated
    listings are deduped, and a repeat with another price drops the list. v0.8.2 also reconciles:
    any marked seller (buy-form input, `data-item-id`, `pdp_filters` link) missing from the parsed
    rows, for example a row whose only price is struck through, drops the list.
  - **What is stored:** one `ok` snapshot per active catalog publication of ours in that `cpid`
    (`ml_items.catalog_listing`), built like the items_api list. ML is never called. A catalog we
    do not sell in stores nothing (`mlas: []`).
  - **Ranking:** the list ranks in the same tier only when our own row carries `listing_type_id`
    and `installments`.
  - **C2 / Auto-aplicación** (`obtener_snapshot_c2`, rules of `catalogo-competencia-c-mapeo.md`):
    an `ok` capture that is newer than the latest base row and younger than 24h wins and gives
    the full ranking. A capture older than the base, or 24h old, is ignored; if the base is stale
    too, C2 stays inert and enqueues a refresh.
  - **Fail-closed:** a capture that cannot place us (our row missing, or with no known
    `listing_type_id`) gives no ranking, so ML's newest `ok` row (the base) is used instead. A
    capture never overrules ML's `not_catalog` for our listing.

### Hay mejores — exclusion (`hay_mejores_excluido`)

Permanent opt-out of the hay_mejores process until a PM re-includes the MLA
(`promos.escribir`). Default is participate (`false`). While excluded,
`actualizar_hay_mejores_ofertas` keeps `hay_mejores_ofertas=false` (clears
fingerprints) and never re-flags. UI: checkbox in Promos tab; bulk via
`POST /promociones/hay-mejores-exclusion-bulk` after resolving ids with
`/ml-publications/view/hay-mejores-exclusion-item-ids`. List filter
`hay_mejores_excluido=true`. Migration `20261114_hay_mejores_excluido`
(column only; no partial index yet).

### Hay mejores — offline recompute (one-shot, no ML)

Since pubml-promo-mejor, only candidates **applicable now** count (writable
type, started, not finished, SELLER_CAMPAIGN only as the Premium of the month;
`ml_promotions_aplicable.candidata_aplicable_ahora`). The ML worker handler
`ml_promotions.hay_mejores_boundaries` (every 5 min) re-runs the flag of the
items whose candidates crossed a start/finish date since its last run, **and
every currently flagged row** (stale-flag hygiene: price/markup/sell-in-out
drift without a date crossing). On its first run after a rules change
(`RULES_VERSION`) it recomputes the flagged and discarded rows once by itself.
A `sale_price` mirror write also recomputes that MLA's flag (same as a
promotions write). It runs in its own thread of the ML worker and is
single-flight (session advisory lock `84_217_006`; a tick finding it held is
skipped). The script below stays as a manual fallback / incident tool.

Baseline markup for the flag (and the panel chooser) uses co-funded math when
a **started** SMART / PRE_NEGOTIATED / PRICE_MATCHING offer matches
`sale_price` (same as the promo card); otherwise plain `markup_para_precio(sale)`
with no ML co-funding. Re-run this script after that logic ships so flags
computed with the plain-sale baseline get corrected.

After the stricter `es_mejor_oferta` rules (never a higher consumer price than
the current `sale_price`), rows that were flagged under the old rule can keep
`hay_mejores_ofertas=true` until the next boundaries tick (flagged pass, ≤5
min) or a promotions/`sale_price` write recomputes them. The panel
“Refrescar promociones” button only reconciles the **bridge** mirror
(ml-webhook); it does **not** recompute this flag by itself. Catalog
competition refresh also does **not** clear stale flags (it only runs on
newly-true / fingerprint novelty).

**Manual fix** (incident / before the worker tick catches up): recompute from
the stored mirror (`ml_item_seller_promotions.raw` +
`ml_item_sale_prices.amount`) with no MercadoLibre calls:

```bash
cd backend
# Canary / dry-run (rolls back writes + any catalog enqueue side effects)
python -m app.scripts.recompute_hay_mejores_ofertas --dry-run --flagged-only --limit 20
python -m app.scripts.recompute_hay_mejores_ofertas --dry-run --flagged-only
# Apply
python -m app.scripts.recompute_hay_mejores_ofertas --flagged-only
# Single MLA
python -m app.scripts.recompute_hay_mejores_ofertas --item-ids MLA3132338320
```

Run on the API/worker host **after** this script is deployed (Fernando).
Default scope is flagged-only (~hundreds of rows). `--all` walks every
promotions row (tens of thousands) — only if you need a full pass.

**Side effect:** items that **remain** flagged with a **changed** fingerprint
still go through `actualizar_hay_mejores_ofertas`, which enqueues catalog
competition refresh for those MLAs (same as a live novelty). Cleared flags do
not enqueue. `--dry-run` rolls that enqueue back with the rest of the
transaction.

**Verify after apply:**

```sql
SELECT count(*) FILTER (WHERE hay_mejores_ofertas) AS flagged
FROM ml_item_seller_promotions;
-- Spot-check: fingerprint prices should not sit above sale_price for flagged rows.
```

**Admin UI button:** not shipped. This is a rare post-criteria / incident
one-shot; a permanent admin control is optional later if false positives
recur often enough to justify the surface.

**If the mirror itself is stale** (sale/promos wrong vs ML), recompute is not
enough — enqueue a publications refresh instead:

```bash
python -m app.scripts.ml_publications_enqueue MLA… --resources promotions sale_price
```

### ML Ads ingestion (`ml_ads.ingest`)

Handler of `pricing-worker-ml` (no cron). It copies ML Product Ads cost per
advertiser and day into the `ml_ads_*` tables. Daily slot at 10:30 local time
(after ML's 10:00 refresh), plus a 60 s catch-up while the last run was
incomplete. A run spends at most 15 s on ML calls, so the first backfill
(`ML_ADS_RETENTION_DAYS`, 90 days, about 110 calls per advertiser-day) takes
hours; the ledger (`ml_ads_day_ledger`) is the cursor, so a cut or restarted
run resumes where it stopped.

- **Per local day, once:** D-1..D-3 are re-ingested (ML still moves them), and
  mismatches get up to 3 more laps. D-4..D-14 are checked with one summary
  call each; a day whose figures moved goes back to refetch. Older closed days
  are marked `final` and never called again.
- **Flag:** `ML_ADS_ENABLED` in the worker environment (default off). With it off the
  handler makes no ML call and writes nothing. The env is read at process
  start: after changing it run `systemctl restart pricing-worker-ml`.
  Turning it off keeps all stored data.
- **Read the last run:** `select detail from worker_job_state where name =
  'ml_ads.ingest';` has `complete` (false = the 60 s catch-up keeps going),
  `stopped`, `calls`, `refreshed_for` (the local day whose refresh already
  ran), `at` and the `steps` of that run (`advertiser_id`, `day`, `outcome`).
  Deleting the row loses no progress; it only repeats the day's refresh.
- **`stopped` / outcomes:** `rate_limited` is a 429; the run ends, the next
  catch-up resumes. `blocked` is a missing token or a 401: it is logged as an
  error, the run counts as complete and nothing retries until someone fixes
  the ML token. `deadline` is the 15 s budget (normal during the backfill).
  `unavailable` is a day past ML's retention that ML refuses (4xx): it is
  closed as `unavailable` and never asked again. `mismatch` means the ads of
  that day do not add up to ML's total; see `ml_ads_day_ledger.status`.
  `error` / `attempts_exhausted` (5 attempts per day) skip that day for the run;
  a new local day retries it, and `last_error` in the ledger says why.

### ML billing sweep (`ml_billing.sweep`)

Handler of `pricing-worker-ml` (no cron: the 05:17 `sync_ml_billing` crontab line is gone).
Daily slot at 05:17 local time plus a 15 s catch-up while the lap is unfinished. Each run makes at
most ONE proxy request (the proxy answers 429 to anything faster than one call per 15 s, and ML
allows 5 requests/minute per account for all of billing), so a lap takes hours of ticks.

- **Deploy action (owner):** the repo's `crontab_fixed.txt` is not the live crontab. Remove the
  `app.scripts.sync_ml_billing` line from the server's crontab (`crontab -e`) and restart the
  worker: `systemctl restart pricing-worker-ml`. The script is deleted, so a leftover line
  only logs `No module named app.scripts.sync_ml_billing` every day until it is removed.
- **First lap after the deploy:** every unsettled period is re-swept at one request per 15 s. The
  measured 2026-09 period is about 40 requests (about 10 minutes); the other 11 were not measured,
  so expect up to about 2 hours if they are all that size.
- **Flag:** `ML_BILLING_ENABLED` (read at process start). Off: no ML call, nothing written.
- **The lap:** `monthly/periods` (the OPEN period plus the 11 closed ones of its first page), then
  per period BILL details, BILL documents, CREDIT_NOTE details, CREDIT_NOTE documents; open first,
  closed newest first. A closed period is skipped while SETTLED (every document complete, every
  charge carrying its legal number, no open gap); a settled one is only re-verified through its
  documents once a week.
- **Read it:** `select detail from worker_job_state where name = 'ml_billing.sweep';` has
  `complete`, `lap.index` / `lap.units` (each unit `pending|done|failed` and its `from_id`),
  `failures`, `retry_at` and, once a lap ends, `last_lap.failed` (the units to look at).
  Deleting the row loses no data; the next run builds a new lap and the upserts are idempotent.
- **Failures:** a 429, timeout or 5xx waits `min(60 s * 2^(n-1), 15 min)`; five in a row on one unit
  fail it and the lap moves on (the next lap retries it). A 400 that names its cause (or any other
  4xx) fails the unit at once.
- **Poison rows:** a BARE 400 on a details page starts a probe kept in the unit (`unit.probe`), one
  request per tick (about 40-70 requests, 10-18 min at the 15 s pace, per poison row). It ends by
  recording a gap (`ml_billing_sweep_gaps`, paging `from_id`, window `(cursor, poison]`) and
  stepping over the row; the period continues. A gap closes by itself when a later page that
  started at or before the window returns the row; a window ending at 2^40 (a 400 that is not about
  a row) never closes: look at it.
- **Completeness:** `document_completeness` (a query) says which documents are missing rows.
- **Flex (flag `ML_BILLING_FLEX_ENABLED`, default OFF, needs `ML_BILLING_ENABLED` too):** each period
  also gets flex BILL and CREDIT_NOTE details units (`unit.source = "flex"`, after that period's
  general units). They page by `offset` (limit 500), one request per tick, the same `billing` lock and
  pacer slot; `unit.offset` is their cursor. A bare 400 runs the resumable offset probe (`unit.probe`)
  and records a gap with paging `offset`, source `flex`, window `[O, O]`; a later clean page that
  covers the offset closes it. An open flex gap does not affect whether the general data of the period is settled. Flex documents are
  not listed by `/documents` (captured 2026-10-09: group ML and MP do not return them, no group is a
  422), so the unit says `documents: "document_unknown"`, has no documents unit, and a settled period
  still re-sweeps its flex details every lap unless it is time-verified: when both flex units of a
  CLOSED period finish a clean pass (no open flex gap) the lap stamps `flex_verified[period]` in the
  worker state, and that period's flex units are skipped for 7 days (an open flex gap voids the stamp;
  the OPEN period is always swept). Clear `flex_verified` in `worker_job_state.detail` to force a full
  re-sweep. Turning the flag off mid-lap skips the pending flex
  units (`skipped`) without a request.

### Heartbeat death / unexpected restarts

The worker's `HeartbeatThread` (design D4 step 5) independently proves
liveness every ~5s. If it dies or stalls for 3 consecutive intervals, the
main loop logs `CRITICAL` and the process exits with code 70 — `Restart=
always` (`RestartSec=5`) brings it back up. Frequent restarts with exit
code 70 in the journal (`journalctl -u pricing-worker | grep 'code=exited'`)
mean the heartbeat thread itself is failing (DB connectivity, lock
contention) — investigate the DB, not the systemd unit.

---

## 7) Compras factura-cargada alerts (worker)

`compras.factura_cargada` notifications are **not** created by the ERP
check itself. Checking “Cargada en ERP” only sets
`alerta_pendiente_hasta = now + 5 minutes`. The 5-minute delay is
unchanged.

The sweep runs in the main worker (`pricing-worker.service`) as handler
`compras.factura_cargada_alerts` (every minute in `REGISTRY`). **No
crontab.** A stopped/missing worker is an ops defect: pending rows stay
unfired. Manual one-shot (do not cron this):

```bash
python -m app.scripts.dispatch_factura_cargada_alerts
```

Empty or whitespace `pedido_factura_documentos.numero` is a notify
**no-op** (no in-app alert). Recipients are holders of
`administracion.ver_alertas_factura` — the ADMIN role alone is not
enough — plus user id 3 (Gabriel DeMarco) is always included when active.
Chicho assigns that permission; do not assign it in DB from this
runbook.


---

## 8) Sell out fresh start (delete every legacy campaign, group and offset)

One-off, irreversible. The owner asked for it ("empezar de 0 borra todas las
campañas que existan hoy y grupos viejos, es literal, empezar de 0"): every
legacy sell-out campaign, program, product group and offset is deleted, with
their consumptions, queue rows and campaign/program audit rows, so everything
is loaded again with tacticals. Sell in (purchases, bonuses, cost modes) is not
touched. Run it only when the owner says so, with the orchestrator.

The script refuses (exit 1, nothing deleted) when any tactical exists, so it
only works before the first tactical is loaded.

1. **Stop the sell out drain.** It runs inside `pricing-worker`:
   `systemctl stop pricing-worker`, and make sure nobody is loading
   campaigns or tacticals. The script also takes the drain's per-campaign lock
   and gives up after 5 s, or on a deadlock, if the drain or a load in progress
   still holds one ("Otro proceso está usando las campañas: pará el worker de
   sell out y volvé a correrlo. No se borró nada.", exit 1, nothing deleted).
2. **Confirm today's database backup exists** and note its file name. There is
   no other way back.
3. **Dry run** (deletes nothing; prints the rows each table holds as one JSON
   line, `antes` / `despues`), from `backend/`:

   ```bash
   venv/bin/python -m app.scripts.fresh_start_sell_out
   ```

   Check the counts with the owner.
4. **Apply** (one transaction: everything or nothing):

   ```bash
   venv/bin/python -m app.scripts.fresh_start_sell_out --apply --confirm "BORRAR TODO"
   ```

   `despues` must be all zeros. A missing or different confirmation exits 2
   and deletes nothing. A second run is a no-op.
5. **Start the worker again**: `systemctl start pricing-worker`.

Sequences are kept (new ids continue after the old ones).
`sell_in_bonos_marca.offset_origen_id` keeps the id of an offset that no
longer exists; it has no FK, so this is expected.

## 9) MCP server (ChatGPT, Claude, Cursor, Gemini CLI, Antigravity)

### Overview
`/api/mcp` lets an AI client (ChatGPT, Claude web/desktop, Claude Code, Cursor, Gemini CLI, Antigravity) query pricing **read-only (writes: see "AI writes" below), as the logged-in user, with that user's permissions** (role, extra roles and overrides; every tool runs the app's own endpoint in process). The client gets OAuth tokens through `/api/oauth/*`, which wraps the normal login screen: the user signs in as usual and approves on `/mcp/autorizar`. Approving needs the `mcp.conectar` permission (seeded to ADMIN). Tokens are opaque, stored hashed, short-lived (access 60 min, refresh 30 days, rotating). Every tool call is logged in `mcp_tool_calls` (user, tool, argument summary, status, size, duration); rows older than `MCP_TOOL_LOG_RETENTION_DAYS` (180) are pruned on token exchanges. Rate limit per user: `MCP_RATE_LIMIT` (60/minute). The OAuth endpoints are limited per IP: `/api/oauth/authorize`, `/token` and `/revoke` 30/minute, the consent decision 20/minute; `/authorize` also drops requests expired over a day ago.

### Enabling it (deploy step)
1. Set `MCP_PUBLIC_BASE_URL=https://<pricing domain>` in the backend environment (no trailing slash). Unset = every MCP/OAuth endpoint answers 404.
2. The OAuth discovery documents live at the origin root, outside `/api`. Route exactly these two paths to the backend, next to the existing `/api` location, and forbid framing the consent page:
```nginx
    # MCP OAuth discovery (RFC 9728 / RFC 8414): same upstream and headers as `location /api`
    location = /.well-known/oauth-protected-resource/api/mcp {
        proxy_pass http://<backend upstream>;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
    location = /.well-known/oauth-authorization-server/api/oauth {
        proxy_pass http://<backend upstream>;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
    # Every other OAuth/OIDC discovery path answers 404, never the SPA's index.html: clients also probe
    # /.well-known/openid-configuration[/api/oauth] and the unsuffixed variants, and an HTML 200 there made
    # ChatGPT give up before /authorize (14/12). The two exact `=` locations above still win over this regex;
    # /.well-known/acme-challenge is not matched.
    location ~ ^/\.well-known/(openid-configuration|oauth-authorization-server|oauth-protected-resource) {
        return 404;
    }
    # Consent screen of the SPA: never inside a frame (clickjacking)
    location = /mcp/autorizar {
        root /var/www/html/pricing-app/frontend/dist;
        try_files /index.html =404;
        add_header Content-Security-Policy "frame-ancestors 'none'" always;
        add_header X-Frame-Options "DENY" always;
    }
```
   The backend checks the `Host` header against `MCP_PUBLIC_BASE_URL`, so the proxy must forward the public host (`proxy_set_header Host $host`).
3. Check: `curl -s https://<pricing domain>/.well-known/oauth-protected-resource/api/mcp` returns JSON with `"resource": "https://<pricing domain>/api/mcp"`; `curl -si -X POST https://<pricing domain>/api/mcp` returns `401` with a `WWW-Authenticate: Bearer ... resource_metadata="...", scope="pricing.read pricing.write"` header; `/.well-known/openid-configuration`, `/.well-known/openid-configuration/api/oauth`, `/.well-known/oauth-authorization-server` and `/.well-known/oauth-protected-resource` return `404` (not HTML).
   The SPA's service worker must not answer navigations to `/api/*` or `/.well-known/*` with the cached `index.html` (`navigateFallbackDenylist` in `frontend/vite.config.js`, `src/pwaNavigation.js`): otherwise, in a browser that already used Pricing, `/api/oauth/authorize` never reaches the server and the tab hangs on that URL. A browser still running an older service worker gets the fix when the user applies the app update; until then, unregister it (DevTools → Application → Service workers → Unregister) and connect **in that same browser window** — finishing the consent in another window (incognito) makes ChatGPT answer "Faltan datos de la devolución de llamada de OAuth".
4. Connect a client with URL `https://<pricing domain>/api/mcp` (user guide, step by step per client: Ayuda → "Conectar una IA (ChatGPT, Claude, Cursor o Gemini)"). If the backend environment overrides `MCP_OAUTH_CLIENTS`, replace it with the default list below (or remove the override), otherwise only the clients in the override can connect.

### Revoking a connection
- Normal path: Admin → Usuarios → select the user → Editar → "Conexiones de IA (MCP)" → Revocar. The client loses access on its next call (401).
- API: `DELETE /api/admin/mcp/connections/{id}` (ADMIN/SUPERADMIN); list with `GET /api/admin/mcp/connections?usuario_id=<id>`. A user can revoke their own with `DELETE /api/mcp/connections/{id}`.
- Cut a user off completely: remove `mcp.conectar` (role or override) or deactivate the user; every token of theirs stops working on the next call, no revocation needed.
- Emergency, everyone at once: `UPDATE mcp_connections SET revoked_at = now() WHERE revoked_at IS NULL;` (tokens die with their connection). Or unset `MCP_PUBLIC_BASE_URL` and restart: the whole MCP surface answers 404.

### Supported clients
`MCP_OAUTH_CLIENTS` (JSON list, default in `app/core/config.py`) is the allowlist. There is **no dynamic client registration** (no `registration_endpoint`, no `/register`): an unknown `client_id` or redirect gets a plain error page and never a redirect. Default:

| Client | `client_id` | Redirect URIs | How it identifies |
|---|---|---|---|
| ChatGPT | `https://chatgpt.com/oauth/client.json` | `https://chatgpt.com/connector_platform_oauth_redirect` | CIMD |
| Claude (web, desktop, mobile) | `https://claude.ai/oauth/mcp-oauth-client-metadata` | `https://claude.ai/api/mcp/auth_callback` | CIMD (chosen because the AS metadata advertises `client_id_metadata_document_supported` and `none`) |
| Claude Code | `https://claude.ai/oauth/claude-code-client-metadata` | `http://localhost/callback`, `http://127.0.0.1/callback` (any port) | CIMD |
| Cursor | `pricing-mcp-cursor` | `http://localhost/callback` (any port; desktop uses 8787), `https://www.cursor.com/agents/mcp/oauth/callback` | pre-registered public id, user sets `auth.CLIENT_ID` in `mcp.json` |
| Gemini CLI | `pricing-mcp-gemini-cli` | `http://localhost/oauth/callback` (any port) | pre-registered public id, user sets `oauth.clientId` in `settings.json` |
| Antigravity | `https://antigravity.google/oauth/client-metadata.json` | `https://antigravity.google/oauth-callback` | CIMD |

Not supported: the Gemini app (gemini.google.com: redirect/PKCE undocumented by Google) and Gemini Enterprise (needs a confidential client with secret). Cursor's legacy `cursor://` redirect is not accepted (private-use schemes are refused).

All clients are public (`token_endpoint_auth_method: none`), PKCE S256 is mandatory, `resource` must equal `<origin>/api/mcp` when sent. Each local client (Claude Code, Cursor, Gemini CLI) gets its own connection per machine; it shows up and is revoked like any other.

### Redirect matching
- https redirects match byte for byte (no trailing-slash, prefix or case tolerance).
- Loopback redirects (RFC 8252 §7.3) are declared **without port**: `http://localhost/<path>`, `http://127.0.0.1/<path>` or `http://[::1]/<path>`. They accept exactly that host and path on any port 1-65535; anything else (another host such as `localhost.evil.com`, userinfo, query, fragment, another path, `https://localhost`) is rejected. The token exchange still requires the exact `redirect_uri` (port included) used at `/authorize`.
- The consent screen shows the client name and the host the code returns to (`localhost (en esta computadora)` for loopback), plus a line to approve only a connection the user started.

### Adding a new client
1. Get from the vendor's docs its `client_id` (CIMD URL if it supports Client ID Metadata Documents, otherwise pick a pre-registered public id: lowercase letters, digits and dashes, 2-64 chars, e.g. `pricing-mcp-<client>`) and its **exact** redirect URIs.
2. Append an entry `{"client_id", "name", "redirect_uris"}` (the `name` is shown on the consent screen), set the full list in the backend environment and restart. Redirects must be https, or loopback http declared without port. A malformed list fails at startup with a clear error (non-loopback http, loopback with a port, fragments, userinfo, other schemes, duplicates).
3. Verify: start the connection from the new client; an unknown client or redirect gets a plain error page and no redirect.
4. Clients that only support dynamic client registration (RFC 7591) cannot connect: `app/mcp/clients.py` has the pluggable `ClientRegistry` if that is ever approved (implement the protocol and advertise `registration_endpoint`, with redirect allowlist, rate limit and admin revocation).

### Tools and parity
Tools are derived from the Publicaciones ML / Métricas ML / promos endpoints (their query parameters become the tool arguments). `tests/mcp/test_mcp_parity.py` fails when one of those endpoints is added or gains a parameter or response field the MCP does not expose: add the endpoint to `CATALOG` (or to `EXCLUDED_ROUTES` with a reason) in `app/mcp/tools.py`.

### AI writes (scope `pricing.write`)
Writes through MCP need **both** the permission `mcp.escribir` (new, critical, seeded to ADMIN only; separate from `mcp.conectar`) and the OAuth scope `pricing.write` on the token. The scope is granted at consent **by permission, not by what the client asked**: a user holding `mcp.escribir` gets `pricing.read pricing.write` even when the client asks only for `pricing.read` (ChatGPT does unless the 401 challenge names the scopes, which it now does); a user without it gets a read-only token even when the client asks for `pricing.write` (the consent card says "Solo lectura: no tenés permiso para modificar (mcp.escribir)"). The token response returns the granted `scope`. Connections made before the user got `mcp.escribir` keep their read-only token (refreshes included): to write, the user removes the connector in the client and connects again. Every write tool goes plan → confirm token (single use, 15 min) → apply, through the app's own endpoints as the user, so the endpoint permissions (`promos.escribir`, `ml_publicaciones.pausar`, price edit, `pxq.escribir`, the Tienda ones below) and the per-action switches (`PROMOS_WRITE_ENABLED`, `ML_ITEM_STATUS_WRITE_ENABLED`, `PXQ_WRITE_ENABLED`) still apply underneath. Prices have no server cap (owner 23/12, `guards.py`): the order's limits (`max_items`, `max_cambio_pct`, `max_baja_pct`, `max_suba_pct`, `min_markup_pct`) are all optional and only block when they were sent. Any price change over 10% up or down (`sube_mas_10` / `baja_mas_10`), a first load (`primera_carga`) and a markup outside the C1 band (`fuera_de_banda`, `banda_no_disponible`), a negative markup (`a_perdida`) and an unknown one (`sin_markup`) are warnings in the row's `aviso`; the plan sorts the big changes first and lists every marked row in `cambios_grandes` (old price, new price, %, markup), and the applied row keeps the warning in `mcp_write_actions.detalle`. That holds for promos too (their % is against the applied promo, else the price without promo). A list price row says in `tambien_cambia` which cuotas and which following Web Transferencia move with it. A row whose value moved since the plan is `rechazada` and the apply answer carries `plan_nuevo` (those rows planned again, with their own token). A price that cannot be calculated (no cost, price <= 0) is `bloqueada`. Every write and undo is a row in `mcp_write_actions`.

Tienda prices (`/tienda`): `tienda_sugerido_cambiar` sets a product's individual Sugerido markup through `PATCH /api/markups-tienda/productos/{id}/markup-sugerido` (`productos.gestionar_markups_tienda`); `tienda_web_transferencia_cambiar` sets the Web Transferencia % of a product through `PATCH /api/productos/{id}/web-transferencia` (`productos.toggle_web_transferencia`), sending its current "preservar %" and "sigue Clásica" switches unchanged (a product that does not participate needs `activar: true` on its item, else it is `bloqueada` as `no_participa`; it never turns it off; that save also queues the Tienda Nube push, as on the screen). The screen permission is checked when planning (refused as `denegada`, no plan stored) and again by the endpoint at apply (row `denegada` if it was revoked meanwhile). The order's limits and the warnings are measured on the derived price/markup (Sugerido price and total markup; Web Transferencia price and real markup), previewed with the screen's own computation. A Sugerido can be asked as `markup_sugerido` (added to the Clásica), `markup_total` or `precio_sugerido`; the row says which in `pedido`. A product without a Clásica takes `markup_clasica` (per item or for the order; missing: `falta_clasica`, naming the products) and gets two rows, first Clásica then Sugerido, applied on the one confirmation; if the Clásica is not written its Sugerido is `rechazada`. A Web Transferencia order under the Setup Markups floor is written at the number asked (`bajo_piso` warning) and marks the product in `producto_precio_origen` (`column_key` `precio_web_transferencia`, `origen` `mcp_bajo_piso`): recomputes skip the floor for it until a screen save, the bulk calculation or the undo deletes the mark. Every other product keeps the floor. The existing `lista_tipo` web / pvp of the list price tools are unchanged.

#### Turning AI writes off
- Normal path: Gestión → **Acciones IA** → "Escritura de la IA" switch → Apagada. Stored in `ml_pub_settings` key `mcp_write` (`enabled`; without a row the default is `ML_PUB_MCP_WRITE_ENABLED`, OFF), effective on the next call; API `PUT /api/admin/mcp/escritura {"habilitado": false}` (`mcp.escribir`).
- Server override (wins over the DB switch, survives a broken settings table): set `MCP_WRITE_KILL_SWITCH=true` in the backend environment and restart. The page then shows the switch locked with "La escritura de la IA está bloqueada desde el servidor. No se puede encender desde acá." and `GET /api/admin/mcp/escritura` returns `"fuente": "kill_switch"`. `ML_PUB_KILL_SWITCH=true` also forces AI writes off, but it is the broader escape hatch of the ML publications store (it stops its workers too); use it only when everything ML-side must stop.
- While writes are off, write tools and undo answer 503; reads keep working.

#### Undoing an agent action
- Normal path: Gestión → **Acciones IA** → **Deshacer** on the row (or **Deshacer plan** for every row of the same order) → motivo → **Preparar** → review the rows (**Lista** / **Bloqueada** with the reason) → **Confirmar**. The undo runs through the same guards (plan → token → apply, permissions, kill switch) and is logged as a new row with `undo_of_id`; the original shows as "Deshecha".
- API: `POST /api/admin/mcp/acciones/deshacer/plan` (`{"accion_ids": [..]}` or `{"plan_id": ".."}` + `motivo`) then `POST /api/admin/mcp/acciones/deshacer/aplicar` (`plan_id` + `confirm_token`). 409 = used, expired or foreign token: prepare a new plan.
- Sugerido, Web Transferencia and a first Clásica are restored by `app/mcp/write/restore.py` (no screen save puts back "no price"): the Clásica goes through the usual deletion (copy + history), a Sugerido row the action created is removed, and a web price that moved since with the dollar or the cost is recomputed for the old %. A whole plan is undone newest row first.
- Not undoable (row comes back `bloqueada`): a promo ML no longer offers (cannot be re-enrolled), a price someone changed after the action (never overwritten; for a Clásica or PVP also any of its cuotas), and an action already undone.

#### First Clásica load from an AI
- Tool `clasica_primera_carga` (items `item_id` + `markup`, optional limits): only products WITH cost (costo SI in pesos) and WITHOUT an ML Clásica price. The price is the bulk-markup calculator's (`precio_por_markup`), written through `POST /api/precios/aplicar-markup-masivo` with `solo_sin_clasica: true`, so the endpoint itself refuses a product whose Clásica appeared meanwhile ("El producto ya tiene precio Clásica: la primera carga no lo pisa"). History: the endpoint's usual `historial_precios` + `auditoria_precios` rows, plus one `mcp_write_actions` row per product (detalle `primera_carga ...`, with `(aprobada por usuario #N)` when it was approved in the app).
- The plan shows per product cost, proposed Clásica, markup and the Sugerido it yields (Clásica markup + the product's or brand's Sugerido). No cap; the order's minimum markup blocks only if it was sent and the C1 band is a warning; `borrado_automatico` warns when the days-without-stock rule of the daily deletion already matches the product.
- Any first Clásica (this tool, a Sugerido order, `precio_lista_cambiar`, `precios_markup_masivo`) needs `mcp.aprobar_primera_clasica`. Whoever holds it confirms in the chat like any order (owner 23/12; re-read at apply). Asked by anyone else, the plan lives 24 h and applies only after approval: Gestión → **Acciones IA** → **Por aprobar** → **Aprobar** (API `GET /api/admin/mcp/acciones?estado=por_aprobar`, `POST /api/admin/mcp/planes/{plan_id}/aprobar`). Before that, apply answers `sin_aprobar` and writes nothing; the approver's permission is re-read at apply.
- Permission `mcp.aprobar_primera_clasica` (critical) is seeded to the ADMIN role (owner 22/12; SUPERADMIN implicit). The proposer may approve their own plan: the approval is always a human click in the app, no MCP tool approves. Approving also needs `mcp.escribir`, like every Acciones IA route. To take it from someone, revoke it by user override or from the role.

#### Removing `mcp.escribir` from a user
Admin → Usuarios → the user → permissions: revoke `mcp.escribir` (user override `concedido = false`, or remove it from the role). Their next write is denied; their connections keep reading. To cut reading too, revoke the connection or `mcp.conectar` (see "Revoking a connection").

## 10) Read-only diagnostics against production (PgBouncer)

The application reaches PostgreSQL through PgBouncer in **transaction pooling** mode: a server connection is handed to
another client as soon as each transaction ends. A session-level setting therefore outlives your script and lands on
whoever gets that connection next.

- **Never** run a plain `SET <setting> = ...` (session level) through the application engine, a connection listener
  (`@event.listens_for(Engine, "connect")`) or a pooled `psql`. On 2026-11-18 a diagnostic script ran
  `SET default_transaction_read_only = on` on each new connection and poisoned pooled server connections: the API's
  writes failed with `ReadOnlySqlTransaction` until the pool was recycled.
- For a read-only diagnosis, make **each transaction** read-only instead: `SET TRANSACTION READ ONLY` (or
  `BEGIN READ ONLY`) as the first statement of the transaction, or `SET LOCAL ...`, both of which end with it.
- If it already happened: recycle PgBouncer's server connections (`RECONNECT` on the admin console, or restart
  PgBouncer), then check that no API write fails with `ReadOnlySqlTransaction` (`journalctl -u pricing-api`).

## 11) Internal service token (crons, workers -> /api/gbp-parser and /api/sync*)

Los crons, los workers y la propia API llaman a `/api/gbp-parser` (y pueden llamar a `/api/sync*` y
`/api/recalcular-markups`) sin login, directo a `127.0.0.1:8002`. Desde el fix de `fix/localhost-bypass` venir de
localhost **no alcanza**: nginx también está en localhost, así que cualquier pedido de internet lo parecía. Un llamado
anónimo pasa solo si:

- llega directo a uvicorn (sin `X-Forwarded-For`, `X-Real-IP`, `Forwarded`, `Via` ni ningún `CF-*`), y
- trae `X-Internal-Token` igual a `INTERNAL_SERVICE_TOKEN`.

Los llamadores no cambian: `app/core/internal_auth.py` agrega el header a todo pedido `httpx` o `requests` al host
y puerto de `GBP_PARSER_URL` (loopback), en cada proceso que importa `app`. Quien llame a la API de otra forma (curl,
`urllib`, un script que no importa `app`) tiene que mandar el header él mismo, o un JWT.

**Antes del deploy** (si no, todos los syncs reciben 401):

1. Generar un valor largo al azar (`python3 -c "import secrets; print(secrets.token_urlsafe(48))"`) y agregarlo como
   `INTERNAL_SERVICE_TOKEN=` en `/srv/apps/pricing-app/backend/.env`. No imprimir el `.env`.
2. Deploy y reinicio de `pricing-api`, `pricing-worker` y `pricing-worker-ml` (los crons leen el `.env` en cada corrida).
3. Verificar a los 10 minutos (los crons de `/etc/cron.d/pricing-app` y `pricing-app-faltantes` corren cada 4 a 15
   minutos, y llaman directo a uvicorn, así que no aparecen en el log de nginx):
   - `journalctl -u pricing-api --since '-10 min' --no-pager | grep -c 'gbp-parser.* 401'` da 0;
   - `journalctl -u pricing-api --since '-10 min' --no-pager | grep -c 'gbp-parser.* 200'` da más que 0;
   - desde afuera, `curl -s -o /dev/null -w '%{http_code}' -X POST https://<host>/api/sync` da 401.
   Si aparecen 401 de gbp-parser: falta la variable en el `.env` o un servicio no se reinició.

Rotar: cambiar el valor en el `.env` y reiniciar los tres servicios. Sin la variable no hay acceso anónimo (falla
cerrado).

## 12) ML Side Panel extension: publish a new version

La extensión de Chrome **ML Side Panel** vive en `extensions/ml-sidepanel/` y Pricing la sirve desde su propio
checkout: `GET /api/extension/ml-sidepanel/descargar` arma el zip en memoria (sin `tests/`, `screenshots/` ni archivos
ocultos) y lo cachea por versión, y `GET /api/extension/ml-sidepanel/version` devuelve la versión del manifest. Las
dos piden login.

Para publicar una versión nueva:

1. En el PR que cambia la extensión, subir `version` en `extensions/ml-sidepanel/manifest.json` (por ejemplo
   0.8.4 → 0.8.5). Sin subir la versión, el zip cacheado no cambia y las extensiones instaladas no avisan.
2. Correr sus tests: `NODE_PATH=frontend/node_modules node --test extensions/ml-sidepanel/tests/*.test.mjs` y
   `run_tests.sh frontend frontend/src/test/extensionUpdateCheck.test.js`.
3. Si cambian las pantallas de `chrome://extensions` de la guía, regenerar las capturas (Chromium headless, en
   español): `PLAYWRIGHT_FROM=<carpeta con playwright en node_modules> node
   extensions/ml-sidepanel/tests/screenshots-guia.mjs frontend/src/assets/extensionGuia`.
4. Mergear y deployar: no hay otro paso. El deploy actualiza el checkout de prod, el endpoint sirve la versión nueva
   y la extensión instalada (0.8.4 o posterior) muestra "Hay una versión nueva (x.y.z): descargala" la próxima vez
   que se abre Pricing.

## 13) Repair the cost of Servicios lines in the GBP metrics

GBP's Servicios items (`tb_item.cat_id = 67`: Tienda Nube discounts and shipping, e.g. 2954 "Descuento pago tienda
nube") have no product cost. Before the rule in `costo_si.lote` (`sql_es_servicio`) they took GBP's placeholder list
cost (USD 0.50), and a discount line (quantity -1) was stored with a negative cost. The crons now store a service line
with cost and markup NULL ("sin costo") and ganancia = monto (Tienda Nube: monto minus commission).
`backend/app/scripts/reparar_costo_servicios_metricas.py` repairs the rows stored before that, in
`ventas_tienda_nube_metricas` and `ventas_fuera_ml_metricas`. Run it in prod only with the owner's OK.

- **Dry-run (default, read-only transaction, all history):** `python app/scripts/reparar_costo_servicios_metricas.py`
  (optionally `--desde YYYY-MM-DD --hasta YYYY-MM-DD`). It prints, per table and item, rows, Σ costo and Σ ganancia
  before -> after, sample rows, totals, and the table's count of `costo_total <= 0` before -> after.
- **Apply:** add `--apply`. It first copies every row it changes into `<table>_backup_servicios_<YYYYMMDDHHMM>` (one
  per table, names printed), then rewrites them in one transaction per table. A post-write guard rolls the table back
  and raises if any service row still has a cost or another ganancia.
- **Rollback:** `python app/scripts/reparar_costo_servicios_metricas.py --rollback <table>_backup_servicios_<...>`
  puts the backed-up cost, ganancia and markup of those rows back (one call per backup table).
- **Check:** a second dry-run finds 0 rows per table.


## 14) GBP documents whose lines arrived without their header (costo SI)

The header syncs read GBP by document date (`sync_commercial_transactions_guid --days 7`, the incremental from the
1st of the month); the lines come by id. An invoice dated weeks back but loaded today gets its lines and not its
header, so its purchase is out of the costo SI and GBP's list 1 rewrite at its load reads as a manual change (a reset).
`sync_all_incremental` now runs "Cabeceras faltantes" right after the lines (`app.services.ct_cabeceras_faltantes`):
it asks GBP for every document with lines in the last 120 days and no header, by `ctTransaction`, and inserts the
header with the 5-minute sync's own column mapping (`app.services.ct_cabecera_gbp`); the header trigger queues its
products for the costo SI drain. Only ids below the mirror's `max(ct_transaction)`: the ones above are the 5-minute
sync's, and inserting one would move its mark past the receipts and payments in between. At most 50 documents and 60 s
of GBP per run; three failed requests in a row end the run.

For a longer window, or to see the effect first:

- **Dry-run (default, nothing kept):** `python -m app.scripts.costo_si_cabeceras_faltantes --desde 2026-10-01`. It
  prints the documents with lines and no header and the header GBP returns for each, the ct_transaction gaps since
  then (with and without lines), the list 1 bursts with no header and which fetched header explains each, and every
  product whose current costo SI changes, before and after (recomputed inside a transaction it rolls back).
- **Apply:** add `--aplicar`: prints the same before/after, then inserts the headers in committed batches of 20; the
  drain recomputes the queued products. Every transaction sets its own `lock_timeout` / `statement_timeout` (`SET
  LOCAL`, PgBouncer transaction mode).
- **Check:** a second dry-run lists 0 documents.

## 15) Costo SI L-TAPO-2: list rewrites at an invoice load, and PCs without a bill of materials

Two rule changes (17/12):
- **L23:** a list 1 row that GBP writes in the same minute as the load (`ct_cd`) of a purchase invoice carrying that
  product is part of the purchase, so it does not reset the average (`fuentes.SEGUNDOS_REESCRITURA = 60`). Before, the
  window was 1 s.
- **L22:** a PC (cat 47) without a bill of materials gets a costo SI from its own purchases, like any other product.
  A PC with a bill of materials still costs the sum of its parts.

To re-cost the products these changes move, run on `apps` from `/srv/apps/pricing-app/backend`:
- **Dry-run:** `venv/bin/python -m app.scripts.costo_si_l_tapo_2 --desde 2026-10-01`. It recomputes each product in
  batches of 50 inside a savepoint that is rolled back, and prints every product whose costo SI changes, before and
  after, grouped by rule.
- **Apply:** add `--aplicar`. It prints the same report, then queues the products for the costo SI drain in committed
  batches of 50. The drain recomputes them and re-costs their sales. Every transaction sets its own limits with
  `SET LOCAL`.

## 16) GBP customers (`app.services.clientes_gbp_sync`)

| Job | Reads | Resumes from |
|---|---|---|
| `sync_customers_hybrid --minutes 30`, every 15 minutes | Creations and edits, by GBP's last change | 30 minutes before the last change it read |
| Customers step of `sync_all_incremental`, every 5 minutes | Creations, by number | 200 numbers before the highest one it read |
| `sync_customers_hybrid` without arguments, Sundays | Every customer, by blocks of 10,000 numbers | The first one |

- **Cursors:** `worker_job_state`, rows `clientes_gbp.por_cambios` and `clientes_gbp.por_numero` (`detail.cursor`,
  `last_success_at` = last time it moved). A failed or empty read, or a customer that cannot be saved, leaves the cursor
  where it was. To read again from further back, set an older `cursor`.
- **Old customers:** those missing since before 2026-12-23 12:00 (`ARREGLO_DESDE`) are only counted by the Sunday run
  (`viejos_que_faltan` in `customers_hybrid_full.log`). Those we have behind are brought up to date.
- **Edited in Pricing** (`cliente_correcciones`, one row per field): a correction stands while GBP keeps the value it
  had then (`valor_gbp`). If GBP changes it later, GBP's enters and the row stays with `reemplazada_el` and
  `valor_gbp_nuevo`, which the customer's card shows under Auditoría. A GBP change dated before the correction
  (`editado_el`) never replaces it.
- **When that rule starts:** once a run without arguments reads every block, noted in `worker_job_state`, row
  `clientes_gbp.al_dia`. Before it, our copy may be behind, so a correction is saved without knowing what GBP has
  (`valor_gbp` NULL) and stands; that run fills it in. Run it once right after the deploy instead of waiting for Sunday.
- **Edited before that table existed:** only `tb_customer.updated_at` tells them, so all their contact data stays until
  the Sunday run compares them with GBP. It logs `correcciones_reconocidas`, and in `clientes_a_revisar` the customers
  GBP changed after our copy, where nothing says which value is newer (ours stays). No sync nor edit may write
  `updated_at`. The old sync did, up to 30 minutes after adding a customer: 35 minutes are allowed to those added before
  the first run of this code, noted in `worker_job_state`, row `clientes_gbp.corte` (never edit it).
