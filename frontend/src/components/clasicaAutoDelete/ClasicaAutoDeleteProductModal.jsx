import { useEffect, useState } from 'react';
import { clasicaAutoDeleteAPI } from '../../services/api';
import ModalTesla, { ModalFooterButtons } from '../ModalTesla';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import styles from './ClasicaAutoDeleteProductModal.module.css';
import {
  ACTION_OPTIONS,
  HELP_TEXT,
  formatDateTime,
  formatPercent,
  formatPrice,
  keptMarkupLabel,
  reasonsLabel,
  restoreBlockedText,
  SAFETY_MARKUP_NEGATIVE,
  toNumberOrNull,
} from './clasicaAutoDelete';

const toForm = (override) => ({
  stock_days: String(override?.stock_days ?? ''),
  paused_days: String(override?.paused_days ?? ''),
  unchanged_days: String(override?.unchanged_days ?? ''),
  action: override?.action ?? '',
  safety_markup: String(override?.safety_markup ?? ''),
});

// Per-product override of the automatic Clásica price deletion. An empty field means "usar global" (sent as null).
export default function ClasicaAutoDeleteProductModal({ itemId, descripcion, onClose }) {
  const [state, setState] = useState(null);
  const [globals, setGlobals] = useState(null);
  const [form, setForm] = useState(null);
  const [error, setError] = useState(null);
  const [saving, setSaving] = useState(false);
  const [toRestore, setToRestore] = useState(null);

  const apply = (data) => {
    setState(data);
    setForm(toForm(data.override));
  };

  useEffect(() => {
    clasicaAutoDeleteAPI
      .getProduct(itemId)
      .then(({ data }) => apply(data))
      .catch((err) => setError(apiErrorMessage(err, 'No se pudo cargar la configuración del producto')));
    // The global values are only a hint for the placeholders: failing to read them is not an error.
    clasicaAutoDeleteAPI
      .getSettings()
      .then(({ data }) => setGlobals(data))
      .catch(() => setGlobals(null));
  }, [itemId]);

  const setField = (key, value) => setForm((f) => ({ ...f, [key]: value }));

  // The effective value equals the global one exactly when the product has no override for that field.
  const globalOf = (key) => globals?.[key] ?? (state?.override?.[key] == null ? state?.effective?.[key] : undefined);
  const placeholderOf = (key) => (globalOf(key) === undefined ? '' : `Global: ${globalOf(key)}`);
  const actionLabel = (value) => ACTION_OPTIONS.find((o) => o.value === value)?.label;

  const save = async () => {
    if (toNumberOrNull(form.safety_markup) < 0) {
      setError(SAFETY_MARKUP_NEGATIVE);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const { data } = await clasicaAutoDeleteAPI.saveProduct(itemId, {
        stock_days: toNumberOrNull(form.stock_days),
        paused_days: toNumberOrNull(form.paused_days),
        unchanged_days: toNumberOrNull(form.unchanged_days),
        action: form.action || null,
        safety_markup: toNumberOrNull(form.safety_markup),
      });
      apply(data);
    } catch (err) {
      setError(apiErrorMessage(err, 'No se pudo guardar la configuración'));
    } finally {
      setSaving(false);
    }
  };

  const restore = async (deletion) => {
    setToRestore(null);
    setError(null);
    try {
      await clasicaAutoDeleteAPI.restore(deletion.id);
      const { data } = await clasicaAutoDeleteAPI.getProduct(itemId);
      apply(data);
    } catch (err) {
      setError(apiErrorMessage(err, 'No se pudo restaurar el precio'));
    }
  };

  const last = state?.last_deletion;

  return (
    <div className="shortcuts-modal-overlay" onClick={onClose}>
      <div className="shortcuts-modal config-modal" role="dialog" aria-label="Borrado automático Clásica" onClick={(e) => e.stopPropagation()}>
        <div className="shortcuts-header">
          <h2>Borrado automático Clásica</h2>
          <button type="button" onClick={onClose} className="close-btn" aria-label="Cerrar">
            ✕
          </button>
        </div>
        <div className="config-modal-content">
          {descripcion && <p className={styles.ayuda}>{descripcion}</p>}
          {error && <div className={styles.mensajeError}>{error}</div>}
          {form && (
            <>
              <p className={styles.ayuda}>{HELP_TEXT} Dejá un campo vacío para usar el valor global.</p>
              <label className={styles.campo}>
                Días sin stock (N)
                <input
                  type="number"
                  min="1"
                  max="365"
                  className={styles.input}
                  value={form.stock_days}
                  placeholder={placeholderOf('stock_days')}
                  onChange={(e) => setField('stock_days', e.target.value)}
                />
              </label>
              <label className={styles.campo}>
                Días con todas las publicaciones pausadas (N1)
                <input
                  type="number"
                  min="1"
                  max="365"
                  className={styles.input}
                  value={form.paused_days}
                  placeholder={placeholderOf('paused_days')}
                  onChange={(e) => setField('paused_days', e.target.value)}
                />
              </label>
              <label className={styles.campo}>
                Días sin variación de precio (N2, 0 = no borrar)
                <input
                  type="number"
                  min="0"
                  max="365"
                  className={styles.input}
                  value={form.unchanged_days}
                  placeholder={placeholderOf('unchanged_days')}
                  onChange={(e) => setField('unchanged_days', e.target.value)}
                />
              </label>
              <label className={styles.campo}>
                Acción
                <select className={styles.select} value={form.action} onChange={(e) => setField('action', e.target.value)}>
                  <option value="">
                    Usar global{globalOf('action') ? ` (${actionLabel(globalOf('action'))})` : ''}
                  </option>
                  {ACTION_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className={styles.campo}>
                Markup de seguridad (%)
                <input
                  type="number"
                  min="0"
                  max="1000"
                  step="0.01"
                  className={styles.input}
                  value={form.safety_markup}
                  placeholder={placeholderOf('safety_markup')}
                  onChange={(e) => setField('safety_markup', e.target.value)}
                />
              </label>
            </>
          )}

          {last && (
            <div className={styles.ultimo}>
              <h4>Último borrado</h4>
              <dl>
                <dt>Fecha</dt>
                <dd>{formatDateTime(last.deleted_at)}</dd>
                <dt>Motivo</dt>
                <dd>{reasonsLabel(last.reasons)}</dd>
                <dt>Precio anterior</dt>
                <dd>{formatPrice(last.previous_price)}</dd>
                <dt>Markup anterior</dt>
                <dd>{formatPercent(last.previous_markup)}</dd>
                <dt>Markup aplicado</dt>
                <dd>{keptMarkupLabel(last)}</dd>
              </dl>
              {last.can_restore && (
                <button type="button" className="btn-tesla outline-subtle-primary" onClick={() => setToRestore(last)}>
                  Restaurar
                </button>
              )}
              {!last.can_restore && !last.restored_at && (
                <>
                  <button type="button" className="btn-tesla outline-subtle-primary" disabled title={restoreBlockedText(last)}>
                    Restaurar
                  </button>
                  <p className={styles.ayuda}>{restoreBlockedText(last)}</p>
                </>
              )}
            </div>
          )}

          <div className="config-modal-actions">
            <button type="button" onClick={onClose} className="btn-tesla secondary">
              Cerrar
            </button>
            <button type="button" onClick={save} disabled={!form || saving} className="btn-tesla outline-subtle-primary">
              Guardar
            </button>
          </div>
        </div>
      </div>
      {toRestore && (
        <ModalTesla
          isOpen
          onClose={() => setToRestore(null)}
          title="Confirmar restauración"
          size="sm"
          footer={
            <ModalFooterButtons
              onCancel={() => setToRestore(null)}
              onConfirm={() => restore(toRestore)}
              confirmText="Sí, restaurar"
              cancelText="Cancelar"
            />
          }
        >
          <p>¿Restaurar el último precio Clásica borrado?</p>
        </ModalTesla>
      )}
    </div>
  );
}
