import { useEffect, useState } from 'react';
import { productosAPI } from '../../../services/api';
import { Change } from './FeedParts';
import styles from './panel.module.css';

/** The kinds of change the app logs (`TipoAccion`). One without a label here shows its code (never a shared generic
 * label: two unlabelled kinds would read the same in the card and in the type filter). */
const KIND_LABELS = {
  modificar_precio_clasica: 'Precio Clásica',
  modificar_precio_web: 'Precio Web',
  activar_rebate: 'Activar rebate',
  desactivar_rebate: 'Desactivar rebate',
  modificar_porcentaje_rebate: '% de rebate',
  marcar_out_of_cards: 'Out of Cards activado',
  desmarcar_out_of_cards: 'Out of Cards desactivado',
  activar_web_transferencia: 'Web transferencia activada',
  desactivar_web_transferencia: 'Web transferencia desactivada',
  modificacion_masiva: 'Modificación masiva',
  tn_despublicar: 'Despublicado en Tienda Nube',
  tn_publicar: 'Publicado en Tienda Nube',
  pxq_precio_publicado: 'Precio PxQ publicado',
  ml_vinculo_manual: 'Vínculo manual a publicación',
  ml_vinculo_sin_producto: 'Publicación marcada sin producto',
  ml_vinculo_automatico: 'Vínculo automático a publicación',
  sell_in_compra_creada: 'Compra de sell in cargada',
  sell_in_compra_anulada: 'Compra de sell in anulada',
  sell_in_compra_repartida: 'Compra de sell in repartida entre las facturas',
  sell_in_bono_creado: 'Bono de sell in cargado',
  sell_in_bono_editado: 'Bono de sell in editado',
  sell_in_bono_anulado: 'Bono de sell in anulado',
  sell_in_compra_bono_actualizada: 'Compra de sell in actualizada por bono',
  sell_in_modo_creado: 'Modo de costo de sell in cambiado',
  sell_out_campana_creada: 'Campaña de sell out cargada',
  sell_out_campana_editada: 'Campaña de sell out editada',
  sell_out_campana_anulada: 'Campaña de sell out anulada',
  sell_out_campana_tc_definido: 'Tipo de cambio de campaña definido',
  envio_producto_eleccion: 'Elección de costo de envío',
  venta_costo_editado: 'Costo de venta editado a mano',
  gestion_full_override: 'Gestión Full: cantidad ajustada a mano',
  gestion_full_pm_ready: 'Gestión Full: PM listo',
  gestion_full_pm_unlock: 'Gestión Full: PM desbloqueado',
  gestion_full_line_add: 'Gestión Full: línea agregada al envío',
  gestion_full_lines_ready: 'Gestión Full: líneas listas',
  gestion_full_qty_export: 'Gestión Full: cantidad a enviar',
  gestion_full_inbound_set: 'Gestión Full: inbound asignado',
  gestion_full_lines_remove: 'Gestión Full: líneas quitadas del envío',
  gestion_full_inbound_clear: 'Gestión Full: inbound quitado',
  gestion_full_exported: 'Gestión Full: envío exportado',
  gestion_full_locked: 'Gestión Full: envío cerrado',
  gestion_full_caja: 'Gestión Full: unidades por caja',
  gestion_full_caja_import: 'Gestión Full: unidades por caja importadas',
  gestion_full_plan_reset: 'Gestión Full: planificación reiniciada',
};

const NUMBER = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 2 });

// The server stores the moment in UTC without a zone; shown in Buenos Aires, like Productos' history.
const WHEN = new Intl.DateTimeFormat('es-AR', {
  day: '2-digit',
  month: '2-digit',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
  timeZone: 'America/Argentina/Buenos_Aires',
});

function when(value) {
  const at = new Date(/[zZ]|[+-]\d{2}:?\d{2}$/.test(value) ? value : `${value}Z`);
  return Number.isNaN(at.getTime()) ? value : WHEN.format(at).replace(', ', ' ');
}

/** A logged value in words; a side the change does not have stays `null`. */
function show(value) {
  if (value === undefined || value === null) return null;
  if (typeof value === 'boolean') return value ? 'Sí' : 'No';
  if (typeof value === 'number') return NUMBER.format(value);
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

/** `precio_lista_ml` as "Precio lista ml". */
const fieldLabel = (key) => {
  const words = key.replace(/_/g, ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
};

/** Every field either side logged, in the order they first appear. */
function lines(before, after) {
  const keys = [...new Set([...Object.keys(before ?? {}), ...Object.keys(after ?? {})])];
  return keys.map((key) => ({ key, before: show(before?.[key]), after: show(after?.[key]) }));
}

function describeError(error) {
  if (error?.response?.status === 403) return 'No tenés permiso para ver la auditoría.';
  return 'No se pudo cargar la auditoría.';
}

/** Rows per request: the tab pages with "Ver más" (auditoria-pestana S4). */
export const PAGE_SIZE = 50;

const kindLabel = (kind) => KIND_LABELS[kind] ?? kind;

function Entry({ entry }) {
  // No values left (the server hid a cost the user may not see): no empty lines block.
  const changes = lines(entry.valores_anteriores, entry.valores_nuevos);
  return (
    <li>
      <article className={styles.entry}>
        <div className={styles.entryHead}>
          <h4 className={`${styles.entryTitle} ${styles.changeKind}`}>{kindLabel(entry.tipo_accion)}</h4>
          <time className={styles.entryWhen} dateTime={entry.fecha_cambio}>
            {when(entry.fecha_cambio)}
          </time>
        </div>
        <span className={styles.note}>
          {entry.usuario_nombre} · {entry.usuario_email}
          {entry.es_masivo &&
            ` · Masivo${entry.productos_afectados ? ` (${NUMBER.format(entry.productos_afectados)} productos)` : ''}`}
        </span>
        {changes.length > 0 && (
          <div className={styles.lines}>
            {changes.map((line) => (
              <div key={line.key} className={styles.line} data-line="">
                <span className={styles.lineLabel}>{fieldLabel(line.key)}</span>
                <Change before={line.before} after={line.after} />
              </div>
            ))}
          </div>
        )}
        {entry.comentario && <p className={styles.note}>{entry.comentario}</p>}
      </article>
    </li>
  );
}

/**
 * The audit of one product, newest first: the changes made in the app, with who made each one and its values before
 * and after, the same log the old Productos "Historial de Cambios" reads (`GET /productos/{id}/auditoria`). Not
 * Mercado Libre's own history (a publication's Eventos and Historial tabs). It loads when it is mounted (its tab is
 * opened), PAGE_SIZE rows at a time with "Ver más". Its kind filter narrows what is loaded.
 *
 * With `mla` (a publication's panel) a "Solo esta publicación" chip narrows it to the rows naming that publication
 * (PxQ, links, shipping choice); every other change of the product reaches all its publications, so it starts off.
 * Mount it with `key={productItemId}`.
 *
 * @param {object} props
 * @param {number} props.productItemId The ERP product.
 * @param {string} [props.mla] The publication whose panel shows it.
 */
export default function ProductChangesTab({ productItemId, mla }) {
  const [soloPublicacion, setSoloPublicacion] = useState(false);
  const [feed, setFeed] = useState({ status: 'loading', entries: [], more: false, error: null });
  const [page, setPage] = useState(0);
  const [attempt, setAttempt] = useState(0);
  const [kind, setKind] = useState('');

  useEffect(() => {
    let current = true;
    // One row past the page says whether another page exists: exactly PAGE_SIZE rows never offer an empty "Ver más".
    const params = { limit: PAGE_SIZE + 1, offset: page * PAGE_SIZE, ...(soloPublicacion && mla ? { mla } : {}) };
    productosAPI
      .auditoria(productItemId, params)
      .then(({ data }) => {
        if (!current) return;
        const fetched = Array.isArray(data) ? data : [];
        const rows = fetched.slice(0, PAGE_SIZE);
        setFeed((prev) => ({
          status: 'ready',
          entries: page === 0 ? rows : [...prev.entries, ...rows],
          more: fetched.length > PAGE_SIZE,
          error: null,
        }));
      })
      .catch((error) => current && setFeed((prev) => ({ ...prev, status: page === 0 ? 'error' : 'ready', moreError: page > 0, error })));
    return () => {
      current = false;
    };
  }, [productItemId, mla, soloPublicacion, page, attempt]);

  const restart = (cambios = {}) => {
    setFeed({ status: 'loading', entries: [], more: false, error: null });
    setKind('');
    setPage(0);
    setAttempt((n) => n + 1);
    if ('solo' in cambios) setSoloPublicacion(cambios.solo);
  };
  // After a failed page, the same page again (`attempt`), never the next one: no page is skipped.
  const loadMore = () => {
    const retry = feed.moreError;
    setFeed((prev) => ({ ...prev, loadingMore: true, moreError: false }));
    if (retry) setAttempt((n) => n + 1);
    else setPage((n) => n + 1);
  };

  const chip = mla && (
    <div className={styles.chips} role="group" aria-label="Alcance de la auditoría">
      <button type="button" className={styles.chip} aria-pressed={!soloPublicacion} onClick={() => restart({ solo: false })}>
        Todo el producto
      </button>
      <button type="button" className={styles.chip} aria-pressed={soloPublicacion} onClick={() => restart({ solo: true })}>
        Solo esta publicación
      </button>
    </div>
  );

  if (feed.status === 'loading') {
    return (
      <>
        {chip}
        <p className={styles.note} role="status">
          Cargando auditoría…
        </p>
      </>
    );
  }
  if (feed.status === 'error') {
    return (
      <>
        {chip}
        <div className={styles.error} role="alert">
          <span>{describeError(feed.error)}</span>
          <button type="button" className="btn-tesla outline sm" onClick={() => restart()}>
            Reintentar
          </button>
        </div>
      </>
    );
  }
  const kinds = [...new Set(feed.entries.map((e) => e.tipo_accion))];
  // A kind no loaded row has any more filters nothing (never an empty list without its select).
  const activeKind = kinds.includes(kind) ? kind : '';
  const shown = activeKind ? feed.entries.filter((e) => e.tipo_accion === activeKind) : feed.entries;
  return (
    <>
      {chip}
      {feed.entries.length === 0 ? (
        <p className={styles.note}>
          {soloPublicacion ? 'No hay cambios de esta publicación hechos desde la app.' : 'No hay cambios hechos desde la app en este producto.'}
        </p>
      ) : (
        <>
          {kinds.length > 1 && (
            <label className={styles.kindFilter}>
              Tipo de cambio
              <select value={activeKind} onChange={(e) => setKind(e.target.value)} className={styles.kindSelect}>
                <option value="">Todos</option>
                {kinds.map((k) => (
                  <option key={k} value={k}>
                    {kindLabel(k)}
                  </option>
                ))}
              </select>
            </label>
          )}
          <ul className={styles.entries}>
            {shown.map((entry) => (
              <Entry key={entry.id} entry={entry} />
            ))}
          </ul>
        </>
      )}
      {feed.moreError && (
        <p className={styles.error} role="alert">
          {describeError(feed.error)}
        </p>
      )}
      {feed.more && (
        <button type="button" className="btn-tesla outline sm" onClick={loadMore} disabled={feed.loadingMore && !feed.moreError}>
          {feed.loadingMore && !feed.moreError ? 'Cargando…' : 'Ver más'}
        </button>
      )}
    </>
  );
}
