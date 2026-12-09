import { useEffect, useState } from 'react';
import api from '../../services/api';
import ModalTesla, { ModalFooterButtons } from '../ModalTesla';
import { etapasActivas, fecha, motivo, nombre, pesos } from './formato';
import styles from './Oportunidades.module.css';

const CANALES = { whatsapp: 'WhatsApp', llamada: 'llamada', anura: 'llamada' };
// Form fields as text; `numero` ones go to the API as numbers.
const CAMPOS = [
  ['empresa', 'texto'],
  ['segmento', 'texto'],
  ['categoria', 'texto'],
  ['monto_estimado', 'numero'],
  ['etapa_id', 'numero'],
  ['probabilidad', 'numero'],
  ['proxima_accion', 'texto'],
  ['fecha_proxima_accion', 'texto'],
  ['observaciones', 'texto'],
];
const texto = (v) => (v == null ? '' : String(v));
const valor = (campo, tipo, form) => {
  const v = form[campo].trim();
  if (v === '') return null;
  return tipo === 'numero' ? Number(v) : v;
};

/**
 * Load a new opportunity (`oportunidad` null) or edit one: an edit sends only the fields that changed and shows the
 * history and the customer's last contact (`GET /crm/oportunidades/{id}`). A new one is for a prospect's company;
 * one tied to a GBP customer shows the customer and keeps it. An empty probability takes the stage's default.
 */
export default function OportunidadModal({ oportunidad, etapas, onCerrar, onGuardada }) {
  const nueva = oportunidad == null;
  const activas = etapasActivas(etapas);
  const inicial = Object.fromEntries(CAMPOS.map(([c]) => [c, texto(oportunidad?.[c])]));
  if (nueva) inicial.etapa_id = texto(activas[0]?.id);
  if (nueva) inicial.probabilidad = '';
  const [form, setForm] = useState(inicial);
  const [detalle, setDetalle] = useState(null);
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (nueva) return undefined;
    let vigente = true;
    api
      .get(`/crm/oportunidades/${oportunidad.id}`)
      .then(({ data }) => vigente && setDetalle(data))
      .catch(() => vigente && setDetalle({ historial: null }));
    return () => {
      vigente = false;
    };
  }, [nueva, oportunidad?.id]);

  const cambiar = (campo) => (e) => setForm({ ...form, [campo]: e.target.value });
  const cuerpo = () => {
    const datos = {};
    for (const [campo, tipo] of CAMPOS) {
      const v = valor(campo, tipo, form);
      if (nueva) {
        if (v != null) datos[campo] = v;
      } else if (form[campo] !== inicial[campo]) {
        datos[campo] = v;
      }
    }
    return datos;
  };
  const guardar = async () => {
    const datos = cuerpo();
    if (!nueva && Object.keys(datos).length === 0) {
      onCerrar();
      return;
    }
    setGuardando(true);
    setError(null);
    try {
      const { data } = nueva ? await api.post('/crm/oportunidades', datos) : await api.put(`/crm/oportunidades/${oportunidad.id}`, datos);
      const { historial, ultimo_contacto, ultimo_contacto_canal, dias_sin_contacto, ...fila } = data;
      onGuardada(fila);
    } catch (e) {
      setError(motivo(e, 'No se pudo guardar la oportunidad.'));
      setGuardando(false);
    }
  };

  const opcionesEtapa = nueva || activas.some((e) => e.id === oportunidad.etapa_id) ? activas : [...activas, etapas.find((e) => e.id === oportunidad.etapa_id)].filter(Boolean);
  const etapaElegida = etapas.find((e) => String(e.id) === form.etapa_id);
  const incompleta = !form.segmento || form.monto_estimado.trim() === '' || !form.etapa_id || (nueva && !form.empresa.trim());

  return (
    <ModalTesla
      isOpen
      onClose={onCerrar}
      title={nueva ? 'Nueva oportunidad' : nombre(oportunidad)}
      size="md"
      closeOnOverlay={false}
      footer={<ModalFooterButtons onCancel={onCerrar} onConfirm={guardar} confirmLoading={guardando} confirmDisabled={incompleta} />}
    >
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
      <div className={styles.formulario}>
        {oportunidad?.cust_id ? (
          <p className={styles.nota}>Cliente: {oportunidad.cliente}</p>
        ) : (
          <div className={styles.campo}>
            <label htmlFor="op-empresa">Empresa</label>
            <input id="op-empresa" className={styles.entrada} maxLength={200} value={form.empresa} onChange={cambiar('empresa')} />
          </div>
        )}
        <div className={styles.campo}>
          <label htmlFor="op-segmento">Segmento</label>
          <select id="op-segmento" className={styles.select} value={form.segmento} onChange={cambiar('segmento')}>
            <option value="">Elegí…</option>
            <option value="CF">CF</option>
            <option value="CORPO">CORPO</option>
          </select>
        </div>
        <div className={styles.campo}>
          <label htmlFor="op-categoria">Categoría</label>
          <input id="op-categoria" className={styles.entrada} maxLength={100} placeholder="PC/AIO, Notebooks…" value={form.categoria} onChange={cambiar('categoria')} />
        </div>
        <div className={styles.campo}>
          <label htmlFor="op-monto">Monto estimado</label>
          <input id="op-monto" type="number" min={0} step="0.01" className={styles.entrada} value={form.monto_estimado} onChange={cambiar('monto_estimado')} />
        </div>
        <div className={styles.campo}>
          <label htmlFor="op-etapa">Etapa</label>
          <select id="op-etapa" className={styles.select} value={form.etapa_id} onChange={cambiar('etapa_id')}>
            {opcionesEtapa.map((e) => (
              <option key={e.id} value={e.id}>
                {e.activa ? e.nombre : `${e.nombre} (inactiva)`}
              </option>
            ))}
          </select>
        </div>
        <div className={styles.campo}>
          <label htmlFor="op-probabilidad">Probabilidad (%)</label>
          <input
            id="op-probabilidad"
            type="number"
            min={0}
            max={100}
            step={1}
            className={styles.entrada}
            placeholder={etapaElegida ? `${etapaElegida.probabilidad} (la de la etapa)` : ''}
            value={form.probabilidad}
            onChange={cambiar('probabilidad')}
          />
        </div>
        <div className={styles.campo}>
          <label htmlFor="op-accion">Próxima acción</label>
          <input id="op-accion" className={styles.entrada} maxLength={500} value={form.proxima_accion} onChange={cambiar('proxima_accion')} />
        </div>
        <div className={styles.campo}>
          <label htmlFor="op-fecha">Fecha próxima acción</label>
          <input id="op-fecha" type="date" className={styles.entrada} value={form.fecha_proxima_accion} onChange={cambiar('fecha_proxima_accion')} />
        </div>
        <div className={`${styles.campo} ${styles.ancho}`}>
          <label htmlFor="op-observaciones">Observaciones</label>
          <textarea id="op-observaciones" className={styles.texto} rows={3} maxLength={2000} value={form.observaciones} onChange={cambiar('observaciones')} />
        </div>
      </div>

      {!nueva && detalle && (
        <>
          {detalle.ultimo_contacto && (
            <p className={styles.nota}>
              Último contacto: {fecha(detalle.ultimo_contacto)}
              {detalle.ultimo_contacto_canal && ` por ${CANALES[detalle.ultimo_contacto_canal] ?? detalle.ultimo_contacto_canal}`}
              {detalle.dias_sin_contacto != null && ` · ${detalle.dias_sin_contacto} ${detalle.dias_sin_contacto === 1 ? 'día' : 'días'} sin contacto`}
            </p>
          )}
          {detalle.historial === null ? (
            <p className={styles.nota}>No se pudo leer el historial.</p>
          ) : (
            detalle.historial.length > 0 && (
              <>
                <h3 className={styles.subtitulo}>Historial</h3>
                <ul className={styles.historial} aria-label="Historial">
                  {detalle.historial.map((c) => (
                    <li key={c.creado_at}>
                      <span>{fecha(c.creado_at)}</span> {c.etapa} · {c.probabilidad}% · {pesos(c.monto_estimado)}
                      {c.proxima_accion && ` · ${c.proxima_accion}`}
                      {c.fecha_proxima_accion && ` (${fecha(c.fecha_proxima_accion)})`}
                    </li>
                  ))}
                </ul>
              </>
            )
          )}
        </>
      )}
    </ModalTesla>
  );
}
