import { useEffect, useState } from 'react';
import api from '../../services/api';
import { useDebounce } from '../../hooks/useDebounce';
import ModalTesla, { ModalFooterButtons } from '../ModalTesla';
import { etapasActivas, fecha, motivo, nombre, pesos, sinDetalle } from './formato';
import styles from './Oportunidades.module.css';
import MailVinculados from '../mail/MailVinculados';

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
  ['usuario_id', 'numero'],
];

/** The new opportunity's GBP customer: search `GET /crm/clientes` (2+ letters) and pick one. */
function ElegirCliente({ elegido, onElegir }) {
  const [q, setQ] = useState('');
  const buscado = useDebounce(q.trim(), 300);
  const [resultados, setResultados] = useState(null);
  useEffect(() => {
    if (buscado.length < 2) {
      setResultados(null);
      return undefined;
    }
    let vigente = true;
    api
      .get('/crm/clientes', { params: { q: buscado } })
      .then(({ data }) => vigente && setResultados(data.items))
      .catch(() => vigente && setResultados([]));
    return () => {
      vigente = false;
    };
  }, [buscado]);

  if (elegido) {
    return (
      <p className={styles.filtroCliente}>
        <span>
          Cliente: {elegido.nombre ?? 'Sin nombre'} ({elegido.cust_id})
        </span>
        <button type="button" className="btn-tesla ghost sm" onClick={() => onElegir(null)}>
          Cambiar
        </button>
      </p>
    );
  }
  return (
    <div className={`${styles.campo} ${styles.ancho}`}>
      <label htmlFor="op-cliente">Buscar cliente</label>
      <input id="op-cliente" type="search" className={styles.entrada} placeholder="Nombre, CUIT o código" value={q} onChange={(e) => setQ(e.target.value)} />
      {resultados && resultados.length === 0 && <p className={styles.nota}>Sin resultados.</p>}
      {resultados && resultados.length > 0 && (
        <ul className={styles.resultados}>
          {resultados.map((c) => (
            <li key={c.cust_id}>
              <button type="button" onClick={() => onElegir(c)}>
                {[c.nombre ?? 'Sin nombre', c.ciudad, c.cust_id].filter(Boolean).join(' · ')}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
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
export default function OportunidadModal({ oportunidad, etapas, vendedores, onCerrar, onGuardada }) {
  const nueva = oportunidad == null;
  const activas = etapasActivas(etapas);
  const inicial = Object.fromEntries(CAMPOS.map(([c]) => [c, texto(oportunidad?.[c])]));
  if (nueva) inicial.etapa_id = texto(activas[0]?.id);
  if (nueva) inicial.probabilidad = '';
  const [form, setForm] = useState(inicial);
  // A new one is for a prospect's company or for a GBP customer picked from the CRM search.
  const [tipo, setTipo] = useState('empresa');
  const [clienteElegido, setClienteElegido] = useState(null);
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
    for (const [campo, clase] of CAMPOS) {
      const v = valor(campo, clase, form);
      if (nueva) {
        if (v != null) datos[campo] = v;
      } else if (form[campo] !== inicial[campo]) {
        datos[campo] = v;
      }
    }
    if (nueva && tipo === 'cliente') {
      delete datos.empresa;
      datos.cust_id = clienteElegido.cust_id;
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
      const fila = sinDetalle(data);
      onGuardada(fila);
    } catch (e) {
      setError(motivo(e, 'No se pudo guardar la oportunidad.'));
      setGuardando(false);
    }
  };

  const opcionesEtapa = nueva || activas.some((e) => e.id === oportunidad.etapa_id) ? activas : [...activas, etapas.find((e) => e.id === oportunidad.etapa_id)].filter(Boolean);
  const etapaElegida = etapas.find((e) => String(e.id) === form.etapa_id);
  // A new one needs its customer or company; an edited prospect keeps its company, and its probability (empty only
  // on a new one, where it takes the stage's).
  const sinQuien = nueva
    ? (tipo === 'cliente' ? !clienteElegido : !form.empresa.trim())
    : oportunidad.cust_id == null && !form.empresa.trim();
  const sinProbabilidad = !nueva && form.probabilidad.trim() === '';
  const incompleta = !form.segmento || form.monto_estimado.trim() === '' || !form.etapa_id || sinQuien || sinProbabilidad;
  // The seller in charge (crm.ver_equipo only): empty = yourself on a new one; the current one is always offered.
  const opcionesVendedor =
    vendedores && oportunidad && !vendedores.some((v) => v.usuario_id === oportunidad.usuario_id)
      ? [...vendedores, { usuario_id: oportunidad.usuario_id, nombre: oportunidad.vendedor ?? `Usuario ${oportunidad.usuario_id}` }]
      : vendedores;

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
        {nueva && (
          <fieldset className={`${styles.tipo} ${styles.ancho}`} aria-label="Para quién">
            {[
              ['empresa', 'Empresa (prospecto)'],
              ['cliente', 'Cliente'],
            ].map(([clave, etiqueta]) => (
              <label key={clave}>
                <input type="radio" name="op-tipo" value={clave} checked={tipo === clave} onChange={() => setTipo(clave)} /> {etiqueta}
              </label>
            ))}
          </fieldset>
        )}
        {oportunidad?.cust_id ? (
          <>
            <p className={styles.nota}>Cliente: {oportunidad.cliente}</p>
            <MailVinculados filtro={{ cliente_cust_id: oportunidad.cust_id }} />
          </>
        ) : nueva && tipo === 'cliente' ? (
          <ElegirCliente elegido={clienteElegido} onElegir={setClienteElegido} />
        ) : (
          <div className={styles.campo}>
            <label htmlFor="op-empresa">Empresa</label>
            <input id="op-empresa" className={styles.entrada} maxLength={120} value={form.empresa} onChange={cambiar('empresa')} />
          </div>
        )}
        {opcionesVendedor && (
          <div className={styles.campo}>
            <label htmlFor="op-vendedor">Vendedor a cargo</label>
            <select id="op-vendedor" className={styles.select} value={form.usuario_id} onChange={cambiar('usuario_id')}>
              {nueva && <option value="">Vos</option>}
              {opcionesVendedor.map((v) => (
                <option key={v.usuario_id} value={v.usuario_id}>
                  {v.nombre}
                </option>
              ))}
            </select>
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
          <input id="op-categoria" className={styles.entrada} maxLength={60} placeholder="PC/AIO, Notebooks…" value={form.categoria} onChange={cambiar('categoria')} />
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
                  {detalle.historial.map((c, i) => (
                    <li key={`${c.creado_at}-${i}`}>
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
