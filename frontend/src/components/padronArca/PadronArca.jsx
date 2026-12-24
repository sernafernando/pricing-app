import { useCallback, useEffect, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { padronArcaAPI } from './padronArcaApi';
import PhoneTable from '../kit/PhoneTable';
import styles from './PadronArca.module.css';

const POR_PAGINA = 50;
const TIPO = { customer: 'Cliente', supplier: 'Proveedor' };

const formatEntero = (n) => Number(n ?? 0).toLocaleString('es-AR');
const formatFecha = (iso) =>
  iso ? new Date(iso).toLocaleString('es-AR', { dateStyle: 'short', timeStyle: 'short', hour12: false }) : '—';
const formatCuit = (cuit) => `${cuit.slice(0, 2)}-${cuit.slice(2, 10)}-${cuit.slice(10)}`;

/** The API's Spanish `detail`, or `alternativa` (a 422's detail is a list, a network error has none). */
const mensajeError = (err, alternativa) => {
  const detail = err?.response?.data?.detail;
  return typeof detail === 'string' && detail ? detail : alternativa;
};

const diasValidos = (valor) => /^\d+$/.test(valor) && Number(valor) >= 1 && Number(valor) <= 365;

function Ajustes({ estado, onGuardado }) {
  const { config, can_manage: puedeGestionar, counts } = estado;
  const [vigencia, setVigencia] = useState(String(config.ttl_days));
  const [ventana, setVentana] = useState(String(config.active_days));
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState(null);

  const guardar = async (cambios) => {
    setGuardando(true);
    setError(null);
    try {
      const { data } = await padronArcaAPI.guardar({
        enabled: config.enabled,
        ttl_days: config.ttl_days,
        active_days: config.active_days,
        ...cambios,
      });
      onGuardado(data);
    } catch (err) {
      setError(mensajeError(err, 'No se pudo guardar.'));
    } finally {
      setGuardando(false);
    }
  };

  const plazosCambiados = Number(vigencia) !== config.ttl_days || Number(ventana) !== config.active_days;
  const plazosValidos = diasValidos(vigencia) && diasValidos(ventana);

  return (
    <section className={styles.card} aria-label="Consulta a ARCA">
      <div className={styles.encabezado}>
        <div className={styles.switchFila}>
          <button
            type="button"
            role="switch"
            aria-checked={config.enabled}
            aria-label="Consultar ARCA automáticamente"
            className={styles.switch}
            disabled={!puedeGestionar || guardando}
            onClick={() => guardar({ enabled: !config.enabled })}
          />
          <span>Consultar ARCA automáticamente: {config.enabled ? 'encendido' : 'apagado'}</span>
        </div>
        {config.updated_by && (
          <span className={styles.nota}>
            Último cambio: {config.updated_by}, {formatFecha(config.updated_at)}
          </span>
        )}
      </div>
      <p className={styles.nota}>
        Encendido, cada noche consulta en ARCA a los clientes y proveedores con movimiento, y también al abrir la ficha de
        un cliente con el dato vencido. Nunca cambia la condición de IVA guardada: las diferencias quedan en la lista de
        abajo.
      </p>
      <p className={styles.nota}>
        El plazo para volver a consultar también vale para la corrección de clientes de los pedidos de Tienda Nube, aunque
        esta consulta esté apagada.
      </p>
      <form
        className={styles.campos}
        onSubmit={(e) => {
          e.preventDefault();
          guardar({ ttl_days: Number(vigencia), active_days: Number(ventana) });
        }}
      >
        <label className={styles.campo}>
          <span>Volver a consultar cada (días)</span>
          <input
            className={styles.input}
            type="number"
            min="1"
            max="365"
            value={vigencia}
            disabled={!puedeGestionar}
            onChange={(e) => setVigencia(e.target.value)}
          />
        </label>
        <label className={styles.campo}>
          <span>Con movimiento en los últimos (días)</span>
          <input
            className={styles.input}
            type="number"
            min="1"
            max="365"
            value={ventana}
            disabled={!puedeGestionar}
            onChange={(e) => setVentana(e.target.value)}
          />
        </label>
        {puedeGestionar && (
          <button
            type="submit"
            className="btn-tesla outline sm"
            disabled={guardando || !plazosCambiados || !plazosValidos}
          >
            Guardar plazos
          </button>
        )}
      </form>
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      <div className={styles.conteos}>
        <span>
          CUIT con movimiento: <strong>{formatEntero(counts.active)}</strong>
        </span>
        <span>
          Al día: <strong>{formatEntero(counts.up_to_date)}</strong>
        </span>
        <span>
          ARCA no respondió: <strong>{formatEntero(counts.failed)}</strong>
        </span>
        <span>
          Última respuesta: <strong>{formatFecha(counts.last_checked_at)}</strong>
        </span>
      </div>
    </section>
  );
}

function Diferencias({ puedeGestionar, veClientes }) {
  const [filtros, setFiltros] = useState({ status: 'open', partner_type: '', page: 1 });
  const [lista, setLista] = useState(null);
  const [error, setError] = useState(null);
  const [marcando, setMarcando] = useState(null);
  const ultimoPedido = useRef(0);

  const cargar = useCallback(() => {
    const pedido = ++ultimoPedido.current;
    const { partner_type: tipo, ...resto } = filtros;
    padronArcaAPI
      .revisiones({ ...resto, page_size: POR_PAGINA, ...(tipo && { partner_type: tipo }) })
      .then(({ data }) => {
        // A slower answer to an older filter must not replace the current one.
        if (pedido !== ultimoPedido.current) return;
        setLista({ ...data, status: filtros.status });
        setError(null);
      })
      .catch((err) => {
        if (pedido === ultimoPedido.current) setError(mensajeError(err, 'No se pudieron cargar las diferencias.'));
      });
  }, [filtros]);

  useEffect(() => {
    cargar();
    return () => {
      ultimoPedido.current += 1;
    };
  }, [cargar]);

  const filtrar = (cambio) => setFiltros((prev) => ({ ...prev, page: 1, ...cambio }));

  const marcar = async (fila) => {
    setMarcando(fila.id);
    try {
      await padronArcaAPI.marcar(fila.id, fila.status === 'open' ? 'reviewed' : 'open').catch((err) => {
        // The job already took it out: the reload below removes it from the screen.
        if (err.response?.status !== 404) throw err;
      });
      // A new object reloads the list with the filters of now, which may have changed while this was saving. If they did
      // not and the last row of a page left the list, go back one page instead of showing an empty one.
      const paginaVacia = lista.items.length === 1 && filtros.page > 1;
      setFiltros((prev) => ({ ...prev, page: prev === filtros && paginaVacia ? prev.page - 1 : prev.page }));
    } catch (err) {
      setError(mensajeError(err, 'No se pudo marcar la diferencia.'));
    } finally {
      setMarcando(null);
    }
  };

  const paginas = lista ? Math.max(1, Math.ceil(lista.total / POR_PAGINA)) : 1;

  return (
    <section className={styles.card} aria-label="Diferencias con ARCA">
      <div className={styles.encabezado}>
        <h2 className={styles.titulo}>Diferencias con ARCA</h2>
        <div className={styles.filtros}>
          <select
            className={styles.select}
            aria-label="Estado"
            value={filtros.status}
            onChange={(e) => filtrar({ status: e.target.value })}
          >
            <option value="open">Pendientes</option>
            <option value="reviewed">Revisadas</option>
          </select>
          {veClientes && (
            <select
              className={styles.select}
              aria-label="Tipo"
              value={filtros.partner_type}
              onChange={(e) => filtrar({ partner_type: e.target.value })}
            >
              <option value="">Clientes y proveedores</option>
              <option value="customer">Clientes</option>
              <option value="supplier">Proveedores</option>
            </select>
          )}
        </div>
      </div>
      {!veClientes && <p className={styles.nota}>Ves solo proveedores: para ver clientes hace falta acceso a Clientes.</p>}
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      {!lista && !error && (
        <p className={styles.nota} role="status">
          Cargando diferencias…
        </p>
      )}
      {lista?.items.length === 0 && (
        <p className={styles.nota}>{lista.status === 'open' ? 'No hay diferencias pendientes.' : 'No hay diferencias revisadas.'}</p>
      )}
      {lista?.items.length > 0 && (
        <PhoneTable className={styles.tablaScroll} fixed={2}>
          <table className={styles.tabla} aria-label="Diferencias con ARCA">
            <thead>
              <tr>
                <th scope="col">Tipo</th>
                <th scope="col">Nombre</th>
                <th scope="col">CUIT</th>
                <th scope="col">Condición guardada</th>
                <th scope="col">Según ARCA</th>
                <th scope="col">Detectada</th>
                {lista.status === 'reviewed' && <th scope="col">Revisada por</th>}
                {puedeGestionar && <th scope="col">Acciones</th>}
              </tr>
            </thead>
            <tbody>
              {lista.items.map((fila) => (
                <tr key={fila.id}>
                  <td>{TIPO[fila.partner_type]}</td>
                  <td className={styles.nombre}>{fila.name ?? `#${fila.partner_id}`}</td>
                  <td className={styles.fijo}>{formatCuit(fila.cuit)}</td>
                  <td>{fila.stored_condition}</td>
                  <td>{fila.arca_condition}</td>
                  <td className={styles.fijo}>{formatFecha(fila.detected_at)}</td>
                  {lista.status === 'reviewed' && (
                    <td>
                      {fila.reviewed_by ?? '—'}, {formatFecha(fila.reviewed_at)}
                    </td>
                  )}
                  {puedeGestionar && (
                    <td>
                      <button
                        type="button"
                        className="btn-tesla outline sm"
                        disabled={marcando !== null}
                        onClick={() => marcar(fila)}
                      >
                        {fila.status === 'open' ? 'Marcar revisada' : 'Volver a pendientes'}
                      </button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </PhoneTable>
      )}
      {lista && paginas > 1 && (
        <div className={styles.paginas}>
          <button
            type="button"
            className="btn-tesla outline sm"
            aria-label="Página anterior"
            disabled={filtros.page <= 1}
            onClick={() => setFiltros((prev) => ({ ...prev, page: prev.page - 1 }))}
          >
            <ChevronLeft size={16} />
          </button>
          <span>
            Página {filtros.page} de {paginas} ({formatEntero(lista.total)})
          </span>
          <button
            type="button"
            className="btn-tesla outline sm"
            aria-label="Página siguiente"
            disabled={filtros.page >= paginas}
            onClick={() => setFiltros((prev) => ({ ...prev, page: prev.page + 1 }))}
          >
            <ChevronRight size={16} />
          </button>
        </div>
      )}
    </section>
  );
}

/**
 * Tab "Padrón ARCA" of Administración → Impuestos (padron-propio-arca; owner 23/12: "hay que hacer el padrón propio"):
 * the switch of the automatic ARCA refresh (OFF by default), its two periods, and the customers and suppliers whose
 * stored IVA condition differs from ARCA's. Nothing here changes a condition.
 */
export default function PadronArca() {
  const [estado, setEstado] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    let vigente = true;
    padronArcaAPI
      .estado()
      .then(({ data }) => vigente && setEstado(data))
      .catch((err) => vigente && setError(mensajeError(err, 'No se pudo cargar el padrón de ARCA.')));
    return () => {
      vigente = false;
    };
  }, []);

  if (error) {
    return (
      <p className={styles.error} role="alert">
        {error}
      </p>
    );
  }
  if (!estado) {
    return (
      <p className={styles.nota} role="status">
        Cargando el padrón de ARCA…
      </p>
    );
  }
  return (
    <div className={styles.panel}>
      <Ajustes estado={estado} onGuardado={(config) => setEstado((prev) => ({ ...prev, config }))} />
      <Diferencias puedeGestionar={estado.can_manage} veClientes={estado.can_see_customers} />
    </div>
  );
}
