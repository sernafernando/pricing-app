import { useEffect, useState } from 'react';
import { ArrowLeft, Eye } from 'lucide-react';
import api from '../../services/api';
import ModalTesla from '../ModalTesla';
import { TAMANOS, domicilioLabel, zonaLabel } from '../etiquetasMlGrupos';
import styles from './HistorialImpresiones.module.css';

// "Historial de impresiones" of Preparación → Etiquetas ML (etiquetas-preset-log-duplicada S3): who printed, when, in
// which mode and tipo, whether it was a reprint, with which filters and preset, and how many labels; one opens to its
// labels. Filtered by user and by date (the last 7 days at first).
const URL_HISTORIAL = '/preparacion/etiquetas-ml/impresiones';
const LIMITE = 200;
const MODOS = { lote: 'Lote', seleccion: 'Selección', individual: 'Individual' };
const TIPOS = { flex: 'Flex', turbo: 'Turbo', colecta: 'Colecta' };

const diaLocal = (offset = 0) => {
  const d = new Date();
  d.setDate(d.getDate() + offset);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

const formatoPrecio = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 0 });
const formatoFecha = new Intl.DateTimeFormat('es-AR', {
  day: '2-digit',
  month: '2-digit',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  // 24-hour clock as everywhere else in the app: some ICU builds default es-AR to "01:40 p. m.".
  hourCycle: 'h23',
});
const fechaHora = (valor) => {
  const fecha = new Date(valor);
  return Number.isNaN(fecha.getTime()) ? (valor ?? '') : formatoFecha.format(fecha);
};
const siNo = (valor) => (valor ? 'Sí' : 'No');
const esVerdadero = (valor) => valor === true || valor === 'true' || valor === '1';

/** The print's filters and preset as the operator reads them (the tipo has its own column). */
function resumenFiltros(filtros = {}) {
  const partes = [];
  if (filtros.buscar) partes.push(`N° de envío: ${filtros.buscar}`);
  if (filtros.fecha_despacho) {
    partes.push(`Despacho ${filtros.fecha_despacho.slice(8, 10)}/${filtros.fecha_despacho.slice(5, 7)}`);
  }
  if (filtros.preset) partes.push(`Preset: ${filtros.preset}`);
  const tamano = TAMANOS.find((t) => t.key === filtros.tamano)?.label;
  if (tamano) partes.push(tamano);
  if (filtros.domicilio) partes.push(domicilioLabel(filtros.domicilio) ?? filtros.domicilio);
  if (filtros.zona) partes.push(zonaLabel(filtros.zona) ?? filtros.zona);
  if (filtros.precio_min) partes.push(`Precio mín. $ ${formatoPrecio.format(Number(filtros.precio_min))}`);
  if (filtros.precio_max) partes.push(`Precio máx. $ ${formatoPrecio.format(Number(filtros.precio_max))}`);
  if (esVerdadero(filtros.incluir_impresos)) partes.push('Incluye ya impresos');
  return partes.length ? partes.join(' · ') : 'Sin filtros';
}

/** The users seen so far, by name: picking one keeps the others on offer. */
function sumarUsuarios(previos, impresiones) {
  const porId = new Map(previos.map((u) => [u.id, u]));
  impresiones.forEach((i) => {
    if (i.usuario?.id != null) porId.set(i.usuario.id, i.usuario);
  });
  return [...porId.values()].sort((a, b) => String(a.nombre).localeCompare(String(b.nombre), 'es'));
}

function Detalle({ detalle, onVolver }) {
  const { impresion, cargando, error } = detalle;
  return (
    <div className={styles.detalle}>
      <button type="button" className={styles.boton} onClick={onVolver}>
        <ArrowLeft size={14} aria-hidden="true" /> Volver al historial
      </button>
      {cargando && <p className={styles.vacio}>Cargando…</p>}
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      {impresion && (
        <>
          <p className={styles.resumen}>
            {fechaHora(impresion.created_at)} · {impresion.usuario?.nombre ?? 'Sin usuario'} · {MODOS[impresion.modo] ?? impresion.modo}{' '}
            · {TIPOS[impresion.tipo] ?? impresion.tipo}
            {impresion.reimpresion ? ' · Reimpresión' : ''} · {resumenFiltros(impresion.filtros)}
          </p>
          <div className={styles.scroll}>
            <table className={styles.tabla} aria-label="Etiquetas de la impresión">
              <thead>
                <tr>
                  <th scope="col">Envío</th>
                  <th scope="col">Estado</th>
                  <th scope="col">Reimpresión</th>
                </tr>
              </thead>
              <tbody>
                {(impresion.envios ?? []).map((e) => (
                  <tr key={e.shipment_id}>
                    <td className={styles.numero}>{e.shipment_id}</td>
                    <td>
                      <span className={e.impreso ? styles.impresa : styles.noImpresa}>
                        {e.impreso ? 'Impresa' : 'No impresa'}
                      </span>
                    </td>
                    <td>{siNo(e.reimpresion)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}

export default function HistorialImpresiones({ onClose }) {
  const [desde, setDesde] = useState(() => diaLocal(-6));
  const [hasta, setHasta] = useState(() => diaLocal());
  const [usuarioId, setUsuarioId] = useState('');
  const [usuarios, setUsuarios] = useState([]);
  const [impresiones, setImpresiones] = useState([]);
  const [cargando, setCargando] = useState(true);
  const [error, setError] = useState(null);
  const [detalle, setDetalle] = useState(null);

  useEffect(() => {
    let vigente = true;
    const params = { limit: LIMITE };
    if (desde) params.desde = desde;
    if (hasta) params.hasta = hasta;
    if (usuarioId) params.usuario_id = Number(usuarioId);
    setCargando(true);
    setError(null);
    api
      .get(URL_HISTORIAL, { params })
      .then(({ data }) => {
        if (!vigente) return;
        const lista = Array.isArray(data) ? data : [];
        setImpresiones(lista);
        setUsuarios((prev) => sumarUsuarios(prev, lista));
      })
      .catch(() => {
        if (vigente) setError('No se pudo cargar el historial');
      })
      .finally(() => {
        if (vigente) setCargando(false);
      });
    return () => {
      vigente = false;
    };
  }, [desde, hasta, usuarioId]);

  const abrir = async (id) => {
    setDetalle({ id, cargando: true });
    try {
      const { data } = await api.get(`${URL_HISTORIAL}/${id}`);
      setDetalle((prev) => (prev?.id === id ? { id, impresion: data } : prev));
    } catch {
      setDetalle((prev) => (prev?.id === id ? { id, error: 'No se pudo abrir la impresión' } : prev));
    }
  };

  return (
    <ModalTesla isOpen onClose={onClose} title="Historial de impresiones" size="xl" closeOnOverlay={false}>
      {detalle ? (
        <Detalle detalle={detalle} onVolver={() => setDetalle(null)} />
      ) : (
        <div className={styles.historial}>
          <div className={styles.filtros}>
            <label className={styles.campo}>
              Usuario
              <select className={styles.select} value={usuarioId} onChange={(e) => setUsuarioId(e.target.value)}>
                <option value="">Todos los usuarios</option>
                {usuarios.map((u) => (
                  <option key={u.id} value={String(u.id)}>
                    {u.nombre}
                  </option>
                ))}
              </select>
            </label>
            <label className={styles.campo}>
              Desde
              <input
                type="date"
                className={styles.fecha}
                value={desde}
                max={hasta || undefined}
                onChange={(e) => setDesde(e.target.value)}
              />
            </label>
            <label className={styles.campo}>
              Hasta
              <input
                type="date"
                className={styles.fecha}
                value={hasta}
                min={desde || undefined}
                onChange={(e) => setHasta(e.target.value)}
              />
            </label>
          </div>
          {error && (
            <p className={styles.error} role="alert">
              {error}
            </p>
          )}
          {!error && !cargando && impresiones.length === 0 && (
            <p className={styles.vacio}>No hay impresiones en esas fechas.</p>
          )}
          {impresiones.length > 0 && (
            <div className={styles.scroll}>
              <table className={styles.tabla} aria-label="Impresiones">
                <thead>
                  <tr>
                    <th scope="col">Fecha y hora</th>
                    <th scope="col">Usuario</th>
                    <th scope="col">Modo</th>
                    <th scope="col">Tipo</th>
                    <th scope="col">Reimpresión</th>
                    <th scope="col">Filtros y preset</th>
                    <th scope="col" className={styles.numero}>
                      Etiquetas
                    </th>
                    <th scope="col">
                      <span className={styles.oculto}>Acciones</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {impresiones.map((i) => (
                    <tr key={i.id}>
                      <td className={styles.nowrap}>{fechaHora(i.created_at)}</td>
                      <td>{i.usuario?.nombre ?? 'Sin usuario'}</td>
                      <td>{MODOS[i.modo] ?? i.modo}</td>
                      <td>{TIPOS[i.tipo] ?? i.tipo}</td>
                      <td>
                        <span className={i.reimpresion ? styles.reimpresion : undefined}>{siNo(i.reimpresion)}</span>
                      </td>
                      <td className={styles.filtrosCelda}>{resumenFiltros(i.filtros)}</td>
                      <td className={styles.numero}>{i.cantidad}</td>
                      <td>
                        <button
                          type="button"
                          className={styles.boton}
                          onClick={() => abrir(i.id)}
                          aria-label={`Ver etiquetas de la impresión ${i.id}`}
                        >
                          <Eye size={14} aria-hidden="true" /> Ver
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {impresiones.length >= LIMITE && (
            <p className={styles.vacio}>Se muestran las últimas {LIMITE}: acotá las fechas o el usuario para ver otras.</p>
          )}
        </div>
      )}
    </ModalTesla>
  );
}
