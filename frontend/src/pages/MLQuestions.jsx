/**
 * MLQuestions — Panel for the MercadoLibre pre-sale questions bot.
 *
 * Shows a live list of `ml_bot_questions` (SSE-driven reload, REST refetch
 * per ADR-8), lets a human take over / edit / publish-now / hold a question,
 * toggles the bot on/off, and exposes the business-knowledge config +
 * few-shot examples editors. Every action is also enforced backend-side —
 * this page only hides/disables UI, it never trusts itself for authz.
 */

import { useState, useEffect, useCallback, useMemo, useRef, Fragment } from 'react';
import { useReactTable, getCoreRowModel } from '@tanstack/react-table';
import { useSSEChannel } from '../hooks/useSSEChannel';
import { usePermisos } from '../contexts/PermisosContext';
import api from '../services/api';
import ModalTesla from '../components/ModalTesla';
import { ResizableTableShell } from '../components/ml-bot/ResizableTableShell';
import { PaginationBar } from '../components/ml-bot/PaginationBar';
import {
  COLUMN_SIZING_STORAGE_KEYS,
  useColumnSizing,
  loadColumnSizing,
  saveColumnSizing,
} from '../components/ml-bot/useColumnSizing';
import {
  STATUS_LABELS,
  STATUS_BADGE_CLASS,
  MESSAGE_BOT_STATUS_LABELS,
  MESSAGE_BOT_STATUS_BADGE_CLASS,
  MESSAGE_BOT_STATUS_FILTER_OPTIONS,
  FALLBACK_REASON_LABELS,
} from '../components/ml-bot/statuses';

// Re-exported for the existing unit tests (`MLQuestions.test.jsx` imports
// these from './MLQuestions') — see PR4 (ml-bot-panel-operador, design
// ADR-3): implementation now lives in components/ml-bot/useColumnSizing.
// eslint-disable-next-line react-refresh/only-export-components
export { loadColumnSizing, saveColumnSizing };
import {
  Bot,
  RefreshCcw,
  AlertTriangle,
  Loader,
  Clock,
  UserCheck,
  Send,
  PauseCircle,
  RotateCcw,
  Settings,
  Power,
  Plus,
  Trash2,
  ShieldAlert,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  Server,
  Braces,
  MessagesSquare,
  Info,
  History,
  Pencil,
  Package,
  CheckCheck,
  Sparkles,
  Undo2,
} from 'lucide-react';
import styles from './MLQuestions.module.css';
import phone from '../styles/phone.module.css';

// 60s polling fallback (panel-v2 requirement #4b) — the panel must never
// depend solely on SSE for reload; this is a safety net regardless of the
// SSE cross-worker delivery path (backend already routes through Redis
// pub/sub, mirroring the working `claims:updated` channel).
const POLL_INTERVAL_MS = 60_000;

// Fallback link builder when a row has no `item_permalink` (rows ingested
// before panel-v2, or enrichment failed at ingest time). ML's public item
// URLs use a hyphen after the 3-letter site prefix (MLA123 -> MLA-123).
function buildFallbackItemLink(itemId) {
  if (!itemId) return null;
  const match = /^([A-Za-z]{3})(\d+)$/.exec(itemId);
  if (!match) return null;
  return `https://articulo.mercadolibre.com.ar/${match[1]}-${match[2]}`;
}

// Item #5 (PR de pulido): curated model list per provider for the
// `llm_providers` roster editor's dropdown, so operators pick a known-good
// model instead of typing free text. Kept as a frontend constant — the
// roster JSON in `ml_bot_config` remains the source of truth; a free-text
// escape hatch (`__custom__`) always covers a model not in this list.
//
// Every id here must actually exist at its provider. An unknown id answers
// 4xx, which the backend treats as a permanent error (no retry), so the
// provider drops out of the rotation silently and its share goes to whoever
// is left — that is exactly how groq ended up answering 100% of questions
// before PR #1004. "Curated" is only worth anything if it is verified.
//
// The FIRST entry of each list is what `addEntry` applies when an operator
// adds a provider, so it must match the backend default in
// `provider_rotation._known_provider_specs`.
//
// Verify before editing (openrouter needs no auth):
//   curl -s https://openrouter.ai/api/v1/models | jq -r '.data[].id'
//   curl -s -H "Authorization: Bearer $CEREBRAS_API_KEY" \
//     https://api.cerebras.ai/v1/models | jq -r '.data[].id'
// Exported for tests only (same convention as the column-sizing helpers
// below): a unit test pins these ids so the dropdown cannot drift back to
// models the providers reject.
// eslint-disable-next-line react-refresh/only-export-components
export const LLM_PROVIDER_MODELS = {
  groq: ['openai/gpt-oss-120b', 'openai/gpt-oss-20b', 'qwen/qwen3.8-27b'],
  cerebras: ['gpt-oss-120b', 'zai-glm-4.7', 'gemma-4-31b'],
  openrouter: [
    'openrouter/free',
    'nvidia/nemotron-3-super-120b-a12b:free',
    'thinkingmachines/inkling:free',
    'google/gemma-4-31b-it:free',
  ],
};
const LLM_ROSTER_CONFIG_KEY = 'llm_providers';
const CUSTOM_MODEL_OPTION = '__custom__';

// PR1 (ml-bot-panel-operador) — offset-based pagination, fixed page size,
// matching the server default.
// ponytail: `order_by` is deliberately NOT added here — it needs a whitelist
// plus an `id DESC` tiebreaker or offset pages interleave (deferred, see
// design ADR-1). Known accepted drift: both lists are SSE-refetched and
// ordered DESC-by-arrival with no tiebreaker, so a row can duplicate or be
// skipped across pages when a new row arrives mid-session. This is bounded
// and strictly better than the previous silent truncation at a hardcoded
// limit=100 of a much larger total.
const PAGINATION_PAGE_SIZE = 50;

// Phase 5 (PR3) — ML Bot postventa messages tab. Read-only MVP: no reply /
// take-over actions yet (deferred to a future drafting slice). Mirrors the
// backend's raw `moderation_status` values (design §Schema); anything not
// in this map still renders via the raw fallback so ML contract drift never
// hides a badge silently.
const MESSAGE_STATUS_LABELS = {
  clean: 'Limpio',
  pending: 'Pendiente de revisión',
  flagged: 'Marcado',
};

// `MESSAGE_BOT_STATUS_LABELS`/`MESSAGE_BOT_STATUS_BADGE_CLASS` (bot_status
// lifecycle labels/badges for the Mensajes tab thread-header) now live in
// components/ml-bot/statuses.js — see PR4 (ml-bot-panel-operador, ADR-3).

// States a thread's anchor message may be taken over from (mirrors backend
// `_MESSAGE_TAKE_OVER_SOURCE_STATES` — keep both in sync).
// `sending` is deliberately absent: a row whose send is in flight must not
// be actionable, or an operator could steal it mid-call and end up sending the
// same draft to the buyer twice. It still renders a label ('Enviando…') so the
// state is visible rather than a bare status string.
const MESSAGE_TAKE_OVER_STATES = ['awaiting_human', 'blocked_claim', 'failed'];

// Phase 6 (PR3) — "Pendientes" tab: back-office task lane for derive-to-admin
// requests (design "Interfaces / Contracts"). Independent lifecycle from
// both `status` (Preguntas) and `bot_status` (Mensajes) above.
const PENDING_STATUS_LABELS = {
  new: 'Nuevo',
  in_progress: 'En progreso',
  done: 'Resuelto',
  cancelled: 'Cancelado',
};

const PENDING_STATUS_BADGE_CLASS = {
  new: 'badgeWarning',
  in_progress: 'badgeInfo',
  done: 'badgeSuccess',
  cancelled: 'badgeNeutral',
};

const PENDING_SOURCE_LABELS = {
  bot_derived: 'Bot',
  manual: 'Manual',
};
// ML post-sale conversation link (T0.2 verified — orchestrator instruction):
// query string intentionally omitted.
function buildMlConversationLink(packId) {
  if (!packId) return null;
  return `https://www.mercadolibre.com.ar/ventas/nueva/mensajeria/${packId}`;
}

// Item #5 (PR de pulido): structured editor for the `llm_providers` roster
// key — a small picker UI over the same JSON the panel already round-trips
// through the generic config text input. Falls back gracefully to an empty
// roster on unparseable JSON (never throws — matches the backend's own
// fail-safe roster parsing in `provider_rotation.py`).
function LlmProviderRosterEditor({ value, onChange }) {
  let entries;
  try {
    const parsed = JSON.parse(value || '[]');
    entries = Array.isArray(parsed) ? parsed : [];
  } catch {
    entries = [];
  }

  const commit = (next) => onChange(JSON.stringify(next));

  const updateEntry = (index, patch) => {
    commit(entries.map((entry, i) => (i === index ? { ...entry, ...patch } : entry)));
  };

  const removeEntry = (index) => {
    commit(entries.filter((_, i) => i !== index));
  };

  const addEntry = () => {
    commit([...entries, { name: 'groq', model: LLM_PROVIDER_MODELS.groq[0], enabled: true }]);
  };

  return (
    <div className={styles.rosterEditor}>
      {entries.map((entry, index) => {
        const curated = LLM_PROVIDER_MODELS[entry.name] || [];
        const isCustomModel = !entry.model || !curated.includes(entry.model);
        const enabled = entry.enabled !== false;
        return (
          <div
            key={index}
            className={`${styles.rosterRow} ${enabled ? '' : styles.rosterRowDisabled}`}
          >
            <span className={styles.rosterOrder}>{index + 1}</span>
            <select
              className={styles.rosterSelect}
              aria-label={`Proveedor ${index + 1}`}
              value={entry.name || ''}
              onChange={(e) => updateEntry(index, { name: e.target.value, model: '' })}
            >
              {Object.keys(LLM_PROVIDER_MODELS).map((name) => (
                <option key={name} value={name}>{name}</option>
              ))}
              <option value="">otro (personalizado)</option>
            </select>
            <select
              className={`${styles.rosterSelect} ${styles.rosterModel}`}
              aria-label={`Modelo ${index + 1}`}
              value={isCustomModel ? CUSTOM_MODEL_OPTION : entry.model}
              onChange={(e) => {
                const next = e.target.value;
                updateEntry(index, { model: next === CUSTOM_MODEL_OPTION ? '' : next });
              }}
            >
              {curated.map((model) => (
                <option key={model} value={model}>{model}</option>
              ))}
              <option value={CUSTOM_MODEL_OPTION}>personalizado…</option>
            </select>
            {isCustomModel && (
              <input
                type="text"
                className={`${styles.configInput} ${styles.rosterModel}`}
                placeholder="modelo personalizado"
                value={entry.model || ''}
                onChange={(e) => updateEntry(index, { model: e.target.value })}
              />
            )}
            <label className={styles.rosterSwitch}>
              <input
                type="checkbox"
                className={styles.rosterSwitchInput}
                checked={enabled}
                onChange={(e) => updateEntry(index, { enabled: e.target.checked })}
              />
              <span className={styles.rosterSwitchTrack} aria-hidden="true" />
              Activo
            </label>
            <button
              type="button"
              className="btn-tesla ghost sm"
              onClick={() => removeEntry(index)}
              aria-label="Quitar proveedor"
              title="Quitar proveedor"
            >
              <Trash2 size={16} />
            </button>
          </div>
        );
      })}
      <button type="button" className={styles.rosterAddButton} onClick={addEntry}>
        <Plus size={14} /> Agregar proveedor
      </button>
    </div>
  );
}

// Soft client-side denylist warning (adjudicated nicety) — never blocks,
// only nudges a human editing a manual answer. Backend has no equivalent
// check on human-authored answers (R-502 applies to bot output only).
const PRICE_PATTERN = /\$\s?\d|\b\d+[.,]?\d*\s*(pesos|ars|usd|u\$s)\b/i;
const ADDRESS_PATTERN = /\b(calle|av\.?|avenida|ruta)\s+[a-záéíóúñ.]+\s*\d{2,}/i;

function checkSoftDenylist(text) {
  if (!text) return null;
  if (PRICE_PATTERN.test(text)) return 'contiene posible precio — revisalo antes de publicar';
  if (ADDRESS_PATTERN.test(text)) return 'contiene posible dirección — revisalo antes de publicar';
  return null;
}

// TanStack column-sizing engine (#956 fixed — a hand-rolled resizer failed
// 4x on drag math/specificity), used by the Historial and Pendientes
// tables. We consume the library purely as a column-sizing engine:
// `data: []`, no row model — each body stays hand-rendered. The shared
// `<colgroup>` (driven by `getVisibleLeafColumns()`) is the single source of
// truth for both the TanStack-rendered header row and the body rows under
// `table-layout: fixed`. The Preguntas tab renders row cards and the Mensajes
// tab a master-detail layout instead of a table, so neither has column
// sizing.

// Historial del comprador table (inside the expanded question card) — same
// TanStack column-sizing engine pattern, applied
// to the read-only 5-column buyer-history table. No action buttons here, so
// there's no #956-style clipping concern; sizes are just readable defaults.
const HISTORIAL_COLUMNS = [
  { id: 'fecha', header: 'Fecha', size: 150, enableResizing: false },
  { id: 'pregunta', header: 'Pregunta', size: 200, minSize: 100, maxSize: 600, enableResizing: true },
  { id: 'item', header: 'Item', size: 120, minSize: 80, maxSize: 400, enableResizing: true },
  { id: 'estado', header: 'Estado', size: 90, enableResizing: false },
  { id: 'respuesta', header: 'Respuesta', size: 200, minSize: 100, maxSize: 600, enableResizing: true },
];

// Pendientes tab table (admin-pending queue) — same TanStack sizing-engine
// pattern as the tables above (`data: []`, no row model; the body stays the
// existing hand-rendered `.map()` + `Fragment` + detail row). Nine columns:
// the three text columns (Pack/Comprador, CUIT extraído, Nombre extraído) are
// resizable; the badge/status/date columns stay fixed. Acciones is a fixed
// 340px floor sized for its worst-case row of labeled buttons (Tomar/Liberar
// + Resolver + Cancelar + chevron).
const PENDIENTES_COLUMNS = [
  { id: 'packComprador', header: 'Pack / Comprador', size: 150, minSize: 120, maxSize: 400, enableResizing: true },
  { id: 'origen', header: 'Origen', size: 90, enableResizing: false },
  { id: 'estado', header: 'Estado', size: 100, enableResizing: false },
  { id: 'cuit', header: 'CUIT extraído', size: 150, minSize: 100, maxSize: 300, enableResizing: true },
  { id: 'nombre', header: 'Nombre extraído', size: 130, minSize: 100, maxSize: 400, enableResizing: true },
  { id: 'alertas', header: 'Alertas', size: 120, enableResizing: false },
  { id: 'afip', header: 'AFIP', size: 70, enableResizing: false },
  { id: 'creado', header: 'Creado', size: 150, enableResizing: false },
  { id: 'acciones', header: 'Acciones', size: 340, minSize: 340, maxSize: 340, enableResizing: false },
];

// Stable empty array reference — we never call `getRowModel()`, TanStack
// only needs `data` to satisfy its API shape.
const EMPTY_TABLE_DATA = [];

// The four localStorage keys, `loadColumnSizing`/`saveColumnSizing`, and the
// `useColumnSizing` hook now live in components/ml-bot/useColumnSizing.js —
// see PR4 (ml-bot-panel-operador, ADR-3). Re-exported above for existing
// unit tests.

function secondsRemaining(waitUntil, referenceNow) {
  if (!waitUntil) return null;
  const diff = new Date(waitUntil).getTime() - referenceNow;
  return Math.max(0, Math.round(diff / 1000));
}

function formatCountdown(seconds) {
  if (seconds == null) return '—';
  if (seconds <= 0) return 'Publicando...';
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}:${String(s).padStart(2, '0')}`;
}

// `PaginationBar` (introduced inline in PR1) now lives in
// components/ml-bot/PaginationBar.jsx — see PR4 (ml-bot-panel-operador,
// design ADR-3).

export default function MLQuestions() {
  const { tienePermiso } = usePermisos();
  const puedeVer = tienePermiso('ml_bot.ver');
  const puedeResponder = tienePermiso('ml_bot.responder');
  const puedeConfigurar = tienePermiso('ml_bot.config');
  const puedeEncenderApagar = tienePermiso('ml_bot.on_off');
  const puedeVerMensajes = tienePermiso('ml_bot.messages.ver');
  const puedeResponderMensajes = tienePermiso('ml_bot.messages.responder');
  const puedeVerPendientes = tienePermiso('ml_bot.admin_pending.ver');
  const puedeGestionarPendientes = tienePermiso('ml_bot.admin_pending.gestionar');

  const [activeTab, setActiveTab] = useState('preguntas');

  // Questions list
  const [questions, setQuestions] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [statusFilter, setStatusFilter] = useState('');
  // PR5 (ml-bot-panel-operador) — `fallback_reason` filter, wired to the
  // FastAPI-validated enum query param on GET /ml-bot/questions (an unknown
  // value 422s before this page's body ever runs).
  const [fallbackReasonFilter, setFallbackReasonFilter] = useState('');
  const [fallbackReasonCounts, setFallbackReasonCounts] = useState({});
  const [preguntasOffset, setPreguntasOffset] = useState(0);
  const [preguntasTotal, setPreguntasTotal] = useState(0);
  const [now, setNow] = useState(Date.now());

  // ADR-1 (design #1806): any filter change resets offset=0 in the same
  // state update, via this single per-tab handler, so no individual filter
  // control can forget to reset the page.
  const handleStatusFilterChange = useCallback((value) => {
    setStatusFilter(value);
    setPreguntasOffset(0);
  }, []);

  // Same ADR-1 per-tab reset rule as `handleStatusFilterChange` above.
  const handleFallbackReasonFilterChange = useCallback((value) => {
    setFallbackReasonFilter(value);
    setPreguntasOffset(0);
  }, []);

  // Edit modal
  const [editQuestion, setEditQuestion] = useState(null);
  const [editText, setEditText] = useState('');
  const [actionLoadingId, setActionLoadingId] = useState(null);
  const [actionError, setActionError] = useState(null);

  // Config editor
  const [configItems, setConfigItems] = useState([]);
  const [configLoading, setConfigLoading] = useState(false);
  const [configError, setConfigError] = useState(null);
  const [configDrafts, setConfigDrafts] = useState({});
  const [savingClave, setSavingClave] = useState(null);

  // Few-shot examples
  const [examples, setExamples] = useState([]);
  const [examplesLoading, setExamplesLoading] = useState(false);
  const [newExample, setNewExample] = useState({ question_example: '', answer_example: '', category: '' });
  const [savingExample, setSavingExample] = useState(false);

  // Bot toggle
  const [toggling, setToggling] = useState(false);

  // Messages tab (Phase 5, PR3) — read-only list of ml_bot_messages
  const [messages, setMessages] = useState([]);
  // pack_id -> { items, order_status, total_paid, shipping }, loaded in one
  // batched call alongside the message list (see `cargarMensajes`).
  const [orderContexts, setOrderContexts] = useState({});
  // Monotonic token so a slow order-context response cannot overwrite a newer
  // one (the list is refetched from the SSE channel).
  const orderContextSeq = useRef(0);
  const [messagesLoading, setMessagesLoading] = useState(true);
  const [messagesError, setMessagesError] = useState(null);

  const messageThreads = useMemo(() => {
    if (!messages || messages.length === 0) return [];
    const groups = new Map();
    for (const m of messages) {
      const key = m.pack_id ? `pack:${m.pack_id}` : `buyer:${m.buyer_id || 'unknown'}`;
      if (!groups.has(key)) {
        groups.set(key, {
          key,
          pack_id: m.pack_id ?? null,
          buyer_id: m.buyer_id ?? null,
          buyer_nickname: m.buyer_nickname ?? null,
          messages: [],
        });
      }
      const group = groups.get(key);
      group.messages.push(m);
      if (m.buyer_nickname && !group.buyer_nickname) {
        group.buyer_nickname = m.buyer_nickname;
      }
    }
    for (const g of groups.values()) {
      g.messages.sort((a, b) => {
        const ta = a.received_at ? new Date(a.received_at).getTime() : 0;
        const tb = b.received_at ? new Date(b.received_at).getTime() : 0;
        return ta - tb;
      });
      g.latest_received_at = g.messages[g.messages.length - 1]?.received_at ?? null;
      // Anchor = the most recent message carrying a non-null `bot_status`
      // (design "Draft unit = anchor" — earlier burst messages stay NULL).
      const statused = g.messages.filter((m) => m.bot_status);
      g.anchorMessage = statused.length > 0 ? statused[statused.length - 1] : null;
    }
    return Array.from(groups.values()).sort((a, b) => {
      const ta = a.latest_received_at ? new Date(a.latest_received_at).getTime() : 0;
      const tb = b.latest_received_at ? new Date(b.latest_received_at).getTime() : 0;
      return tb - ta;
    });
  }, [messages]);

  const [buyerFilter, setBuyerFilter] = useState('');
  const [packFilter, setPackFilter] = useState('');
  const [sinPack, setSinPack] = useState(false);
  const [includeModerated, setIncludeModerated] = useState(false);
  const [hasReadFilter, setHasReadFilter] = useState('');
  const [messageBotStatusFilter, setMessageBotStatusFilter] = useState('');
  const [mensajesOffset, setMensajesOffset] = useState(0);
  const [mensajesTotal, setMensajesTotal] = useState(0);

  // ADR-1 (design #1806): same per-tab filter-reset rule as Preguntas —
  // every messages filter control goes through one of these wrappers so
  // offset always resets to 0 alongside the filter change.
  const handleBuyerFilterChange = useCallback((e) => {
    setBuyerFilter(e.target.value);
    setMensajesOffset(0);
  }, []);
  const handlePackFilterChange = useCallback((e) => {
    setPackFilter(e.target.value);
    setMensajesOffset(0);
  }, []);
  const handleSinPackToggle = useCallback(() => {
    setSinPack((prev) => !prev);
    setMensajesOffset(0);
  }, []);
  const handleIncludeModeratedChange = useCallback((e) => {
    setIncludeModerated(e.target.checked);
    setMensajesOffset(0);
  }, []);
  const handleHasReadFilterChange = useCallback((e) => {
    setHasReadFilter(e.target.checked ? 'true' : 'false');
    setMensajesOffset(0);
  }, []);
  const handleMessageBotStatusFilterChange = useCallback((e) => {
    setMessageBotStatusFilter(e.target.value);
    setMensajesOffset(0);
  }, []);

  // Message thread actions (Phase A, PR3) — take-over/edit/send + detail
  // spoiler. Kept separate from the Preguntas action state above since the
  // two tabs act on different entities and can race independently.
  const [editMessage, setEditMessage] = useState(null);
  const [editMessageText, setEditMessageText] = useState('');
  const [msgActionLoadingId, setMsgActionLoadingId] = useState(null);
  const [msgActionError, setMsgActionError] = useState(null);
  // Master-detail selection for the Mensajes tab. Stored as the thread key
  // (not the thread object) so an SSE refetch keeps the same conversation
  // open. The first thread is only a default while nothing was picked: once
  // the operator picks a thread, it never silently swaps for another one.
  // If the picked thread leaves the list (SSE refetch, filter, page), the
  // pane shows a placeholder instead, so a send can never reach a buyer the
  // operator did not choose.
  const [selectedThreadKey, setSelectedThreadKey] = useState(null);
  const selectedThread =
    selectedThreadKey === null
      ? messageThreads[0] ?? null
      : messageThreads.find((t) => t.key === selectedThreadKey) ?? null;
  const selectedThreadGone = selectedThreadKey !== null && selectedThread === null;
  // Pin the default as soon as it is shown: otherwise "the first thread"
  // would follow whatever arrives newest, and the open conversation (and its
  // send button) would change under an operator who never clicked anything.
  const defaultThreadKey = messageThreads[0]?.key ?? null;
  useEffect(() => {
    if (selectedThreadKey === null && defaultThreadKey !== null) {
      setSelectedThreadKey(defaultThreadKey);
    }
  }, [selectedThreadKey, defaultThreadKey]);

  // Pendientes tab (Phase 6, PR3) — admin-pending queue state. Kept separate
  // from the Preguntas/Mensajes state above since it's an independent
  // back-office lane (design "Data Flow").
  const [pendingRequests, setPendingRequests] = useState([]);
  const [pendingLoading, setPendingLoading] = useState(true);
  const [pendingError, setPendingError] = useState(null);
  const [pendingStatusFilter, setPendingStatusFilter] = useState('');
  const [pendingSourceFilter, setPendingSourceFilter] = useState('');
  const [pendingCuitValidFilter, setPendingCuitValidFilter] = useState('');
  const [pendingOffset, setPendingOffset] = useState(0);
  const [pendingTotal, setPendingTotal] = useState(0);
  // Same ADR-1 rule as Preguntas: a filter change resets offset=0 in the same update.
  const cambiarFiltroPendientes = useCallback((setter, value) => {
    setter(value);
    setPendingOffset(0);
  }, []);

  const [expandedPendingId, setExpandedPendingId] = useState(null);
  const [pendingDetail, setPendingDetail] = useState(null);
  const [pendingDetailLoading, setPendingDetailLoading] = useState(false);
  const [pendingDetailError, setPendingDetailError] = useState(null);

  const [pendingActionLoadingId, setPendingActionLoadingId] = useState(null);
  const [pendingActionError, setPendingActionError] = useState(null);

  const [doneModalRow, setDoneModalRow] = useState(null);
  const [doneResolvedCuit, setDoneResolvedCuit] = useState('');

  const [cancelModalRow, setCancelModalRow] = useState(null);
  const [cancelReason, setCancelReason] = useState('');

  const [manualCreateOpen, setManualCreateOpen] = useState(false);
  const [manualCreateForm, setManualCreateForm] = useState({
    pack_id: '',
    buyer_id: '',
    request_type: 'invoice_cuit_change',
    raw_text: '',
    extracted_cuit: '',
    extracted_name: '',
  });
  const [manualCreateSaving, setManualCreateSaving] = useState(false);
  const [manualCreateError, setManualCreateError] = useState(null);

  // Expandable row detail (panel-v2 requirements #3 + #5) — one expanded
  // panel per row with two sections: "Detalle" (full question/answer text,
  // read-only, no take-over required) and "Historial del comprador"
  // (lazy-loaded on demand). Available to any `ml_bot.ver` holder in any
  // status.
  const [expandedId, setExpandedId] = useState(null);
  const [expandedTab, setExpandedTab] = useState('detalle');
  const [historyItems, setHistoryItems] = useState([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState(null);
  const [historyLoadedForId, setHistoryLoadedForId] = useState(null);
  // Tracks the row whose history is currently being requested, so a stale
  // in-flight response (from a row the operator already navigated away
  // from) never overwrites the history of the row that's now expanded.
  const expandedIdRef = useRef(null);

  // Historial del comprador table — same sizing-engine pattern, own
  // localStorage key. There is only ever one expanded row (`expandedId`), so
  // a single shared top-level instance is correct (must NOT be instantiated
  // inside `renderQuestionDetail` — that would violate the Rules of Hooks by
  // calling a hook conditionally/per-row).
  const {
    columnSizing: historialColumnSizing,
    onColumnSizingChange: handleHistorialColumnSizingChange,
    reset: handleResetHistorialColumnSizing,
    hasCustom: hasCustomHistorialColumnSizing,
  } = useColumnSizing(COLUMN_SIZING_STORAGE_KEYS.historial);

  const historialTable = useReactTable({
    columns: HISTORIAL_COLUMNS,
    data: EMPTY_TABLE_DATA,
    columnResizeMode: 'onChange',
    getCoreRowModel: getCoreRowModel(),
    state: { columnSizing: historialColumnSizing },
    onColumnSizingChange: handleHistorialColumnSizingChange,
  });

  // Pendientes table — same sizing-engine pattern, own localStorage key.
  // Independent from the Preguntas/Mensajes/Historial instances (own column
  // defs + own state), so resizing the admin-pending queue never mutates the
  // other tables' persisted widths.
  const {
    columnSizing: pendientesColumnSizing,
    onColumnSizingChange: handlePendientesColumnSizingChange,
    reset: handleResetPendientesColumnSizing,
    hasCustom: hasCustomPendientesColumnSizing,
  } = useColumnSizing(COLUMN_SIZING_STORAGE_KEYS.pendientes);

  const pendientesTable = useReactTable({
    columns: PENDIENTES_COLUMNS,
    data: EMPTY_TABLE_DATA,
    columnResizeMode: 'onChange',
    getCoreRowModel: getCoreRowModel(),
    state: { columnSizing: pendientesColumnSizing },
    onColumnSizingChange: handlePendientesColumnSizingChange,
  });

  // Bot status (visible to ANY ml_bot.ver holder, not just ml_bot.config —
  // Judgment Day fix: the on/off + supervised-mode badges were previously
  // invisible to operators who only had ml_bot.ver/ml_bot.responder).
  const [status, setStatus] = useState(null);

  const cargarStatus = useCallback(async () => {
    try {
      const { data } = await api.get('/ml-bot/status');
      setStatus(data);
    } catch {
      setStatus(null);
    }
  }, []);

  const cargarPreguntas = useCallback(async ({ silent = false } = {}) => {
    if (!silent) setLoading(true);
    setError(null);
    try {
      const params = { limit: PAGINATION_PAGE_SIZE, offset: preguntasOffset };
      if (statusFilter) params.status = statusFilter;
      if (fallbackReasonFilter) params.fallback_reason = fallbackReasonFilter;
      const { data } = await api.get('/ml-bot/questions', { params });
      setQuestions(data.questions);
      setPreguntasTotal(data.total ?? 0);
    } catch {
      // Silent (background) refreshes must not wipe the currently rendered
      // rows / expanded panel on a transient error — only surface the error
      // banner and clear the table on an explicit (non-silent) load.
      if (!silent) {
        setQuestions([]);
        setError('Error al cargar preguntas');
      }
    } finally {
      if (!silent) setLoading(false);
    }
  }, [statusFilter, fallbackReasonFilter, preguntasOffset]);

  // PR5 — per-reason counts (GET /ml-bot/questions/fallback-reason-counts,
  // shipped #1200, previously with zero consumers). Deliberately does NOT
  // send `fallback_reason` itself (the endpoint ignores it on purpose): the
  // whole point of these chips is to rank ALL reasons at once, which a
  // reason filter would collapse to a single bucket. It DOES honour
  // `status`, mirroring the same scoping the row list uses.
  const cargarFallbackReasonCounts = useCallback(async () => {
    try {
      const params = {};
      if (statusFilter) params.status = statusFilter;
      const { data } = await api.get('/ml-bot/questions/fallback-reason-counts', { params });
      setFallbackReasonCounts(data.counts || {});
    } catch {
      setFallbackReasonCounts({});
    }
  }, [statusFilter]);

  const cargarConfig = useCallback(async () => {
    if (!puedeConfigurar) return;
    setConfigLoading(true);
    setConfigError(null);
    try {
      const { data } = await api.get('/ml-bot/config');
      setConfigItems(data.items);
      const drafts = {};
      data.items.forEach((item) => { drafts[item.clave] = item.valor; });
      setConfigDrafts(drafts);
    } catch {
      setConfigError('Error al cargar configuración');
    } finally {
      setConfigLoading(false);
    }
  }, [puedeConfigurar]);

  const cargarExamples = useCallback(async () => {
    if (!puedeConfigurar) return;
    setExamplesLoading(true);
    try {
      const { data } = await api.get('/ml-bot/examples');
      setExamples(data.examples);
    } catch {
      setExamples([]);
    } finally {
      setExamplesLoading(false);
    }
  }, [puedeConfigurar]);

  useEffect(() => {
    if (puedeVer) {
      cargarPreguntas();
      cargarStatus();
      cargarFallbackReasonCounts();
    }
  }, [cargarPreguntas, cargarStatus, cargarFallbackReasonCounts, puedeVer]);

  useEffect(() => {
    if (activeTab === 'config') {
      cargarConfig();
      cargarExamples();
    }
  }, [activeTab, cargarConfig, cargarExamples]);

  const cargarMensajes = useCallback(async ({ silent = false } = {}) => {
    if (!puedeVerMensajes) return;
    if (!silent) setMessagesLoading(true);
    setMessagesError(null);
    try {
      const params = { limit: PAGINATION_PAGE_SIZE, offset: mensajesOffset };
      if (buyerFilter.trim()) params.buyer_id = buyerFilter.trim();
      if (sinPack) {
        params.pack_id = 'none';
      } else if (packFilter.trim()) {
        params.pack_id = packFilter.trim();
      }
      if (hasReadFilter !== '') params.has_read = hasReadFilter === 'true';
      if (includeModerated) params.include_moderated = true;
      if (messageBotStatusFilter) params.bot_status = messageBotStatusFilter;
      const { data } = await api.get('/ml-bot/messages', { params });
      const loaded = data.messages || [];
      setMessages(loaded);
      setMensajesTotal(data.total ?? 0);

      // What the buyer bought + where the shipment is, in ONE batched call
      // for the whole list. Best-effort: this is decision context, never a
      // reason to fail the message list itself.
      // Deliberately NOT awaited: the messages are already in state, and
      // making the list wait on a second round-trip would keep it behind the
      // "Cargando..." placeholder for data it does not need. Best-effort on
      // latency as well as on failure — the context simply appears when it
      // arrives.
      //
      // Sequence-guarded because it is un-awaited: the SSE channel refetches
      // this list, so a slow earlier response could otherwise land after a
      // newer one and show the operator stale purchases. Only the most
      // recently issued request is allowed to write.
      const seq = (orderContextSeq.current += 1);
      const applyContexts = (value) => {
        if (seq === orderContextSeq.current) setOrderContexts(value);
      };

      const packIds = [...new Set(loaded.map((m) => m.pack_id).filter(Boolean))];
      if (packIds.length === 0) {
        applyContexts({});
      } else {
        api
          .get('/ml-bot/messages/order-context', { params: { pack_ids: packIds.join(',') } })
          .then(({ data: ctx }) => applyContexts(ctx.contexts || {}))
          .catch(() => applyContexts({}));
      }
    } catch {
      if (!silent) {
        setMessages([]);
        setMessagesError('Error al cargar mensajes');
      }
    } finally {
      if (!silent) setMessagesLoading(false);
    }
  }, [
    puedeVerMensajes,
    buyerFilter,
    packFilter,
    sinPack,
    includeModerated,
    hasReadFilter,
    messageBotStatusFilter,
    mensajesOffset,
  ]);

  useEffect(() => {
    if (activeTab === 'mensajes' && puedeVerMensajes) {
      cargarMensajes();
    }
  }, [activeTab, puedeVerMensajes, cargarMensajes]);

  // SSE reload for the messages tab — mirrors the questions tab's reload
  // pattern (mounted whenever the operator has the permission, so the tab
  // stays warm across tab switches without a re-fetch storm).
  const reloadMessagesFromSSE = useCallback(() => {
    if (puedeVerMensajes) {
      cargarMensajes({ silent: true });
    }
  }, [puedeVerMensajes, cargarMensajes]);

  useSSEChannel('ml_bot:messages', reloadMessagesFromSSE, { enabled: puedeVerMensajes });

  // Pendientes tab — list load (lazy on tab switch, mirrors cargarMensajes).
  const cargarPendientes = useCallback(async ({ silent = false } = {}) => {
    if (!puedeVerPendientes) return;
    if (!silent) setPendingLoading(true);
    setPendingError(null);
    try {
      const params = { limit: PAGINATION_PAGE_SIZE, offset: pendingOffset };
      if (pendingStatusFilter) params.status = pendingStatusFilter;
      if (pendingSourceFilter) params.source = pendingSourceFilter;
      if (pendingCuitValidFilter !== '') params.cuit_valid = pendingCuitValidFilter === 'true';
      const { data } = await api.get('/ml-bot/admin-pending', { params });
      setPendingRequests(data.requests || []);
      setPendingTotal(data.total ?? 0);
    } catch {
      if (!silent) {
        setPendingRequests([]);
        setPendingError('Error al cargar pendientes');
      }
    } finally {
      if (!silent) setPendingLoading(false);
    }
  }, [puedeVerPendientes, pendingStatusFilter, pendingSourceFilter, pendingCuitValidFilter, pendingOffset]);

  useEffect(() => {
    if (activeTab === 'pendientes' && puedeVerPendientes) {
      cargarPendientes();
    }
  }, [activeTab, puedeVerPendientes, cargarPendientes]);

  // Detail/prefill view — lazy-loaded per row (design: `suggested_ack_template`
  // and `superseded_values` are computed/carried server-side, never on the FE).
  const abrirDetallePendiente = async (row) => {
    if (expandedPendingId === row.id) {
      setExpandedPendingId(null);
      setPendingDetail(null);
      return;
    }
    setExpandedPendingId(row.id);
    setPendingDetail(null);
    setPendingDetailError(null);
    setPendingDetailLoading(true);
    try {
      const { data } = await api.get(`/ml-bot/admin-pending/${row.id}`);
      setPendingDetail(data);
    } catch {
      setPendingDetailError('Error al cargar el detalle');
    } finally {
      setPendingDetailLoading(false);
    }
  };

  const refreshExpandedPendingDetail = async (id) => {
    if (expandedPendingId !== id) return;
    try {
      const { data } = await api.get(`/ml-bot/admin-pending/${id}`);
      setPendingDetail(data);
    } catch {
      // Keep whatever detail was already rendered on a transient refresh error.
    }
  };

  const runPendingAction = async (fn, id) => {
    setPendingActionLoadingId(id);
    setPendingActionError(null);
    try {
      await fn();
    } catch (err) {
      setPendingActionError(err?.response?.data?.detail || err?.message || 'No se pudo completar la acción');
    } finally {
      await cargarPendientes();
      await refreshExpandedPendingDetail(id);
      setPendingActionLoadingId(null);
    }
  };

  const handleClaimPending = (row) => runPendingAction(async () => {
    await api.post(`/ml-bot/admin-pending/${row.id}/claim`);
  }, row.id);

  const handleReleasePending = (row) => runPendingAction(async () => {
    await api.post(`/ml-bot/admin-pending/${row.id}/release`);
  }, row.id);

  const openDoneModal = (row) => {
    setDoneModalRow(row);
    setDoneResolvedCuit(row.extracted_cuit || '');
    setPendingActionError(null);
  };

  const closeDoneModal = () => {
    setDoneModalRow(null);
    setDoneResolvedCuit('');
  };

  // Fiscal audit trail (design decision #5) — a bare status flip is not
  // enough, `resolved_cuit` must be captured. Empty/blank always blocks.
  const handleConfirmDone = () => {
    if (!doneResolvedCuit.trim()) return;
    const row = doneModalRow;
    runPendingAction(async () => {
      await api.post(`/ml-bot/admin-pending/${row.id}/done`, { resolved_cuit: doneResolvedCuit.trim() });
      closeDoneModal();
    }, row.id);
  };

  const openCancelModal = (row) => {
    setCancelModalRow(row);
    setCancelReason('');
    setPendingActionError(null);
  };

  const closeCancelModal = () => {
    setCancelModalRow(null);
    setCancelReason('');
  };

  const handleConfirmCancel = () => {
    const row = cancelModalRow;
    runPendingAction(async () => {
      await api.post(`/ml-bot/admin-pending/${row.id}/cancel`, { reason: cancelReason.trim() });
      closeCancelModal();
    }, row.id);
  };

  // Manual-create trigger — blank from Pendientes, or prefilled from a
  // Mensajes row the classifier missed (design File Changes: MLQuestions.jsx).
  const openManualCreate = (prefill = {}) => {
    setManualCreateForm({
      pack_id: prefill.pack_id ?? '',
      buyer_id: prefill.buyer_id != null ? String(prefill.buyer_id) : '',
      request_type: 'invoice_cuit_change',
      raw_text: prefill.raw_text ?? '',
      extracted_cuit: '',
      extracted_name: '',
    });
    setManualCreateError(null);
    setManualCreateOpen(true);
  };

  const closeManualCreate = () => {
    setManualCreateOpen(false);
    setManualCreateError(null);
  };

  const handleManualCreateSave = async () => {
    setManualCreateSaving(true);
    setManualCreateError(null);
    try {
      await api.post('/ml-bot/admin-pending', {
        pack_id: manualCreateForm.pack_id || null,
        buyer_id: manualCreateForm.buyer_id ? Number(manualCreateForm.buyer_id) : null,
        request_type: manualCreateForm.request_type,
        raw_text: manualCreateForm.raw_text || null,
        extracted_cuit: manualCreateForm.extracted_cuit || null,
        extracted_name: manualCreateForm.extracted_name || null,
      });
      closeManualCreate();
      if (activeTab === 'pendientes') await cargarPendientes();
    } catch (err) {
      setManualCreateError(err?.response?.data?.detail || 'No se pudo crear el pendiente');
    } finally {
      setManualCreateSaving(false);
    }
  };

  // Ack hand-off (design: reuse the EXISTING Phase A take-over -> edit ->
  // send path; never a new send path). Jumps to Mensajes with the row's
  // `suggested_ack_template` prefilled as the draft — nothing sends until
  // the operator confirms, and `messagesSendEnabled` still gates the button.
  const handlePrepararAcuse = (row, template) => {
    setActiveTab('mensajes');
    setEditMessage({ id: row.message_id, text: row.raw_text || '' });
    setEditMessageText(template || '');
    setMsgActionError(null);
  };

  const runMessageAction = async (fn, messageId) => {
    setMsgActionLoadingId(messageId);
    setMsgActionError(null);
    try {
      await fn();
    } catch (err) {
      setMsgActionError(err?.response?.data?.detail || err?.message || 'No se pudo completar la acción');
    } finally {
      // Always resync — mirrors runAction: an action can 409 after partially
      // mutating server state (operator race), so re-fetch regardless.
      await cargarMensajes();
      setMsgActionLoadingId(null);
    }
  };

  const handleTakeOverMessage = (message) => runMessageAction(async () => {
    await api.post(`/ml-bot/messages/${message.id}/take-over`);
  }, message.id);

  const handleSendMessage = (message) => runMessageAction(async () => {
    // The backend returns HTTP 200 with `sent: false` on TWO different
    // outcomes (never a thrown error): a PERMANENT failure (bot_status ->
    // `failed`, dead end unless `failed` is a valid take-over source) and a
    // TRANSIENT failure (bot_status stays `taken_over`, retryable). Use
    // `data.message.bot_status` to tell them apart — collapsing both into
    // one message either lies to the operator (permanent framed as
    // "reintentá") or hides a `last_error` worth surfacing.
    const { data } = await api.post(`/ml-bot/messages/${message.id}/send`);
    if (data?.sent === false) {
      const sentStatus = data?.message?.bot_status;
      if (sentStatus === 'failed') {
        const lastError = data?.message?.last_error;
        throw new Error(
          `El envío fue rechazado en forma permanente${lastError ? `: ${lastError}.` : '.'} Podés retomar el mensaje para reintentar.`,
        );
      }
      throw new Error('El envío no se completó (falla transitoria). El mensaje sigue disponible para reintentar.');
    }
  }, message.id);

  const openMessageEdit = (message) => {
    setEditMessage(message);
    setEditMessageText(message.drafted_answer || '');
    setMsgActionError(null);
  };

  const closeMessageEdit = () => {
    setEditMessage(null);
    setEditMessageText('');
    setMsgActionError(null);
  };

  const handleSaveMessageAnswer = () => runMessageAction(async () => {
    await api.put(`/ml-bot/messages/${editMessage.id}/answer`, { drafted_answer: editMessageText });
    closeMessageEdit();
  }, editMessage.id);

  // SSE-driven reload: instant panel update on any bot state transition.
  const reloadFromSSE = useCallback(() => {
    if (puedeVer) {
      cargarPreguntas();
      cargarStatus();
      cargarFallbackReasonCounts();
    }
    if (activeTab === 'config') {
      cargarConfig();
      cargarExamples();
    }
  }, [puedeVer, cargarPreguntas, cargarStatus, cargarFallbackReasonCounts, activeTab, cargarConfig, cargarExamples]);

  useSSEChannel('ml_bot:questions', reloadFromSSE);

  // 60s polling fallback (panel-v2 requirement #4b) — the panel must never
  // depend solely on SSE reload; this refetches regardless of whether the
  // SSE event was actually delivered.
  useEffect(() => {
    if (!puedeVer) return;
    const id = setInterval(() => {
      // Silent refresh: must not toggle the table-wide loading state, which
      // would otherwise collapse the expanded detail panel (and whatever
      // tab/history the operator is reading) every 60s.
      cargarPreguntas({ silent: true });
      cargarStatus();
    }, POLL_INTERVAL_MS);
    return () => clearInterval(id);
  }, [puedeVer, cargarPreguntas, cargarStatus]);

  const cargarHistorial = useCallback(async (questionId) => {
    setHistoryItems([]);
    setHistoryError(null);
    setHistoryLoading(true);
    try {
      const { data } = await api.get(`/ml-bot/questions/${questionId}/buyer-history`);
      // Stale-response guard: if the operator collapsed this row or opened
      // a different one while the request was in flight, discard the
      // response instead of overwriting the history panel of a now-current
      // (different) row with the wrong buyer's data.
      if (expandedIdRef.current !== questionId) return;
      setHistoryItems(data.questions);
      setHistoryLoadedForId(questionId);
    } catch {
      if (expandedIdRef.current !== questionId) return;
      setHistoryError('Error al cargar el historial del comprador');
    } finally {
      if (expandedIdRef.current === questionId) setHistoryLoading(false);
    }
  }, []);

  const toggleExpand = (question) => {
    if (expandedId === question.id) {
      setExpandedId(null);
      expandedIdRef.current = null;
      return;
    }
    setExpandedId(question.id);
    expandedIdRef.current = question.id;
    setExpandedTab('detalle');
  };

  const openExpandTab = (question, tab) => {
    setExpandedId(question.id);
    expandedIdRef.current = question.id;
    setExpandedTab(tab);
    if (tab === 'historial' && historyLoadedForId !== question.id) {
      cargarHistorial(question.id);
    }
  };

  // Live countdown ticker (client-side only, server remains source of truth
  // via wait_until — a page refresh always re-syncs).
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);

  // Bot on/off + supervised-mode booleans come straight from GET /status
  // (visible to every ml_bot.ver holder) — no more string-parsing a config
  // item's raw `valor` (Judgment Day fix: the old `valor === 'true'` check
  // didn't match the backend's real truthy convention, `_cast_bool`).
  const botEnabled = status?.bot_enabled ?? false;
  const autoPublishEnabled = status?.auto_publish_enabled ?? false;
  // Gate for the Mensajes "Enviar" button — defaults to False on the
  // backend (fail-closed), so an absent/loading `status` must NOT be
  // treated as "enabled" (PR3 review finding: the gate was invisible to
  // the UI and every click 409'd in the production default state).
  const messagesSendEnabled = status?.messages_send_enabled ?? false;

  const handleToggle = async (enabled) => {
    setToggling(true);
    try {
      await api.post('/ml-bot/toggle', { enabled });
      cargarStatus();
      if (puedeConfigurar) cargarConfig();
    } catch {
      setError('Error al cambiar el estado del bot');
    } finally {
      setToggling(false);
    }
  };

  const openEdit = (question) => {
    setEditQuestion(question);
    setEditText(question.drafted_answer || '');
    setActionError(null);
  };

  const closeEdit = () => {
    setEditQuestion(null);
    setEditText('');
    setActionError(null);
  };

  const runAction = async (fn, questionId) => {
    setActionLoadingId(questionId);
    setActionError(null);
    try {
      await fn();
    } catch (err) {
      setActionError(err?.response?.data?.detail || err?.message || 'No se pudo completar la acción');
    } finally {
      // Always resync — an action can fail with a 409 (operator race) after
      // partially mutating server state, so we re-fetch regardless of outcome.
      await cargarPreguntas();
      setActionLoadingId(null);
    }
  };

  const handleTakeOver = (question) => runAction(async () => {
    await api.post(`/ml-bot/questions/${question.id}/take-over`);
  }, question.id);

  const handleHold = (question) => runAction(async () => {
    await api.post(`/ml-bot/questions/${question.id}/hold`);
  }, question.id);

  const handleSaveAnswer = () => runAction(async () => {
    await api.put(`/ml-bot/questions/${editQuestion.id}/answer`, { drafted_answer: editText });
  }, editQuestion.id);

  // Mirrors `handleSendMessage`'s outcome disambiguation (design #1806
  // ADR-2): the wrapped `PublishNowResponse` never throws on a
  // permanent/transient failure (HTTP stays 200 for all four `_publish_one`
  // outcomes), so the caller must inspect the body itself. `published:
  // false` splits into "retry" (transient, still retryable) and everything
  // else (permanent — surface `question.last_error` when present).
  const inspectPublishNowResponse = (data) => {
    if (data?.published) return;
    if (data?.outcome === 'retry') {
      throw new Error('La publicación no se completó (falla transitoria). Podés reintentar.');
    }
    const lastError = data?.question?.last_error;
    throw new Error(
      `La publicación fue rechazada en forma permanente${lastError ? `: ${lastError}.` : '.'}`,
    );
  };

  const handlePublishNow = (question) => runAction(async () => {
    const { data } = await api.post(`/ml-bot/questions/${question.id}/publish-now`);
    if (editQuestion?.id === question.id) closeEdit();
    inspectPublishNowResponse(data);
  }, question.id);

  const handleSaveAndPublish = () => runAction(async () => {
    await api.put(`/ml-bot/questions/${editQuestion.id}/answer`, { drafted_answer: editText });
    const { data } = await api.post(`/ml-bot/questions/${editQuestion.id}/publish-now`);
    closeEdit();
    inspectPublishNowResponse(data);
  }, editQuestion.id);

  const handleConfigSave = async (clave) => {
    setSavingClave(clave);
    try {
      const original = configItems.find((item) => item.clave === clave);
      await api.put(`/ml-bot/config/${clave}`, {
        valor: configDrafts[clave],
        descripcion: original?.descripcion || null,
        tipo: original?.tipo || 'string',
      });
      await cargarConfig();
    } catch {
      setConfigError(`Error al guardar "${clave}"`);
    } finally {
      setSavingClave(null);
    }
  };

  const handleCreateExample = async () => {
    if (!newExample.question_example.trim() || !newExample.answer_example.trim()) return;
    setSavingExample(true);
    try {
      await api.post('/ml-bot/examples', newExample);
      setNewExample({ question_example: '', answer_example: '', category: '' });
      cargarExamples();
    } catch {
      setConfigError('Error al crear ejemplo');
    } finally {
      setSavingExample(false);
    }
  };

  const handleDeleteExample = async (id) => {
    try {
      await api.delete(`/ml-bot/examples/${id}`);
      cargarExamples();
    } catch {
      setConfigError('Error al eliminar ejemplo');
    }
  };

  const softWarning = checkSoftDenylist(editText);
  const messageSoftWarning = checkSoftDenylist(editMessageText);

  // Right pane of the Mensajes master-detail layout: the selected
  // conversation. Shows ONLY what the panel already loads — the buyer's
  // messages, the bot's draft on the anchor message and its order context.
  // Seller/operator replies are not part of the payload, so none are drawn.
  const renderMessageThreadPane = (thread) => {
    const link = buildMlConversationLink(thread.pack_id);
    const anchor = thread.anchorMessage;
    const buyerLabel = thread.buyer_nickname || thread.buyer_id || 'comprador desconocido';
    const canTakeOver = anchor && MESSAGE_TAKE_OVER_STATES.includes(anchor.bot_status);
    const canRespond = anchor?.bot_status === 'taken_over';
    // Mirrors the Preguntas tab's publish-now: a draft the bot already
    // wrote goes out in one click. The backend stamps taken_over_by on
    // a direct send, so responsibility is recorded either way.
    const canSendDirect = anchor?.bot_status === 'awaiting_human' && !!anchor?.drafted_answer;
    const showsSendButton = puedeResponderMensajes && (canSendDirect || canRespond);
    const showActions = (puedeResponderMensajes && (canTakeOver || canRespond || canSendDirect)) || puedeGestionarPendientes;
    const orderCtx = thread.pack_id ? orderContexts[thread.pack_id] : null;
    const orderItemLabels = (orderCtx?.items || []).map(
      (it) => `${it.quantity ?? '?'}x ${it.title ?? 'sin título'}`
    );
    return (
      <>
        <header className={styles.threadPaneHeader}>
          <div className={styles.threadPaneTitleRow}>
            <div className={styles.threadPaneTitle}>
              <span className={styles.threadAvatar} aria-hidden="true">
                {String(buyerLabel).charAt(0).toUpperCase()}
              </span>
              <h2 className={styles.threadPaneBuyer}>{buyerLabel}</h2>
              <span className={styles.threadPanePack}>
                {thread.pack_id ? `Pack #${thread.pack_id}` : 'sin pack'}
              </span>
              {anchor?.bot_status && (
                <span className={`${styles.badge} ${styles[MESSAGE_BOT_STATUS_BADGE_CLASS[anchor.bot_status]] || ''}`}>
                  {MESSAGE_BOT_STATUS_LABELS[anchor.bot_status] || anchor.bot_status}
                </span>
              )}
            </div>
            {link && (
              <a
                href={link}
                target="_blank"
                rel="noopener noreferrer"
                className={`btn-tesla outline-subtle-primary sm ${styles.threadPaneLink}`}
              >
                Ver en MercadoLibre <ExternalLink size={12} />
              </a>
            )}
          </div>
          {orderCtx && (orderItemLabels.length > 0 || orderCtx.shipping?.status || orderCtx.order_status) && (
            /* Qué compró y dónde está el envío, para decidir sin salir del
               panel. */
            <div className={styles.threadOrderContext}>
              {orderItemLabels.map((label, i) => (
                <span key={`${label}-${i}`} className={styles.orderChip} title={label}>
                  <Package size={12} aria-hidden="true" />
                  <span className={styles.orderChipText}>{label}</span>
                </span>
              ))}
              {orderCtx.shipping?.status && (
                <span className={`${styles.orderChip} ${styles.orderChipInfo}`}>
                  envío: {orderCtx.shipping.status}
                  {orderCtx.shipping.substatus ? ` / ${orderCtx.shipping.substatus}` : ''}
                </span>
              )}
              {orderCtx.order_status && (
                <span className={`${styles.orderChip} ${styles.orderChipSuccess}`}>
                  orden: {orderCtx.order_status}
                </span>
              )}
            </div>
          )}
        </header>

        <div className={styles.threadMessages}>
          {thread.messages.map((m) => (
            <div key={m.id} className={styles.messageItem}>
              <div className={styles.messageMeta}>
                <span className={styles.messageAuthor}>{thread.buyer_nickname || 'Comprador'}</span>
                <span className={styles.messageTime}>
                  {m.received_at ? new Date(m.received_at).toLocaleString() : '—'}
                </span>
                {m.moderation_status && m.moderation_status !== 'clean' && (
                  <span className={`${styles.badge} ${styles.badgeWarning}`}>
                    {MESSAGE_STATUS_LABELS[m.moderation_status] || m.moderation_status}
                  </span>
                )}
              </div>
              <p className={styles.messageBubble}>{m.text}</p>
              {m.read_at && (
                <span className={styles.messageRead} title={new Date(m.read_at).toLocaleString()}>
                  <CheckCheck size={12} aria-hidden="true" />
                  Leído
                </span>
              )}
            </div>
          ))}
        </div>

        <div className={styles.threadPaneFooter}>
          {anchor?.bot_status === 'failed' && anchor?.last_error && (
            <div className={styles.threadAlert} role="alert">
              <AlertTriangle size={14} aria-hidden="true" />
              <span>{anchor.last_error}</span>
            </div>
          )}

          {anchor && (
            <section className={styles.draftCard} aria-label="Respuesta (borrador)">
              <div className={styles.draftCardHeader}>
                <span className={styles.draftCardTitle}>
                  <Sparkles size={14} aria-hidden="true" />
                  Respuesta (borrador)
                </span>
                <div className={styles.draftCardChips}>
                  {anchor.intent_category && (
                    <span className={styles.reasonChip}>categoría: {anchor.intent_category}</span>
                  )}
                  {anchor.confidence != null && (
                    <span className={styles.confidenceChip}>
                      confianza: {Math.round(anchor.confidence * 100)}%
                    </span>
                  )}
                </div>
              </div>
              <p className={styles.draftCardText}>{anchor.drafted_answer || '—'}</p>
              {anchor.bot_status === 'sent' && (
                /* `sent_at` es NULL en filas históricas (nunca se
                   backfillea desde `bot_updated_at`, que es una señal
                   distinta — PR6). Un mensaje `sent` siempre se muestra
                   como enviado, con fecha desconocida si hace falta —
                   nunca en blanco, que se leería como "no enviado". */
                <p className={styles.draftCardSent}>
                  <strong>Enviado</strong>
                  <span>
                    {anchor.sent_at ? new Date(anchor.sent_at).toLocaleString() : 'Enviada (fecha desconocida)'}
                  </span>
                </p>
              )}
            </section>
          )}

          {showActions && (
            <div className={styles.threadActions}>
              <div className={styles.threadActionsGroup}>
                {puedeResponderMensajes && canTakeOver && (
                  <button
                    type="button"
                    className="btn-tesla outline-subtle-primary sm"
                    onClick={() => handleTakeOverMessage(anchor)}
                    disabled={msgActionLoadingId === anchor.id}
                    title="Tomar el mensaje"
                    aria-label="Tomar el mensaje"
                  >
                    <UserCheck size={14} />
                    Tomar
                  </button>
                )}
                {puedeResponderMensajes && canRespond && (
                  <button
                    type="button"
                    className="btn-tesla outline-subtle-primary sm"
                    onClick={() => openMessageEdit(anchor)}
                    disabled={msgActionLoadingId === anchor.id}
                  >
                    <Pencil size={14} />
                    Editar
                  </button>
                )}
                {puedeGestionarPendientes && (
                  <button
                    type="button"
                    className="btn-tesla ghost sm"
                    onClick={() => openManualCreate({
                      pack_id: thread.pack_id,
                      buyer_id: thread.buyer_id,
                      raw_text: anchor?.text,
                    })}
                    title="Crear pendiente (el clasificador no lo detectó)"
                  >
                    <Plus size={14} />
                    Crear pendiente
                  </button>
                )}
              </div>
              {showsSendButton && (
                <div className={styles.threadSendGroup}>
                  {canSendDirect && (
                    <button
                      type="button"
                      className="btn-tesla primary sm"
                      onClick={() => handleSendMessage(anchor)}
                      disabled={msgActionLoadingId === anchor.id || !messagesSendEnabled}
                      title={
                        messagesSendEnabled
                          ? 'Enviar la respuesta del bot'
                          : 'Envío deshabilitado — habilitá messages_send_enabled'
                      }
                      aria-label="Enviar la respuesta del bot"
                    >
                      <Send size={14} />
                      Enviar respuesta del bot
                    </button>
                  )}
                  {canRespond && (
                    <button
                      type="button"
                      className="btn-tesla primary sm"
                      onClick={() => handleSendMessage(anchor)}
                      disabled={msgActionLoadingId === anchor.id || !anchor.drafted_answer || !messagesSendEnabled}
                      title={messagesSendEnabled ? 'Enviar respuesta' : 'Envío deshabilitado — habilitá messages_send_enabled'}
                      aria-label="Enviar respuesta"
                    >
                      <Send size={14} />
                      Enviar respuesta
                    </button>
                  )}
                  {!messagesSendEnabled && (
                    <span className={styles.sendHint}>Envío deshabilitado — habilitá messages_send_enabled</span>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      </>
    );
  };

  // The ML item link for a question: its stored permalink when it is a real
  // https URL, else the link built from the item id, else the bare item id.
  const renderItemLink = (q) => {
    if (q.item_permalink && q.item_permalink.startsWith('https://')) {
      return (
        <a
          href={q.item_permalink}
          target="_blank"
          rel="noopener noreferrer"
          title={q.item_title || q.item_id}
          className={styles.detailLink}
        >
          {q.item_title || q.item_id}
        </a>
      );
    }
    const fallbackLink = buildFallbackItemLink(q.item_id);
    return fallbackLink ? (
      <a
        href={fallbackLink}
        target="_blank"
        rel="noopener noreferrer"
        title={q.item_id}
        className={styles.detailLink}
      >
        {q.item_id}
      </a>
    ) : (
      q.item_id
    );
  };

  // Expanded drawer of a question card — rendered inside the card itself,
  // under its main grid, so it stays attached to the card the operator
  // expanded regardless of how many other cards are in the list.
  const renderQuestionDetail = (q) => {
    const fallbackLink = buildFallbackItemLink(q.item_id);
    const itemLink = (q.item_permalink && q.item_permalink.startsWith('https://'))
      ? q.item_permalink
      : fallbackLink;
    return (
      <div className={styles.questionDrawer}>
        <div className={`${styles.detailTabBar} ${phone.slide}`}>
          <button
            type="button"
            className={`${styles.detailTab} ${expandedTab === 'detalle' ? styles.detailTabActive : ''}`}
            onClick={() => setExpandedTab('detalle')}
          >
            <Info size={14} />
            Detalle
          </button>
          <button
            type="button"
            className={`${styles.detailTab} ${expandedTab === 'historial' ? styles.detailTabActive : ''}`}
            onClick={() => openExpandTab(q, 'historial')}
          >
            <History size={14} />
            Historial del comprador
          </button>
        </div>

        {expandedTab === 'detalle' && (
          <div className={styles.inspectorGrid}>
            <div className={styles.inspectorColumn}>
              <section className={styles.inspectorPanel}>
                <h3 className={styles.inspectorLabel}>Pregunta completa</h3>
                <p className={styles.detailText}>{q.question_text}</p>
              </section>
              <section className={styles.inspectorPanel}>
                <h3 className={styles.inspectorLabel}>Publicación</h3>
                <p className={styles.detailText}>
                  {itemLink ? (
                    <a
                      href={itemLink}
                      target="_blank"
                      rel="noopener noreferrer"
                      className={styles.detailLink}
                    >
                      {q.item_title || q.item_id} <ExternalLink size={12} />
                    </a>
                  ) : (
                    q.item_id
                  )}
                </p>
              </section>
            </div>
            <div className={styles.inspectorColumn}>
              <section className={styles.inspectorPanel}>
                <h3 className={styles.inspectorLabel}>Respuesta (borrador)</h3>
                <p className={styles.detailText}>{q.drafted_answer || '—'}</p>
                {q.llm_provider && (
                  <div className={styles.inspectorFooter}>
                    <span className={styles.inspectorLabel}>Proveedor LLM</span>
                    <span className={styles.providerText}>{q.llm_provider}</span>
                  </div>
                )}
              </section>
            </div>
          </div>
        )}

        {expandedTab === 'historial' && (
          <div className={styles.detailContent}>
            {historyLoading ? (
              <div className={styles.loadingCell}>Cargando...</div>
            ) : historyError ? (
              <div className={styles.errorBar}>
                <AlertTriangle size={14} />
                {historyError}
              </div>
            ) : q.buyer_id == null ? (
              <div className={styles.emptyCell}>Esta pregunta no tiene comprador identificado</div>
            ) : historyItems.length === 0 ? (
              <div className={styles.emptyCell}>No hay preguntas anteriores de este comprador</div>
            ) : (
              <ResizableTableShell
                table={historialTable}
                fixed={2}
                hasCustomSizing={hasCustomHistorialColumnSizing}
                onResetSizing={handleResetHistorialColumnSizing}
              >
                <tbody className="table-tesla-body">
                  {historyItems.map((h) => (
                    <tr key={h.id}>
                      <td>{new Date(h.question_date).toLocaleString()}</td>
                      <td className={styles.cellQuestion} title={h.question_text}>{h.question_text}</td>
                      <td className={styles.cellItem}>{h.item_title || '—'}</td>
                      <td>
                        <span className={`${styles.badge} ${styles[STATUS_BADGE_CLASS[h.status]] || ''}`}>
                          {STATUS_LABELS[h.status] || h.status}
                        </span>
                      </td>
                      <td className={styles.cellAnswer} title={h.drafted_answer || ''}>
                        {h.drafted_answer || '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </ResizableTableShell>
            )}
          </div>
        )}
      </div>
    );
  };

  if (!puedeVer) {
    return (
      <div className={`${styles.container} ${phone.screen}`}>
        <div className={styles.errorBar}>
          <ShieldAlert size={14} />
          No tenés permiso para ver el panel del bot de preguntas.
        </div>
      </div>
    );
  }

  return (
    <div className={`${styles.container} ${phone.screen}`}>
      {/* Header */}
      <div className={styles.header}>
        <div className={styles.headerLeft}>
          <Bot size={24} />
          <h1>Bot de Preguntas ML</h1>
        </div>
        <div className={styles.headerActions}>
          {status && (
            <>
              <span className={botEnabled ? styles.botOn : styles.botOff}>
                <Power size={14} />
                {botEnabled ? 'Bot activo' : 'Bot apagado'}
              </span>
              <span className={autoPublishEnabled ? styles.botOn : styles.botOff}>
                <ShieldAlert size={14} />
                {autoPublishEnabled
                  ? 'Publicación automática: ON'
                  : 'Publicación automática: OFF — modo supervisado'}
              </span>
            </>
          )}
          {puedeEncenderApagar && (
            <>
              <button
                className="btn-tesla outline-subtle-primary sm"
                onClick={() => handleToggle(true)}
                disabled={toggling}
              >
                {toggling ? <Loader size={14} className={styles.spinning} /> : <Power size={14} />}
                Activar
              </button>
              <button
                className="btn-tesla ghost sm"
                onClick={() => handleToggle(false)}
                disabled={toggling}
              >
                <Power size={14} />
                Apagar
              </button>
            </>
          )}
          <button className="btn-tesla outline-subtle-primary sm" onClick={cargarPreguntas} disabled={loading}>
            <RefreshCcw size={14} className={loading ? styles.spinning : ''} />
            Actualizar
          </button>
        </div>
      </div>

      {/* Tabs */}
      <div className={`${styles.tabBar} ${phone.slide}`}>
        <button
          type="button"
          className={`${styles.tab} ${activeTab === 'preguntas' ? styles.tabActive : ''}`}
          onClick={() => setActiveTab('preguntas')}
        >
          <Bot size={14} />
          Preguntas
        </button>
        {puedeVerMensajes && (
          <button
            type="button"
            className={`${styles.tab} ${activeTab === 'mensajes' ? styles.tabActive : ''}`}
            onClick={() => setActiveTab('mensajes')}
          >
            <Bot size={14} />
            Mensajes
          </button>
        )}
        {puedeVerPendientes && (
          <button
            type="button"
            className={`${styles.tab} ${activeTab === 'pendientes' ? styles.tabActive : ''}`}
            onClick={() => setActiveTab('pendientes')}
          >
            <ShieldAlert size={14} />
            Pendientes
          </button>
        )}
        {puedeConfigurar && (
          <button
            type="button"
            className={`${styles.tab} ${activeTab === 'config' ? styles.tabActive : ''}`}
            onClick={() => setActiveTab('config')}
          >
            <Settings size={14} />
            Configuración
          </button>
        )}
      </div>

      {/* ====== TAB: Preguntas ====== */}
      {activeTab === 'preguntas' && (
        <>
          <div className={styles.toolbarCard}>
            <div className={styles.toolbarRow}>
              <label className={styles.toolbarField}>
                <span className={styles.toolbarLabel}>Estado</span>
                <select value={statusFilter} onChange={(e) => handleStatusFilterChange(e.target.value)} className={styles.select}>
                  <option value="">Todos los estados</option>
                  {Object.entries(STATUS_LABELS).map(([value, label]) => (
                    <option key={value} value={value}>{label}</option>
                  ))}
                </select>
              </label>
              <label className={styles.toolbarField}>
                <span className={styles.toolbarLabel}>Razón de fallback</span>
                <select
                  value={fallbackReasonFilter}
                  onChange={(e) => handleFallbackReasonFilterChange(e.target.value)}
                  className={styles.select}
                >
                  <option value="">Todas las razones de fallback</option>
                  {Object.entries(FALLBACK_REASON_LABELS).map(([value, label]) => (
                    <option key={value} value={value}>{label}</option>
                  ))}
                </select>
              </label>
            </div>

            {Object.keys(fallbackReasonCounts).length > 0 && (
              <div className={styles.toolbarRow}>
                <span className={styles.toolbarHint}>Por razón de fallback:</span>
                {Object.entries(fallbackReasonCounts).map(([reason, count]) => (
                  <span key={reason} className={styles.reasonChip}>
                    {FALLBACK_REASON_LABELS[reason] || reason}: {count}
                  </span>
                ))}
              </div>
            )}
          </div>

          {error && (
            <div className={styles.errorBar}>
              <AlertTriangle size={14} />
              {error}
            </div>
          )}

          {actionError && (
            <div className={styles.errorBar}>
              <AlertTriangle size={14} />
              {actionError}
              <button
                type="button"
                className="btn-tesla ghost sm"
                onClick={() => setActionError(null)}
                aria-label="Descartar error"
              >
                ×
              </button>
            </div>
          )}

          <div className={styles.questionList}>
            {loading ? (
              <div className={styles.loadingCell}>Cargando...</div>
            ) : questions.length === 0 ? (
              <div className={styles.emptyCell}>No hay preguntas para mostrar</div>
            ) : (
              questions.map((q) => {
                const remaining = q.status === 'waiting' ? secondsRemaining(q.wait_until, now) : null;
                const isExpanded = expandedId === q.id;
                return (
                  <article
                    key={q.id}
                    className={`${styles.questionCard} ${isExpanded ? styles.questionCardExpanded : ''}`}
                  >
                    <div className={styles.questionCardMain}>
                      {/* Left zone: the question and who asked it, about what, when. */}
                      <div className={styles.questionZone}>
                        <p className={styles.questionText} title={q.question_text}>{q.question_text}</p>
                        <div className={styles.questionMeta}>
                          {q.buyer_nickname && (
                            <span className={styles.questionBuyer}>{q.buyer_nickname}</span>
                          )}
                          <span className={styles.questionItem}>{renderItemLink(q)}</span>
                          <span className={styles.questionDate}>
                            {q.question_date ? new Date(q.question_date).toLocaleString() : '—'}
                          </span>
                        </div>
                      </div>

                      {/* Middle zone: the bot's draft and how it was produced. */}
                      <div className={styles.draftZone}>
                        <p className={styles.draftPreview} title={q.drafted_answer || ''}>
                          <span className={styles.draftLabel}>Borrador:</span> {q.drafted_answer || '—'}
                        </p>
                        {q.status === 'failed' && (
                          <span className={styles.failureNote} title={q.last_error || ''}>
                            Intentos: {q.attempts ?? 0}
                            {q.last_error ? ` — ${q.last_error}` : ''}
                          </span>
                        )}
                        {q.status === 'published' && (
                          <span className={styles.publishedNote}>
                            {q.published_at
                              ? `Publicada: ${new Date(q.published_at).toLocaleString()}`
                              : 'Publicada (fecha desconocida)'}
                          </span>
                        )}
                        {(q.confidence != null || q.llm_provider) && (
                          <div className={styles.draftMeta}>
                            {q.confidence != null && (
                              <span className={styles.confidenceChip}>{Math.round(q.confidence * 100)}%</span>
                            )}
                            {q.llm_provider && <span className={styles.providerText}>{q.llm_provider}</span>}
                          </div>
                        )}
                      </div>

                      {/* Right zone: status, what it is waiting on, and the actions. */}
                      <div className={styles.statusZone}>
                        <div className={styles.statusStack}>
                          <span className={`${styles.badge} ${styles[STATUS_BADGE_CLASS[q.status]] || ''}`}>
                            {STATUS_LABELS[q.status] || q.status}
                          </span>
                          {q.fallback_reason && (
                            <span className={styles.statusHint}>
                              {FALLBACK_REASON_LABELS[q.fallback_reason] || q.fallback_reason}
                            </span>
                          )}
                          {q.injection_flag && (
                            <span className={styles.injectionFlag} title="Se detectó un posible intento de manipulación en esta pregunta">
                              <ShieldAlert size={12} />
                            </span>
                          )}
                          {q.status === 'waiting' && (
                            !autoPublishEnabled ? (
                              <span className={styles.countdown}>
                                <ShieldAlert size={12} />
                                esperando aprobación
                              </span>
                            ) : (
                              <span className={styles.countdown}>
                                <Clock size={12} />
                                {formatCountdown(remaining)}
                              </span>
                            )
                          )}
                        </div>

                        <div className={styles.cardActions}>
                          {puedeResponder && (
                            <>
                              {['received', 'waiting', 'pending_morning', 'failed'].includes(q.status) && (
                                <button
                                  type="button"
                                  className="btn-tesla ghost sm"
                                  onClick={() => handleTakeOver(q)}
                                  disabled={actionLoadingId === q.id}
                                  title="Tomar la pregunta"
                                  aria-label="Tomar la pregunta"
                                >
                                  <UserCheck size={14} />
                                  Tomar
                                </button>
                              )}
                              {q.status === 'taken_over' && (
                                <button
                                  type="button"
                                  className="btn-tesla outline-subtle-primary sm"
                                  onClick={() => openEdit(q)}
                                  disabled={actionLoadingId === q.id}
                                >
                                  <Pencil size={14} />
                                  Editar
                                </button>
                              )}
                              {['waiting', 'taken_over', 'pending_morning', 'failed'].includes(q.status) && (
                                <button
                                  type="button"
                                  className="btn-tesla outline-subtle-primary sm"
                                  onClick={() => handlePublishNow(q)}
                                  disabled={actionLoadingId === q.id || !q.drafted_answer}
                                  title={q.status === 'failed' ? 'Reintentar publicación' : 'Publicar ahora'}
                                  aria-label={q.status === 'failed' ? 'Reintentar publicación' : 'Publicar ahora'}
                                >
                                  {q.status === 'failed' ? <RotateCcw size={14} /> : <Send size={14} />}
                                  {q.status === 'failed' ? 'Reintentar' : 'Publicar ahora'}
                                </button>
                              )}
                              {['waiting', 'taken_over'].includes(q.status) && (
                                <button
                                  type="button"
                                  className="btn-tesla ghost sm"
                                  onClick={() => handleHold(q)}
                                  disabled={actionLoadingId === q.id}
                                  title="Retener para la mañana"
                                  aria-label="Retener para la mañana"
                                >
                                  <PauseCircle size={14} />
                                  Retener para la mañana
                                </button>
                              )}
                            </>
                          )}
                          <button
                            type="button"
                            className="btn-tesla ghost sm"
                            onClick={() => toggleExpand(q)}
                            title={isExpanded ? 'Ocultar detalle' : 'Ver detalle completo'}
                            aria-label={isExpanded ? 'Ocultar detalle' : 'Ver detalle completo'}
                            aria-expanded={isExpanded}
                          >
                            {isExpanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                          </button>
                        </div>
                      </div>
                    </div>

                    {isExpanded && renderQuestionDetail(q)}
                  </article>
                );
              })
            )}
          </div>

          <PaginationBar
            offset={preguntasOffset}
            pageSize={PAGINATION_PAGE_SIZE}
            total={preguntasTotal}
            unitLabel="preguntas"
            onOffsetChange={setPreguntasOffset}
          />
        </>
      )}

      {/* ====== TAB: Mensajes — master-detail (conversation list + thread) ====== */}
      {activeTab === 'mensajes' && puedeVerMensajes && (
        <>
          {messagesError && (
            <div className={styles.errorBar}>
              <AlertTriangle size={14} />
              {messagesError}
            </div>
          )}

          {msgActionError && !editMessage && (
            <div className={styles.errorBar}>
              <AlertTriangle size={14} />
              {msgActionError}
              <button
                type="button"
                className="btn-tesla ghost sm"
                onClick={() => setMsgActionError(null)}
                aria-label="Descartar error"
              >
                ×
              </button>
            </div>
          )}

          <div className={styles.mensajesLayout}>
            <section className={styles.mensajesListPane} aria-label="Conversaciones">
              <div className={styles.mensajesFilters}>
                <div className={styles.mensajesFilterGrid}>
                  <label className={styles.stackField}>
                    <span className={styles.toolbarLabel}>Comprador (ID)</span>
                    <input
                      type="text"
                      placeholder="Buscar por comprador (ID)"
                      className={`${styles.configInput} ${styles.filterInput}`}
                      value={buyerFilter}
                      onChange={handleBuyerFilterChange}
                    />
                  </label>
                  <div className={styles.stackField}>
                    <div className={styles.stackFieldHead}>
                      <label htmlFor="mlq-mensajes-pack" className={styles.toolbarLabel}>Pack ID</label>
                      <button
                        type="button"
                        className={`btn-tesla sm ${sinPack ? '' : 'ghost'} ${styles.sinPackToggle}`}
                        onClick={handleSinPackToggle}
                        aria-pressed={sinPack}
                      >
                        Sin pack
                      </button>
                    </div>
                    <input
                      id="mlq-mensajes-pack"
                      type="text"
                      placeholder="Pack ID"
                      className={`${styles.configInput} ${styles.filterInput}`}
                      value={packFilter}
                      disabled={sinPack}
                      onChange={handlePackFilterChange}
                    />
                  </div>
                </div>
                <div className={styles.mensajesFilterRow}>
                  <label className={styles.checkField}>
                    <input
                      type="checkbox"
                      checked={includeModerated}
                      onChange={handleIncludeModeratedChange}
                    />
                    Incluir moderados
                  </label>
                  <label className={styles.checkField}>
                    <input
                      type="checkbox"
                      checked={hasReadFilter === 'true'}
                      onChange={handleHasReadFilterChange}
                    />
                    Leídos
                  </label>
                  <label className={`${styles.toolbarField} ${styles.statusFilterField}`}>
                    <span className={styles.toolbarLabel}>Estado del bot</span>
                    <select
                      value={messageBotStatusFilter}
                      onChange={handleMessageBotStatusFilterChange}
                      className={styles.select}
                    >
                      <option value="">Todos los estados del bot</option>
                      {MESSAGE_BOT_STATUS_FILTER_OPTIONS.map(({ value, label }) => (
                        <option key={value} value={value}>{label}</option>
                      ))}
                    </select>
                  </label>
                </div>
              </div>

              <div className={styles.conversationList}>
                {messagesLoading ? (
                  <div className={styles.loadingCell}>Cargando...</div>
                ) : messageThreads.length === 0 ? (
                  <div className={styles.emptyCell}>No hay mensajes para mostrar</div>
                ) : (
                  messageThreads.map((thread) => {
                    const anchor = thread.anchorMessage;
                    const lastMessage = thread.messages[thread.messages.length - 1];
                    const isSelected = selectedThread?.key === thread.key;
                    const domId = `mlq-thread-${thread.key.replace(/[^a-zA-Z0-9_-]/g, '-')}`;
                    return (
                      <button
                        key={thread.key}
                        type="button"
                        className={`${styles.conversationCard} ${isSelected ? styles.conversationCardSelected : ''}`}
                        onClick={() => setSelectedThreadKey(thread.key)}
                        aria-pressed={isSelected}
                        aria-labelledby={`${domId}-buyer ${domId}-pack`}
                      >
                        <span className={styles.conversationTop}>
                          <span id={`${domId}-buyer`} className={styles.conversationBuyer}>
                            {thread.buyer_nickname || thread.buyer_id || 'comprador desconocido'}
                          </span>
                          <span id={`${domId}-pack`} className={styles.conversationPack}>
                            {thread.pack_id ? `pack ${thread.pack_id}` : 'sin pack'}
                          </span>
                          <span className={styles.conversationTime}>
                            {thread.latest_received_at ? new Date(thread.latest_received_at).toLocaleString() : '—'}
                          </span>
                        </span>
                        <span className={styles.conversationPreview} title={lastMessage?.text || ''}>
                          {lastMessage?.text || '—'}
                        </span>
                        <span className={styles.conversationBottom}>
                          <span className={styles.conversationChips}>
                            {anchor?.bot_status && (
                              <span className={`${styles.badge} ${styles[MESSAGE_BOT_STATUS_BADGE_CLASS[anchor.bot_status]] || ''}`}>
                                {MESSAGE_BOT_STATUS_LABELS[anchor.bot_status] || anchor.bot_status}
                              </span>
                            )}
                            {anchor?.answer_source && (
                              <span
                                className={`${styles.badge} ${styles.badgeNeutral}`}
                                title={
                                  anchor.answer_source === 'fallback'
                                    ? 'El LLM no pudo responder — es el texto de fallback'
                                    : `Redactado por el bot${anchor.llm_provider ? ` (${anchor.llm_provider})` : ''}`
                                }
                              >
                                {anchor.answer_source === 'fallback' ? 'fallback' : 'bot'}
                              </span>
                            )}
                          </span>
                          <span className={styles.conversationCount}>
                            {thread.messages.length} mensaje{thread.messages.length === 1 ? '' : 's'}
                          </span>
                        </span>
                      </button>
                    );
                  })
                )}
              </div>

              {/* ponytail: pagination here is by raw message row (matches the
                  honest `total` the backend returns), but the UI groups rows
                  into threads by pack_id. A thread that straddles the page
                  boundary renders split — worst case its anchor message (the
                  only one carrying bot_status) lands on the other page, so the
                  visible half shows no status badge and no Tomar/Enviar
                  actions. Fixing it needs thread-aware pagination on the
                  backend. The label below says "mensajes", not
                  "conversaciones", so the count is never misread as a thread
                  count. */}
              <div className={styles.mensajesPagination}>
                <PaginationBar
                  offset={mensajesOffset}
                  pageSize={PAGINATION_PAGE_SIZE}
                  total={mensajesTotal}
                  unitLabel="mensajes"
                  onOffsetChange={setMensajesOffset}
                />
              </div>
            </section>

            <section className={styles.threadPane} aria-label="Conversación seleccionada">
              {!messagesLoading && selectedThread ? (
                renderMessageThreadPane(selectedThread)
              ) : (
                <div className={styles.threadPanePlaceholder}>
                  <MessagesSquare size={28} aria-hidden="true" />
                  <span>
                    {messagesLoading
                      ? 'Cargando conversación...'
                      : selectedThreadGone
                        ? 'La conversación seleccionada ya no está en la lista. Elegí otra.'
                        : 'Seleccioná una conversación para ver sus mensajes'}
                  </span>
                </div>
              )}
            </section>
          </div>
        </>
      )}

      {/* ====== TAB: Pendientes (Phase 6, PR3 — derive-to-admin lane) ====== */}
      {activeTab === 'pendientes' && puedeVerPendientes && (
        <>
          <div className={styles.toolbarCard}>
            <div className={styles.toolbarRow}>
              <label className={styles.toolbarField}>
                <span className={styles.toolbarLabel}>Estado</span>
                <select
                  value={pendingStatusFilter}
                  onChange={(e) => cambiarFiltroPendientes(setPendingStatusFilter, e.target.value)}
                  className={styles.select}
                >
                  <option value="">Todos los estados</option>
                  {Object.entries(PENDING_STATUS_LABELS).map(([value, label]) => (
                    <option key={value} value={value}>{label}</option>
                  ))}
                </select>
              </label>
              <label className={styles.toolbarField}>
                <span className={styles.toolbarLabel}>Origen</span>
                <select
                  value={pendingSourceFilter}
                  onChange={(e) => cambiarFiltroPendientes(setPendingSourceFilter, e.target.value)}
                  className={styles.select}
                >
                  <option value="">Todos los orígenes</option>
                  {Object.entries(PENDING_SOURCE_LABELS).map(([value, label]) => (
                    <option key={value} value={value}>{label}</option>
                  ))}
                </select>
              </label>
              <label className={styles.toolbarField}>
                <span className={styles.toolbarLabel}>CUIT</span>
                <select
                  value={pendingCuitValidFilter}
                  onChange={(e) => cambiarFiltroPendientes(setPendingCuitValidFilter, e.target.value)}
                  className={styles.select}
                >
                  <option value="">CUIT: cualquiera</option>
                  <option value="true">CUIT válido</option>
                  <option value="false">CUIT inválido</option>
                </select>
              </label>
              {puedeGestionarPendientes && (
                <button
                  type="button"
                  className={`btn-tesla primary sm ${styles.toolbarEnd}`}
                  onClick={() => openManualCreate()}
                >
                  <Plus size={14} />
                  Crear pendiente
                </button>
              )}
            </div>
          </div>

          {pendingError && (
            <div className={styles.errorBar}>
              <AlertTriangle size={14} />
              {pendingError}
            </div>
          )}

          {pendingActionError && (
            <div className={styles.errorBar}>
              <AlertTriangle size={14} />
              {pendingActionError}
              <button
                type="button"
                className="btn-tesla ghost sm"
                onClick={() => setPendingActionError(null)}
                aria-label="Descartar error"
              >
                ×
              </button>
            </div>
          )}

          <ResizableTableShell
            table={pendientesTable}
            hasCustomSizing={hasCustomPendientesColumnSizing}
            onResetSizing={handleResetPendientesColumnSizing}
          >
              <tbody className="table-tesla-body">
                {pendingLoading ? (
                  <tr><td colSpan={pendientesTable.getVisibleLeafColumns().length} className={styles.loadingCell}>Cargando...</td></tr>
                ) : pendingRequests.length === 0 ? (
                  <tr><td colSpan={pendientesTable.getVisibleLeafColumns().length} className={styles.emptyCell}>No hay solicitudes pendientes</td></tr>
                ) : (
                  pendingRequests.map((row) => (
                    <Fragment key={row.id}>
                      <tr>
                        <td>
                          <div className={styles.pendingIdentity}>
                            <span
                              className={styles.pendingPack}
                              title={row.pack_id ? `pack ${row.pack_id}` : String(row.buyer_id ?? '')}
                            >
                              {row.pack_id ? `pack ${row.pack_id}` : (row.buyer_id ?? '—')}
                            </span>
                            {row.prefill_nickname && (
                              <span className={styles.pendingNickname} title={row.prefill_nickname}>
                                {row.prefill_nickname}
                              </span>
                            )}
                          </div>
                        </td>
                        <td>
                          <span className={styles.reasonChip}>
                            {PENDING_SOURCE_LABELS[row.source] || row.source}
                          </span>
                        </td>
                        <td>
                          <span className={`${styles.badge} ${styles[PENDING_STATUS_BADGE_CLASS[row.status]] || ''}`}>
                            {PENDING_STATUS_LABELS[row.status] || row.status}
                          </span>
                        </td>
                        <td>
                          <span className={styles.pendingMono}>{row.extracted_cuit || '—'}</span>
                        </td>
                        <td className={styles.pendingText} title={row.extracted_name || undefined}>
                          {row.extracted_name || '—'}
                        </td>
                        <td>
                          {row.cuit_valid === false ? (
                            <span className={`${styles.badge} ${styles.badgeDanger}`}>CUIT inválido</span>
                          ) : '—'}
                        </td>
                        <td>
                          {row.afip_status ? (
                            <span className={styles.reasonChip}>{row.afip_status}</span>
                          ) : '—'}
                        </td>
                        <td className={styles.pendingDate}>
                          {row.created_at ? new Date(row.created_at).toLocaleString() : '—'}
                        </td>
                        <td>
                          <div className={styles.pendingActions}>
                            {puedeGestionarPendientes && (
                              <>
                                {row.status === 'new' && (
                                  <button
                                    type="button"
                                    className="btn-tesla ghost sm"
                                    onClick={() => handleClaimPending(row)}
                                    disabled={pendingActionLoadingId === row.id}
                                    title="Tomar"
                                    aria-label="Tomar pendiente"
                                  >
                                    <UserCheck size={14} />
                                    Tomar
                                  </button>
                                )}
                                {row.status === 'in_progress' && (
                                  <button
                                    type="button"
                                    className="btn-tesla ghost sm"
                                    onClick={() => handleReleasePending(row)}
                                    disabled={pendingActionLoadingId === row.id}
                                    title="Liberar"
                                    aria-label="Liberar pendiente"
                                  >
                                    <Undo2 size={14} />
                                    Liberar
                                  </button>
                                )}
                                {['new', 'in_progress'].includes(row.status) && (
                                  <button
                                    type="button"
                                    className="btn-tesla primary sm"
                                    onClick={() => openDoneModal(row)}
                                    disabled={pendingActionLoadingId === row.id}
                                  >
                                    <CheckCheck size={14} />
                                    Resolver
                                  </button>
                                )}
                                {['new', 'in_progress'].includes(row.status) && (
                                  <button
                                    type="button"
                                    className={`btn-tesla ghost sm ${styles.ghostDanger}`}
                                    onClick={() => openCancelModal(row)}
                                    disabled={pendingActionLoadingId === row.id}
                                    title="Cancelar"
                                    aria-label="Cancelar pendiente"
                                  >
                                    <Trash2 size={14} />
                                    Cancelar
                                  </button>
                                )}
                              </>
                            )}
                            <button
                              type="button"
                              className="btn-tesla ghost sm"
                              onClick={() => abrirDetallePendiente(row)}
                              title={expandedPendingId === row.id ? 'Ocultar detalle' : 'Ver detalle'}
                              aria-label={expandedPendingId === row.id ? 'Ocultar detalle' : 'Ver detalle'}
                              aria-expanded={expandedPendingId === row.id}
                            >
                              {expandedPendingId === row.id ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                            </button>
                          </div>
                        </td>
                      </tr>
                      {expandedPendingId === row.id && (
                        <tr className={styles.detailRow}>
                          <td colSpan={pendientesTable.getVisibleLeafColumns().length}>
                            <div className={styles.questionDrawer}>
                              {pendingDetailLoading ? (
                                <div className={styles.loadingCell}>Cargando...</div>
                              ) : pendingDetailError ? (
                                <div className={styles.errorBar}>
                                  <AlertTriangle size={14} />
                                  {pendingDetailError}
                                </div>
                              ) : pendingDetail ? (
                                <div className={styles.inspectorColumn}>
                                  <div className={styles.inspectorGrid}>
                                    <section className={styles.inspectorPanel}>
                                      <h3 className={styles.inspectorLabel}>Extraído (mensaje del comprador)</h3>
                                      <dl className={styles.fieldList}>
                                        <dt className={styles.fieldLabel}>CUIT</dt>
                                        <dd className={styles.fieldValueMono}>{pendingDetail.extracted_cuit || '—'}</dd>
                                        <dt className={styles.fieldLabel}>Nombre</dt>
                                        <dd className={styles.fieldValue}>{pendingDetail.extracted_name || '—'}</dd>
                                        <dt className={styles.fieldLabel}>Texto</dt>
                                        <dd className={styles.fieldValue}>
                                          {pendingDetail.raw_text ? (
                                            <blockquote className={styles.quoteBlock}>{pendingDetail.raw_text}</blockquote>
                                          ) : '—'}
                                        </dd>
                                      </dl>
                                    </section>
                                    <section className={styles.inspectorPanel}>
                                      <h3 className={styles.inspectorLabel}>AFIP / almacenado</h3>
                                      <dl className={styles.fieldList}>
                                        <dt className={styles.fieldLabel}>Razón social</dt>
                                        <dd className={styles.fieldValue}>{pendingDetail.afip_razon_social || '—'}</dd>
                                        <dt className={styles.fieldLabel}>Condición IVA</dt>
                                        <dd className={styles.fieldValue}>{pendingDetail.afip_condicion_iva || '—'}</dd>
                                        <dt className={styles.fieldLabel}>Domicilio</dt>
                                        <dd className={styles.fieldValue}>{pendingDetail.afip_domicilio || '—'}</dd>
                                        <dt className={styles.fieldLabel}>Doc. facturación</dt>
                                        <dd className={styles.fieldValueMono}>{pendingDetail.prefill_billing_doc_number || '—'}</dd>
                                      </dl>
                                    </section>
                                  </div>
                                  {Array.isArray(pendingDetail.superseded_values) && pendingDetail.superseded_values.length > 0 && (
                                    <section className={styles.inspectorPanel}>
                                      <h3 className={styles.inspectorLabel}>Historial de valores reemplazados</h3>
                                      <ul className={styles.supersededList}>
                                        {pendingDetail.superseded_values.map((sv, i) => (
                                          <li key={i} className={styles.detailText}>
                                            {sv.cuit || '—'} · {sv.name || '—'} · {sv.at ? new Date(sv.at).toLocaleString() : '—'}
                                          </li>
                                        ))}
                                      </ul>
                                    </section>
                                  )}
                                  {pendingDetail.suggested_ack_template && (
                                    <section className={styles.inspectorPanel}>
                                      <h3 className={styles.inspectorLabel}>Plantilla de acuse sugerida</h3>
                                      <p className={styles.detailText}>{pendingDetail.suggested_ack_template}</p>
                                      {row.message_id && (
                                        <div className={styles.inspectorFooter}>
                                          <button
                                            type="button"
                                            className="btn-tesla outline-subtle-primary sm"
                                            onClick={() => handlePrepararAcuse(row, pendingDetail.suggested_ack_template)}
                                          >
                                            <Send size={14} />
                                            Preparar acuse
                                          </button>
                                        </div>
                                      )}
                                    </section>
                                  )}
                                </div>
                              ) : null}
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  ))
                )}
              </tbody>
          </ResizableTableShell>

          <PaginationBar
            offset={pendingOffset}
            pageSize={PAGINATION_PAGE_SIZE}
            total={pendingTotal}
            unitLabel="pendientes"
            onOffsetChange={setPendingOffset}
          />
        </>
      )}

      {/* ====== TAB: Configuración ====== */}
      {activeTab === 'config' && puedeConfigurar && (() => {
        const rosterItem = configItems.find((item) => item.clave === LLM_ROSTER_CONFIG_KEY);
        const variableItems = configItems.filter((item) => item.clave !== LLM_ROSTER_CONFIG_KEY);
        const setDraft = (clave, valor) => setConfigDrafts((prev) => ({ ...prev, [clave]: valor }));
        return (
          <div className={styles.configSection}>
            {configError && (
              <div className={styles.errorBar}>
                <AlertTriangle size={14} />
                {configError}
              </div>
            )}

            {configLoading ? (
              <section className={styles.configCard}>
                <div className={styles.loadingCell}>Cargando...</div>
              </section>
            ) : (
              <>
                {rosterItem && (
                  <section className={styles.configCard} aria-labelledby="config-llm-title">
                    <header className={styles.configCardHeader}>
                      <h2 id="config-llm-title" className={styles.configCardTitle}>
                        <Server size={18} className={styles.configCardIcon} />
                        Proveedores LLM
                      </h2>
                      <p className={styles.configCardSubtitle}>
                        Round-robin por pregunta; si uno falla, pasa al siguiente.
                      </p>
                    </header>
                    <LlmProviderRosterEditor
                      value={configDrafts[LLM_ROSTER_CONFIG_KEY] ?? ''}
                      onChange={(next) => setDraft(LLM_ROSTER_CONFIG_KEY, next)}
                    />
                    <footer className={styles.configCardFooter}>
                      <button
                        type="button"
                        className="btn-tesla secondary sm"
                        onClick={() => setDraft(LLM_ROSTER_CONFIG_KEY, rosterItem.valor)}
                        disabled={
                          savingClave === LLM_ROSTER_CONFIG_KEY
                          || configDrafts[LLM_ROSTER_CONFIG_KEY] === rosterItem.valor
                        }
                      >
                        Descartar
                      </button>
                      <button
                        type="button"
                        className="btn-tesla primary sm"
                        onClick={() => handleConfigSave(LLM_ROSTER_CONFIG_KEY)}
                        disabled={
                          savingClave === LLM_ROSTER_CONFIG_KEY
                          || configDrafts[LLM_ROSTER_CONFIG_KEY] === rosterItem.valor
                        }
                      >
                        {savingClave === LLM_ROSTER_CONFIG_KEY
                          ? <Loader size={14} className={styles.spinning} />
                          : 'Guardar cambios'}
                      </button>
                    </footer>
                  </section>
                )}

                <section className={styles.configCard} aria-labelledby="config-vars-title">
                  <header className={styles.configCardHeader}>
                    <h2 id="config-vars-title" className={styles.configCardTitle}>
                      <Braces size={18} className={styles.configCardIcon} />
                      Variables de negocio
                    </h2>
                  </header>
                  <ul className={styles.varList}>
                    {variableItems.map((item) => {
                      const inputId = `config-var-${item.clave}`;
                      const dirty = configDrafts[item.clave] !== item.valor;
                      return (
                        <li key={item.clave} className={styles.varRow}>
                          <div className={styles.varMeta}>
                            <label htmlFor={inputId} className={styles.varKey}>{item.clave}</label>
                            {item.descripcion && (
                              <span className={styles.varDescription}>{item.descripcion}</span>
                            )}
                            {dirty && <span className={styles.varDirty}>modificado</span>}
                          </div>
                          <div className={styles.varControl}>
                            <input
                              id={inputId}
                              type="text"
                              className={styles.configInput}
                              value={configDrafts[item.clave] ?? ''}
                              onChange={(e) => setDraft(item.clave, e.target.value)}
                            />
                            <button
                              type="button"
                              className="btn-tesla outline-subtle-primary sm"
                              onClick={() => handleConfigSave(item.clave)}
                              disabled={savingClave === item.clave || !dirty}
                              aria-label={`Guardar ${item.clave}`}
                            >
                              {savingClave === item.clave ? <Loader size={14} className={styles.spinning} /> : 'Guardar'}
                            </button>
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                </section>
              </>
            )}

            <section className={styles.configCard} aria-labelledby="config-examples-title">
              <header className={styles.configCardHeader}>
                <h2 id="config-examples-title" className={styles.configCardTitle}>
                  <MessagesSquare size={18} className={styles.configCardIcon} />
                  Ejemplos de tono (few-shot)
                </h2>
                <p className={styles.configCardSubtitle}>Pares pregunta/respuesta que el bot imita.</p>
              </header>

              <div className={styles.newExampleForm}>
                <label className={styles.formField}>
                  <span className={styles.formLabel}>Categoría (opcional)</span>
                  <input
                    type="text"
                    placeholder="Categoría (opcional)"
                    className={styles.configInput}
                    value={newExample.category}
                    onChange={(e) => setNewExample((prev) => ({ ...prev, category: e.target.value }))}
                  />
                </label>
                <label className={styles.formField}>
                  <span className={styles.formLabel}>Pregunta ejemplo</span>
                  <input
                    type="text"
                    placeholder="Pregunta ejemplo"
                    className={styles.configInput}
                    value={newExample.question_example}
                    onChange={(e) => setNewExample((prev) => ({ ...prev, question_example: e.target.value }))}
                  />
                </label>
                <label className={`${styles.formField} ${styles.formFieldFull}`}>
                  <span className={styles.formLabel}>Respuesta ejemplo</span>
                  <textarea
                    rows={3}
                    placeholder="Respuesta ejemplo"
                    className={`${styles.configInput} ${styles.exampleTextarea}`}
                    value={newExample.answer_example}
                    onChange={(e) => setNewExample((prev) => ({ ...prev, answer_example: e.target.value }))}
                  />
                </label>
                <div className={styles.formActions}>
                  <button
                    type="button"
                    className="btn-tesla outline-subtle-primary sm"
                    onClick={handleCreateExample}
                    disabled={savingExample}
                  >
                    <Plus size={14} />
                    Agregar
                  </button>
                </div>
              </div>

              {examplesLoading ? (
                <div className={styles.loadingCell}>Cargando...</div>
              ) : examples.length === 0 ? (
                <div className={styles.emptyCell}>No hay ejemplos cargados</div>
              ) : (
                <ul className={styles.exampleGrid}>
                  {examples.map((ex) => (
                    <li key={ex.id} className={styles.exampleCard}>
                      <div className={styles.exampleCardTop}>
                        {ex.category ? <span className={styles.exampleChip}>{ex.category}</span> : <span />}
                        <button
                          type="button"
                          className="btn-tesla ghost sm"
                          onClick={() => handleDeleteExample(ex.id)}
                          title="Eliminar"
                          aria-label="Eliminar ejemplo"
                        >
                          <Trash2 size={14} />
                        </button>
                      </div>
                      <p className={styles.exampleQuestion}>
                        <span className={styles.examplePrefix}>P:</span> {ex.question_example}
                      </p>
                      <p className={styles.exampleAnswer}>
                        <span className={styles.examplePrefix}>R:</span> {ex.answer_example}
                      </p>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        );
      })()}

      {/* Edit / publish modal */}
      <ModalTesla
        isOpen={editQuestion !== null}
        title={editQuestion ? `Editar respuesta — pregunta #${editQuestion.id}` : ''}
        onClose={closeEdit}
        closeOnOverlay
        size="md"
      >
        {editQuestion && (
          <div className={`${styles.editBody} ${phone.fields}`}>
            <p className={styles.editQuestionText}>{editQuestion.question_text}</p>
            <textarea
              className={styles.editTextarea}
              rows={6}
              value={editText}
              onChange={(e) => setEditText(e.target.value)}
              maxLength={2000}
            />
            {softWarning && (
              <div className={styles.softWarning}>
                <AlertTriangle size={14} />
                {softWarning}
              </div>
            )}
            {actionError && (
              <div className={styles.errorBar}>
                <AlertTriangle size={14} />
                {actionError}
              </div>
            )}
            <div className={styles.editActions}>
              <button className="btn-tesla ghost sm" onClick={closeEdit} disabled={actionLoadingId === editQuestion.id}>
                Cancelar
              </button>
              <button
                className="btn-tesla outline-subtle-primary sm"
                onClick={handleSaveAnswer}
                disabled={actionLoadingId === editQuestion.id || !editText.trim()}
              >
                Guardar borrador
              </button>
              <button
                className="btn-tesla sm"
                onClick={handleSaveAndPublish}
                disabled={actionLoadingId === editQuestion.id || !editText.trim()}
              >
                <Send size={14} />
                Guardar y publicar
              </button>
            </div>
          </div>
        )}
      </ModalTesla>

      {/* Message edit modal (Mensajes tab, Phase A PR3) */}
      <ModalTesla
        isOpen={editMessage !== null}
        title={editMessage ? `Editar respuesta — mensaje #${editMessage.id}` : ''}
        onClose={closeMessageEdit}
        closeOnOverlay
        size="md"
      >
        {editMessage && (
          <div className={`${styles.editBody} ${phone.fields}`}>
            <p className={styles.editQuestionText}>{editMessage.text}</p>
            <textarea
              className={styles.editTextarea}
              rows={6}
              value={editMessageText}
              onChange={(e) => setEditMessageText(e.target.value)}
              maxLength={2000}
            />
            {messageSoftWarning && (
              <div className={styles.softWarning}>
                <AlertTriangle size={14} />
                {messageSoftWarning}
              </div>
            )}
            {msgActionError && (
              <div className={styles.errorBar}>
                <AlertTriangle size={14} />
                {msgActionError}
              </div>
            )}
            <div className={styles.editActions}>
              <button className="btn-tesla ghost sm" onClick={closeMessageEdit} disabled={msgActionLoadingId === editMessage.id}>
                Cancelar
              </button>
              <button
                className="btn-tesla outline-subtle-primary sm"
                onClick={handleSaveMessageAnswer}
                disabled={msgActionLoadingId === editMessage.id || !editMessageText.trim()}
              >
                Guardar borrador
              </button>
            </div>
          </div>
        )}
      </ModalTesla>

      {/* Pendientes — "done" modal (Phase 6, PR3). Fiscal audit trail (design
          decision #5): submit is blocked while `resolved_cuit` is empty. */}
      <ModalTesla
        isOpen={doneModalRow !== null}
        title={doneModalRow ? `Resolver pendiente #${doneModalRow.id}` : ''}
        onClose={closeDoneModal}
        closeOnOverlay
        size="sm"
      >
        {doneModalRow && (
          <div className={`${styles.editBody} ${phone.fields}`}>
            <label htmlFor="resolved-cuit-input">CUIT efectivamente facturado</label>
            <input
              id="resolved-cuit-input"
              type="text"
              className={styles.configInput}
              value={doneResolvedCuit}
              onChange={(e) => setDoneResolvedCuit(e.target.value)}
              placeholder="20147683511"
            />
            {pendingActionError && (
              <div className={styles.errorBar}>
                <AlertTriangle size={14} />
                {pendingActionError}
              </div>
            )}
            <div className={styles.editActions}>
              <button
                className="btn-tesla ghost sm"
                onClick={closeDoneModal}
                disabled={pendingActionLoadingId === doneModalRow.id}
              >
                Cancelar
              </button>
              <button
                className="btn-tesla sm"
                onClick={handleConfirmDone}
                disabled={pendingActionLoadingId === doneModalRow.id || !doneResolvedCuit.trim()}
              >
                Confirmar resolución
              </button>
            </div>
          </div>
        )}
      </ModalTesla>

      {/* Pendientes — cancel modal (Phase 6, PR3). */}
      <ModalTesla
        isOpen={cancelModalRow !== null}
        title={cancelModalRow ? `Cancelar pendiente #${cancelModalRow.id}` : ''}
        onClose={closeCancelModal}
        closeOnOverlay
        size="sm"
      >
        {cancelModalRow && (
          <div className={`${styles.editBody} ${phone.fields}`}>
            <label htmlFor="cancel-reason-input">Motivo (opcional)</label>
            <textarea
              id="cancel-reason-input"
              className={styles.editTextarea}
              rows={3}
              value={cancelReason}
              onChange={(e) => setCancelReason(e.target.value)}
            />
            {pendingActionError && (
              <div className={styles.errorBar}>
                <AlertTriangle size={14} />
                {pendingActionError}
              </div>
            )}
            <div className={styles.editActions}>
              <button
                className="btn-tesla ghost sm"
                onClick={closeCancelModal}
                disabled={pendingActionLoadingId === cancelModalRow.id}
              >
                Volver
              </button>
              <button
                className="btn-tesla outline-subtle-danger sm"
                onClick={handleConfirmCancel}
                disabled={pendingActionLoadingId === cancelModalRow.id}
              >
                Confirmar cancelación
              </button>
            </div>
          </div>
        )}
      </ModalTesla>

      {/* Pendientes — manual-create modal (blank from Pendientes, or
          prefilled from a Mensajes row the classifier missed). */}
      <ModalTesla
        isOpen={manualCreateOpen}
        title="Crear pendiente manual"
        onClose={closeManualCreate}
        closeOnOverlay
        size="md"
      >
        <div className={`${styles.editBody} ${phone.fields}`}>
          <label htmlFor="manual-pack-id">Pack ID</label>
          <input
            id="manual-pack-id"
            type="text"
            className={styles.configInput}
            value={manualCreateForm.pack_id}
            onChange={(e) => setManualCreateForm((prev) => ({ ...prev, pack_id: e.target.value }))}
          />
          <label htmlFor="manual-buyer-id">Buyer ID</label>
          <input
            id="manual-buyer-id"
            type="text"
            className={styles.configInput}
            value={manualCreateForm.buyer_id}
            onChange={(e) => setManualCreateForm((prev) => ({ ...prev, buyer_id: e.target.value }))}
          />
          <label htmlFor="manual-extracted-cuit">CUIT extraído</label>
          <input
            id="manual-extracted-cuit"
            type="text"
            className={styles.configInput}
            value={manualCreateForm.extracted_cuit}
            onChange={(e) => setManualCreateForm((prev) => ({ ...prev, extracted_cuit: e.target.value }))}
          />
          <label htmlFor="manual-extracted-name">Nombre extraído</label>
          <input
            id="manual-extracted-name"
            type="text"
            className={styles.configInput}
            value={manualCreateForm.extracted_name}
            onChange={(e) => setManualCreateForm((prev) => ({ ...prev, extracted_name: e.target.value }))}
          />
          <label htmlFor="manual-raw-text">Texto original</label>
          <textarea
            id="manual-raw-text"
            className={styles.editTextarea}
            rows={3}
            value={manualCreateForm.raw_text}
            onChange={(e) => setManualCreateForm((prev) => ({ ...prev, raw_text: e.target.value }))}
          />
          {manualCreateError && (
            <div className={styles.errorBar}>
              <AlertTriangle size={14} />
              {manualCreateError}
            </div>
          )}
          <div className={styles.editActions}>
            <button className="btn-tesla ghost sm" onClick={closeManualCreate} disabled={manualCreateSaving}>
              Cancelar
            </button>
            <button
              className="btn-tesla sm"
              onClick={handleManualCreateSave}
              disabled={manualCreateSaving}
            >
              Crear
            </button>
          </div>
        </div>
      </ModalTesla>
    </div>
  );
}
