import { useEffect, useId, useState } from 'react';
import api from '../services/api';
import { usePermisos } from '../contexts/PermisosContext';
import { useDebounce } from '../hooks/useDebounce';
import styles from './WhatsappNumeros.module.css';

const TABS = [
  { key: 'pendiente', label: 'Pendientes' },
  { key: 'prospecto', label: 'Prospectos' },
  { key: 'no_cliente', label: 'Descartados' },
  { key: 'interno', label: 'Internos' },
];
const POR_PAGINA = 50;
// The API's error envelope is `{error: {code, message}}` (app/core/exceptions.py).
const motivo = (error) => {
  const data = error?.response?.data;
  return data?.error?.message || data?.detail || 'No se pudo guardar. Probá de nuevo.';
};
const FECHA = new Intl.DateTimeFormat('es-AR', { dateStyle: 'short', timeStyle: 'short', timeZone: 'America/Argentina/Buenos_Aires' });
const fecha = (iso) => (iso ? FECHA.format(new Date(iso)) : '—');
const nombreCliente = (c) => `${c.cust_id} ${c.cust_name ?? ''}`.trim();

/**
 * The customer search of one number (`GET /whatsapp/clientes`, gated by `whatsapp.vincular`; same search as the
 * Clientes list: DNI, CUIT, name, address, code).
 */
function BuscarCliente({ onElegir, ocupado }) {
  const [q, setQ] = useState('');
  const buscado = useDebounce(q.trim(), 300);
  const [clientes, setClientes] = useState(null);

  useEffect(() => {
    if (buscado.length < 2) {
      setClientes(null);
      return undefined;
    }
    let vigente = true;
    api
      .get('/whatsapp/clientes', { params: { q: buscado, limit: 10 } })
      .then(({ data }) => vigente && setClientes(data))
      .catch(() => vigente && setClientes([]));
    return () => {
      vigente = false;
    };
  }, [buscado]);

  return (
    <div className={styles.buscar}>
      <input
        type="search"
        aria-label="Buscar cliente por DNI, CUIT, nombre, dirección o código"
        className={styles.control}
        placeholder="DNI, CUIT, nombre, dirección o código"
        value={q}
        maxLength={100}
        onChange={(e) => setQ(e.target.value)}
      />
      {clientes && clientes.length === 0 && <p className={styles.vacio}>Ningún cliente coincide</p>}
      {clientes && clientes.length > 0 && (
        <ul className={styles.clientes} aria-label="Clientes encontrados">
          {clientes.map((c) => (
            <li key={c.cust_id}>
              <span className={styles.cliente}>
                <strong>{nombreCliente(c)}</strong>
                <span className={styles.secundario}>{[c.cust_taxnumber, c.cust_address, c.cust_city].filter(Boolean).join(' · ')}</span>
              </span>
              <button
                type="button"
                className="btn-tesla outline-subtle-primary sm"
                aria-label={`Elegir ${nombreCliente(c)}`}
                disabled={ocupado}
                onClick={() => onElegir(c)}
              >
                Elegir
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** The internal numbers list (our staff and areas), edited with `whatsapp.config`. */
function ListaInternos({ guardar, version, ocupado }) {
  const [internos, setInternos] = useState(null);
  const [etiquetas, setEtiquetas] = useState({});
  const [telefono, setTelefono] = useState('');
  const [etiqueta, setEtiqueta] = useState('');

  useEffect(() => {
    let vigente = true;
    api
      .get('/whatsapp/internos')
      .then(({ data }) => {
        if (!vigente) return;
        setInternos(data);
        setEtiquetas(Object.fromEntries(data.map((i) => [i.id, i.etiqueta])));
      })
      .catch(() => vigente && setInternos([]));
    return () => {
      vigente = false;
    };
  }, [version]);

  const agregar = async (event) => {
    event.preventDefault();
    const ok = await guardar(() => api.post('/whatsapp/internos', { telefono: telefono.trim(), etiqueta: etiqueta.trim() }), 'Número interno agregado');
    if (ok) {
      setTelefono('');
      setEtiqueta('');
    }
  };

  return (
    <section className={styles.internos} aria-labelledby="internos-titulo">
      <h2 id="internos-titulo">Lista de números internos</h2>
      <p className={styles.secundario}>Sus chats no se vinculan a clientes ni cuentan en las métricas de clientes.</p>
      {internos && internos.length > 0 && (
        <table className={styles.tabla} aria-label="Lista de números internos">
          <thead>
            <tr>
              <th scope="col">Teléfono</th>
              <th scope="col">Etiqueta</th>
              <th scope="col">
                <span className={styles.oculto}>Acciones</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {internos.map((i) => (
              <tr key={i.id}>
                <td>{i.telefono}</td>
                <td>
                  <input
                    aria-label={`Etiqueta de ${i.telefono}`}
                    className={styles.control}
                    value={etiquetas[i.id] ?? ''}
                    maxLength={100}
                    onChange={(e) => setEtiquetas((actual) => ({ ...actual, [i.id]: e.target.value }))}
                  />
                </td>
                <td className={styles.acciones}>
                  <button
                    type="button"
                    className="btn-tesla outline-subtle-primary sm"
                    aria-label={`Guardar ${i.telefono}`}
                    disabled={ocupado || !etiquetas[i.id]?.trim() || etiquetas[i.id].trim() === i.etiqueta}
                    onClick={() => guardar(() => api.patch(`/whatsapp/internos/${i.id}`, { etiqueta: etiquetas[i.id].trim() }), 'Etiqueta guardada')}
                  >
                    Guardar
                  </button>
                  <button
                    type="button"
                    className="btn-tesla outline-subtle-danger sm"
                    aria-label={`Quitar ${i.telefono}`}
                    disabled={ocupado}
                    onClick={() => guardar(() => api.delete(`/whatsapp/internos/${i.id}`), 'Número interno quitado')}
                  >
                    Quitar
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <form className={styles.agregar} onSubmit={agregar}>
        <input
          type="text"
          aria-label="Teléfono interno"
          className={styles.control}
          placeholder="11 2345-6789"
          value={telefono}
          maxLength={40}
          onChange={(e) => setTelefono(e.target.value)}
        />
        <input
          type="text"
          aria-label="Etiqueta"
          className={styles.control}
          placeholder="Persona o área"
          value={etiqueta}
          maxLength={100}
          onChange={(e) => setEtiqueta(e.target.value)}
        />
        <button type="submit" className="btn-tesla outline-subtle-primary sm" aria-label="Agregar interno" disabled={ocupado || !telefono.trim() || !etiqueta.trim()}>
          Agregar
        </button>
      </form>
    </section>
  );
}

/**
 * "Números para vincular" (WAHA stage 1 PR3, linker B; owner L13, L15, L17-L19). The WhatsApp chat numbers not linked
 * to a customer, one tab per state: Pendientes (with "Volvió a escribir" when a discarded chat wrote again),
 * Prospectos, Descartados and Internos (our own numbers plus the "¿interno?" name suggestions). Each number is linked
 * by finding the customer through any field, or marked prospect / discarded / pending (`whatsapp.vincular`). The
 * internal list is edited in the Internos tab (`whatsapp.config`). Every change is audited by the backend.
 */
export default function WhatsappNumeros() {
  const { tienePermiso } = usePermisos();
  const puedeConfigurar = tienePermiso('whatsapp.config');
  const puedeVincular = tienePermiso('whatsapp.vincular');
  // With whatsapp.config alone only the Internos tab is reachable (the backend answers only that one).
  const tabs = puedeVincular ? TABS : TABS.filter((t) => t.key === 'interno');
  const baseId = useId();
  const [tab, setTab] = useState(tabs[0].key);
  const [q, setQ] = useState('');
  const buscado = useDebounce(q.trim(), 300);
  const [offset, setOffset] = useState(0);
  const [datos, setDatos] = useState(null);
  const [cargando, setCargando] = useState(true);
  const [abierto, setAbierto] = useState(null);
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState(null);
  const [aviso, setAviso] = useState(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let vigente = true;
    setCargando(true);
    api
      .get('/whatsapp/numeros-para-vincular', { params: { estado: tab, q: buscado || undefined, limit: POR_PAGINA, offset } })
      .then(({ data }) => {
        if (!vigente) return;
        setDatos(data);
        setError(null);
      })
      .catch((e) => vigente && setError(motivo(e)))
      .finally(() => vigente && setCargando(false));
    return () => {
      vigente = false;
    };
  }, [tab, buscado, offset, version]);

  const elegirTab = (key) => {
    setTab(key);
    setOffset(0);
    setAbierto(null);
  };
  const flechasTabs = (event) => {
    const paso = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    if (!paso) return;
    const i = tabs.findIndex((t) => t.key === tab);
    elegirTab(tabs[(i + paso + tabs.length) % tabs.length].key);
  };

  const guardar = async (pedido, mensaje) => {
    setGuardando(true);
    setError(null);
    setAviso(null);
    try {
      await pedido();
      setAviso(mensaje);
      setAbierto(null);
      setVersion((v) => v + 1);
      return true;
    } catch (e) {
      setError(motivo(e));
      return false;
    } finally {
      setGuardando(false);
    }
  };
  const estado = (n, nuevo, mensaje) => guardar(() => api.put(`/whatsapp/chats/${n.chat_id}/estado`, { estado: nuevo }), mensaje);
  const vincular = (n, cliente) =>
    guardar(() => api.post(`/whatsapp/chats/${n.chat_id}/vincular`, { cust_id: cliente.cust_id }), `+${n.telefono} vinculado a ${nombreCliente(cliente)}`);
  const marcarInterno = (n) => guardar(() => api.post(`/whatsapp/chats/${n.chat_id}/interno`, {}), `+${n.telefono} marcado como interno`);

  const acciones = (n) => {
    const tel = `+${n.telefono}`;
    const boton = (texto, onClick, variante = 'primary') => (
      <button
        key={texto}
        type="button"
        className={`btn-tesla outline-subtle-${variante} sm`}
        aria-label={`${texto} ${tel}`}
        disabled={guardando}
        onClick={onClick}
      >
        {texto}
      </button>
    );
    const out = [];
    if (n.estado === 'interno') return out;
    if (!puedeVincular) return puedeConfigurar && n.sugerido_interno ? [boton('Marcar como interno', () => marcarInterno(n))] : out;
    if (n.estado !== 'no_cliente') out.push(boton('Vincular', () => setAbierto(abierto === n.chat_id ? null : n.chat_id)));
    if (n.estado === 'pendiente') out.push(boton('Prospecto', () => estado(n, 'prospecto', `${tel} marcado como prospecto`)));
    if (n.estado !== 'no_cliente') out.push(boton('Descartar', () => estado(n, 'no_cliente', `${tel} descartado`), 'danger'));
    if (n.estado !== 'pendiente') out.push(boton('A pendientes', () => estado(n, 'pendiente', `${tel} volvió a pendientes`)));
    if (puedeConfigurar && (tab === 'interno' ? n.sugerido_interno : true)) out.push(boton('Marcar como interno', () => marcarInterno(n)));
    return out;
  };

  const conteos = datos?.conteos ?? {};
  const items = datos?.items ?? [];
  const total = datos?.total ?? 0;

  return (
    <div className={styles.pagina}>
      <header className={styles.encabezado}>
        <h1>Números para vincular</h1>
        <p className={styles.secundario}>
          Chats de WhatsApp sin cliente. Buscá el cliente por DNI, CUIT, nombre, dirección o código y vinculalo; al vincular, el
          teléfono queda como contacto del cliente en Pricing.
        </p>
      </header>

      <div className={styles.barra}>
        <div role="tablist" aria-label="Estado del chat" className={styles.tablist} onKeyDown={flechasTabs}>
          {tabs.map((t) => (
            <button
              key={t.key}
              id={`${baseId}-${t.key}`}
              type="button"
              role="tab"
              aria-selected={tab === t.key}
              aria-controls={`${baseId}-panel`}
              tabIndex={tab === t.key ? 0 : -1}
              className={tab === t.key ? `${styles.tab} ${styles.tabOn}` : styles.tab}
              onClick={() => elegirTab(t.key)}
            >
              {t.label}
              <span className={styles.tabCount}>{conteos[t.key] ?? 0}</span>
            </button>
          ))}
        </div>
        <input
          type="search"
          aria-label="Buscar número o nombre de WhatsApp"
          className={styles.control}
          placeholder="Número o nombre de WhatsApp"
          value={q}
          maxLength={100}
          onChange={(e) => {
            setQ(e.target.value);
            setOffset(0);
          }}
        />
      </div>

      {aviso && (
        <p role="status" className={styles.aviso}>
          {aviso}
        </p>
      )}
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}

      <div id={`${baseId}-panel`} role="tabpanel" aria-labelledby={`${baseId}-${tab}`}>
        {!datos && cargando && <p className={styles.vacio}>Cargando…</p>}
        {datos && items.length === 0 && <p className={styles.vacio}>No hay números en esta pestaña</p>}
        {items.length > 0 && (
          <div className={styles.scroll}>
            <table className={styles.tabla} aria-label="Números">
              <thead>
                <tr>
                  <th scope="col">Número</th>
                  <th scope="col">Nombre en WhatsApp</th>
                  <th scope="col">Teléfono</th>
                  <th scope="col">Último mensaje</th>
                  <th scope="col">Detalle</th>
                  <th scope="col">
                    <span className={styles.oculto}>Acciones</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {items.map((n) => (
                  <FilaNumero
                    key={n.chat_id}
                    numero={n}
                    acciones={acciones(n)}
                    abierto={abierto === n.chat_id}
                    onElegir={(c) => vincular(n, c)}
                    ocupado={guardando}
                  />
                ))}
              </tbody>
            </table>
          </div>
        )}
        {total > POR_PAGINA && (
          <div className={styles.paginas}>
            <button type="button" className="btn-tesla outline-subtle-primary sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - POR_PAGINA))}>
              Anteriores
            </button>
            <span className={styles.secundario}>{`${offset + 1}–${Math.min(offset + POR_PAGINA, total)} de ${total}`}</span>
            <button
              type="button"
              className="btn-tesla outline-subtle-primary sm"
              disabled={offset + POR_PAGINA >= total}
              onClick={() => setOffset(offset + POR_PAGINA)}
            >
              Siguientes
            </button>
          </div>
        )}
      </div>

      {tab === 'interno' && puedeConfigurar && <ListaInternos guardar={guardar} version={version} ocupado={guardando} />}
    </div>
  );
}

function FilaNumero({ numero: n, acciones, abierto, onElegir, ocupado }) {
  return (
    <>
      <tr>
        <td className={styles.nowrap}>{`+${n.telefono}`}</td>
        <td>{n.nombre ?? '—'}</td>
        <td>{n.telefono_whatsapp}</td>
        <td className={styles.nowrap}>{fecha(n.ultimo_mensaje)}</td>
        <td>
          {n.volvio_a_escribir && <span className={styles.marca}>Volvió a escribir</span>}
          {n.interno && <span className={styles.etiqueta}>{n.interno}</span>}
          {n.sugerido_interno && <span className={styles.marca}>¿Interno?</span>}
          {n.nota && <span className={styles.secundario}>{n.nota}</span>}
        </td>
        <td className={styles.acciones}>{acciones}</td>
      </tr>
      {abierto && (
        <tr className={styles.abierta}>
          <td colSpan={6}>
            <BuscarCliente onElegir={onElegir} ocupado={ocupado} />
          </td>
        </tr>
      )}
    </>
  );
}
