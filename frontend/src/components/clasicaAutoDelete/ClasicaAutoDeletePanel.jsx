import { useCallback, useEffect, useState } from 'react';
import { clasicaAutoDeleteAPI } from '../../services/api';
import ModalTesla, { ModalFooterButtons } from '../ModalTesla';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import PhoneTable from '../kit/PhoneTable';
import styles from './ClasicaAutoDeletePanel.module.css';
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
  sourceLabel,
} from './clasicaAutoDelete';

const PAGE_SIZE = 50;

// Admin → Borrado Clásica: the global criteria (N, N1, action, safety markup) and the log of deleted Clásica prices
// with its Restaurar button. Only admins can save; the backend answers 403 otherwise and its message is shown.
export default function ClasicaAutoDeletePanel() {
  const [form, setForm] = useState(null);
  const [updatedInfo, setUpdatedInfo] = useState(null);
  const [message, setMessage] = useState(null);
  const [saving, setSaving] = useState(false);
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [onlyActive, setOnlyActive] = useState(true);
  const [listError, setListError] = useState(null);
  const [toRestore, setToRestore] = useState(null);

  const applySettings = (data) => {
    setForm({
      stock_days: String(data.stock_days ?? ''),
      paused_days: String(data.paused_days ?? ''),
      unchanged_days: String(data.unchanged_days ?? ''),
      action: data.action ?? 'delete',
      safety_markup: String(data.safety_markup ?? ''),
    });
    setUpdatedInfo(data.updated_at ? { at: data.updated_at, by: data.updated_by_name } : null);
  };

  useEffect(() => {
    clasicaAutoDeleteAPI
      .getSettings()
      .then(({ data }) => applySettings(data))
      .catch((err) => setMessage({ type: 'error', text: apiErrorMessage(err, 'No se pudo cargar la configuración') }));
  }, []);

  const loadDeletions = useCallback(() => {
    clasicaAutoDeleteAPI
      .listDeletions({ page, page_size: PAGE_SIZE, only_active: onlyActive })
      .then(({ data }) => {
        setItems(data.items || []);
        setTotal(data.total || 0);
        setListError(null);
      })
      .catch((err) => setListError(apiErrorMessage(err, 'No se pudo cargar la lista de precios borrados')));
  }, [page, onlyActive]);

  useEffect(() => {
    loadDeletions();
  }, [loadDeletions]);

  const setField = (key, value) => setForm((f) => ({ ...f, [key]: value }));

  const save = async (e) => {
    e.preventDefault();
    if (Number(form.safety_markup) < 0) {
      setMessage({ type: 'error', text: SAFETY_MARKUP_NEGATIVE });
      return;
    }
    setSaving(true);
    setMessage(null);
    try {
      const { data } = await clasicaAutoDeleteAPI.saveSettings({
        stock_days: Number(form.stock_days),
        paused_days: Number(form.paused_days),
        unchanged_days: Number(form.unchanged_days),
        action: form.action,
        safety_markup: Number(form.safety_markup),
      });
      applySettings(data);
      setMessage({ type: 'ok', text: 'Configuración guardada' });
    } catch (err) {
      setMessage({ type: 'error', text: apiErrorMessage(err, 'No se pudo guardar la configuración') });
    } finally {
      setSaving(false);
    }
  };

  const restore = async (deletion) => {
    setToRestore(null);
    setMessage(null);
    try {
      await clasicaAutoDeleteAPI.restore(deletion.id);
      setMessage({ type: 'ok', text: `Precio de ${deletion.codigo} restaurado` });
      loadDeletions();
    } catch (err) {
      setMessage({ type: 'error', text: apiErrorMessage(err, 'No se pudo restaurar el precio') });
    }
  };

  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className={styles.container}>
      <div className={styles.encabezado}>
        <h3 className={styles.titulo}>Borrado automático del precio Clásica</h3>
      </div>

      {message && (
        <div className={`${styles.mensaje} ${message.type === 'ok' ? styles.ok : styles.error}`} role="status">
          {message.text}
        </div>
      )}

      {form && (
        <form className={styles.formulario} onSubmit={save}>
          <label className={styles.campo}>
            Días sin stock (N)
            <input
              type="number"
              min="1"
              max="365"
              className={styles.input}
              value={form.stock_days}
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
              onChange={(e) => setField('unchanged_days', e.target.value)}
            />
          </label>
          <label className={styles.campo}>
            Acción
            <select className={styles.select} value={form.action} onChange={(e) => setField('action', e.target.value)}>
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
              onChange={(e) => setField('safety_markup', e.target.value)}
            />
          </label>
          <p className={styles.ayuda}>
            {HELP_TEXT} El markup de seguridad se usa cuando la acción (global o de un producto) es la de seguridad.
          </p>
          <div className={styles.accionesForm}>
            <button type="submit" className={styles.botonPrimario} disabled={saving}>
              Guardar
            </button>
            {updatedInfo && (
              <span className={styles.meta}>
                Última modificación: {formatDateTime(updatedInfo.at)}
                {updatedInfo.by ? ` por ${updatedInfo.by}` : ''}
              </span>
            )}
          </div>
        </form>
      )}

      <div className={styles.encabezado}>
        <h3 className={styles.titulo}>Precios Clásica borrados</h3>
        <label className={styles.filtro}>
          <input
            type="checkbox"
            checked={onlyActive}
            onChange={(e) => {
              setOnlyActive(e.target.checked);
              setPage(1);
            }}
          />
          Solo sin restaurar
        </label>
      </div>

      {listError && <div className={`${styles.mensaje} ${styles.error}`}>{listError}</div>}

      <PhoneTable className={styles.tablaScroll} fixed={3}>
        <table className={styles.tabla}>
          <thead>
            <tr>
              <th>Fecha</th>
              <th>Código</th>
              <th>Descripción</th>
              <th>Origen</th>
              <th>Motivo</th>
              <th>Precio anterior</th>
              <th>Markup anterior</th>
              <th>Markup aplicado</th>
              <th>Restaurado</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {items.map((d) => (
              <tr key={d.id}>
                <td>{formatDateTime(d.deleted_at)}</td>
                <td>{d.codigo}</td>
                <td>{d.descripcion}</td>
                <td>{sourceLabel(d.source)}</td>
                <td>{reasonsLabel(d.reasons)}</td>
                <td className={styles.numero}>{formatPrice(d.previous_price)}</td>
                <td className={styles.numero}>{formatPercent(d.previous_markup)}</td>
                <td>{keptMarkupLabel(d)}</td>
                <td>{d.restored_at ? `${formatDateTime(d.restored_at)}${d.restored_by_name ? ` (${d.restored_by_name})` : ''}` : '-'}</td>
                <td>
                  {d.can_restore && (
                    <button type="button" className={styles.boton} onClick={() => setToRestore(d)}>
                      Restaurar
                    </button>
                  )}
                  {!d.can_restore && !d.restored_at && (
                    <>
                      <button type="button" className={styles.boton} disabled title={restoreBlockedText(d)}>
                        Restaurar
                      </button>
                      <div className={styles.meta} data-rol="restore-blocked">
                        {restoreBlockedText(d)}
                      </div>
                    </>
                  )}
                </td>
              </tr>
            ))}
            {items.length === 0 && (
              <tr>
                <td colSpan={10} className={styles.meta}>
                  No hay precios borrados
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </PhoneTable>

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
          <p>{`¿Restaurar el precio Clásica de ${toRestore.codigo}?`}</p>
        </ModalTesla>
      )}

      {pages > 1 && (
        <div className={styles.paginacion}>
          <button type="button" className={styles.boton} disabled={page <= 1} onClick={() => setPage(page - 1)}>
            Anterior
          </button>
          <span>
            Página {page} de {pages}
          </span>
          <button type="button" className={styles.boton} disabled={page >= pages} onClick={() => setPage(page + 1)}>
            Siguiente
          </button>
        </div>
      )}
    </div>
  );
}
