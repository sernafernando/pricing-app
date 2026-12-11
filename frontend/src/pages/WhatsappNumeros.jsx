import { useEffect, useId, useState } from 'react';
import { Building2, Check, Link2, Reply, RotateCw, Search, TriangleAlert, Undo2, X } from 'lucide-react';
import api from '../services/api';
import { usePermisos } from '../contexts/PermisosContext';
import { useDebounce } from '../hooks/useDebounce';
import useIsPhone from '../hooks/useIsPhone';
import BuscarCliente from '../components/whatsappNumeros/BuscarCliente';
import Lineas from '../components/whatsappNumeros/Lineas';
import { nombreCliente } from '../components/whatsappNumeros/nombreCliente';
import PhoneSheet from '../components/publicacionesMl/mobile/PhoneSheet';
import styles from './WhatsappNumeros.module.css';

const TABS = [
  { key: 'pendiente', label: 'Pendientes' },
  { key: 'prospecto', label: 'Prospectos' },
  { key: 'no_cliente', label: 'Descartados' },
  { key: 'interno', label: 'Internos' },
];
const TAB_LINEAS = { key: 'lineas', label: 'Líneas' };
// One line under the list of these tabs (artboard 03).
const NOTAS = {
  prospecto: 'Prospectos: todavía no compran. Cuando se dé de alta el cliente, vinculalo desde acá.',
  no_cliente: 'Si un descartado vuelve a escribir, aparece otra vez en Pendientes con “Volvió a escribir”.',
};
const POR_PAGINA = 50;
// The API's error envelope is `{error: {code, message}}` (app/core/exceptions.py).
const motivo = (error) => {
  const data = error?.response?.data;
  return data?.error?.message || data?.detail || 'No se pudo guardar. Probá de nuevo.';
};
const FECHA = new Intl.DateTimeFormat('es-AR', { dateStyle: 'short', timeStyle: 'short', timeZone: 'America/Argentina/Buenos_Aires' });
const fecha = (iso) => (iso ? FECHA.format(new Date(iso)) : '—');
const tel = (n) => `+${n.telefono}`;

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
    <section className={styles.mitad} aria-labelledby="internos-titulo">
      <h2 id="internos-titulo">Lista de números internos</h2>
      <p className={styles.bajada}>Personas y áreas propias. Se edita con el permiso whatsapp.config.</p>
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
                <td className={styles.mono}>{i.telefono}</td>
                <td>
                  <input
                    aria-label={`Etiqueta de ${i.telefono}`}
                    className={styles.control}
                    value={etiquetas[i.id] ?? ''}
                    maxLength={100}
                    onChange={(e) => setEtiquetas((actual) => ({ ...actual, [i.id]: e.target.value }))}
                  />
                </td>
                <td>
                  <div className={styles.acciones}>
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
                  </div>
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
      <p className={styles.bajada}>Escribí el número con su característica: 11 2345-6789 o +54 9 11 2345-6789.</p>
    </section>
  );
}

/** The WhatsApp name, or "Sin nombre" with why when the contact saved none. */
function Nombre({ numero: n }) {
  if (n.nombre) return <span className={styles.nombre}>{n.nombre}</span>;
  return (
    <span className={styles.nombre}>
      Sin nombre
      <small>No guardó nombre en WhatsApp</small>
    </span>
  );
}

/** The state chips of a number: wrote again after being discarded, its internal label, or the "¿interno?" hint. */
function Chips({ numero: n }) {
  return (
    <>
      {n.volvio_a_escribir && (
        <span className={`${styles.chip} ${styles.chipVolvio}`}>
          <Reply size={12} aria-hidden="true" />
          Volvió a escribir
        </span>
      )}
      {n.interno && (
        <span className={`${styles.chip} ${styles.chipInterno}`}>
          <Building2 size={12} aria-hidden="true" />
          {n.interno}
        </span>
      )}
      {n.sugerido_interno && <span className={`${styles.chip} ${styles.chipSugerido}`}>¿Interno?</span>}
      {n.nota && <span className={styles.secundario}>{n.nota}</span>}
    </>
  );
}

/**
 * "Números para vincular" (WAHA stage 1 PR3, linker B; owner L13, L15, L17-L19; layout of artboards 03 and 04,
 * waha-bandeja-plan A). The WhatsApp chat numbers not linked to a customer, one tab per state: Pendientes (with
 * "Volvió a escribir" when a discarded chat wrote again), Prospectos, Descartados and Internos (our own numbers plus the
 * "¿interno?" name suggestions, beside the internal list editor). Each number is linked by finding the customer
 * through any field, or marked prospect / discarded / pending (`whatsapp.vincular`); a link can be undone from the
 * toast. The internal list is edited in the Internos tab (`whatsapp.config`). Every change is audited by the backend.
 * On the phone: one card per number and the linker in a bottom sheet.
 */
export default function WhatsappNumeros() {
  const { tienePermiso } = usePermisos();
  const puedeConfigurar = tienePermiso('whatsapp.config');
  const puedeVincular = tienePermiso('whatsapp.vincular');
  const esTelefono = useIsPhone();
  // With whatsapp.config alone only the Internos tab is reachable (the backend answers only that one). Líneas (owner
  // and familiar numbers of each line, familiar plan F4) is whatsapp.config only.
  const tabs = [...(puedeVincular ? TABS : TABS.filter((t) => t.key === 'interno')), ...(puedeConfigurar ? [TAB_LINEAS] : [])];
  const baseId = useId();
  const [tab, setTab] = useState(tabs[0].key);
  const enLineas = tab === TAB_LINEAS.key;
  const [q, setQ] = useState('');
  const buscado = useDebounce(q.trim(), 300);
  const [offset, setOffset] = useState(0);
  const [datos, setDatos] = useState(null);
  const [cargando, setCargando] = useState(true);
  const [abierto, setAbierto] = useState(null);
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState(null);
  // {mensaje, deshacer?}: the toast of the last change; a link carries how to undo it.
  const [aviso, setAviso] = useState(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    // Líneas reads its own data; the chat tabs keep their last counts.
    if (tab === TAB_LINEAS.key) return undefined;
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
    const siguiente = tabs[(i + paso + tabs.length) % tabs.length].key;
    elegirTab(siguiente);
    document.getElementById(`${baseId}-${siguiente}`)?.focus();
  };

  const guardar = async (pedido, nuevoAviso) => {
    setGuardando(true);
    setError(null);
    setAviso(null);
    try {
      const respuesta = await pedido();
      // A function builds the toast from the answer (e.g. the counts of a familiar pre-load).
      const texto = typeof nuevoAviso === 'function' ? nuevoAviso(respuesta) : nuevoAviso;
      setAviso(typeof texto === 'string' ? { mensaje: texto } : texto);
      setAbierto(null);
      setVersion((v) => v + 1);
      return true;
    } catch (e) {
      // `silencioso`: the caller already answered it (e.g. a confirm before activating a line without familiars).
      if (!e?.silencioso) setError(motivo(e));
      return false;
    } finally {
      setGuardando(false);
    }
  };
  const estado = (n, nuevo, mensaje) => guardar(() => api.put(`/whatsapp/chats/${n.chat_id}/estado`, { estado: nuevo }), mensaje);
  // Back to the tab it was in before the link, with its note (linking clears it).
  const volver = (n, anterior) => api.put(`/whatsapp/chats/${n.chat_id}/estado`, { estado: anterior, nota: n.nota ?? null });
  // Undo a link: unlinking leaves the chat pending and removes the phone this link added to the customer (backend),
  // so a prospect or discarded one then goes back to its tab. When that last step fails the chat is already unlinked:
  // the toast says where it stayed, offers Reintentar (only the step that failed) and the list reloads.
  const deshacer = async (n, anterior) => {
    const hecho = `${tel(n)} ya no está vinculado`;
    let fallo = null;
    const ok = await guardar(async () => {
      await api.delete(`/whatsapp/chats/${n.chat_id}/vinculo`, { params: { quitar_contacto: true } });
      if (anterior === 'pendiente') return;
      try {
        await volver(n, anterior);
      } catch (e) {
        fallo = motivo(e);
        throw e;
      }
    }, hecho);
    if (!ok && fallo) {
      // Already unlinked. The reason goes in the toast: the reload below clears the error line.
      setError(null);
      setAviso({
        mensaje: `${hecho}, pero quedó en Pendientes: ${fallo}`,
        reintentar: () => guardar(() => volver(n, anterior), hecho),
      });
      setVersion((v) => v + 1);
    }
    return ok;
  };
  const vincular = (n, cliente) =>
    guardar(() => api.post(`/whatsapp/chats/${n.chat_id}/vincular`, { cust_id: cliente.cust_id }), {
      mensaje: esTelefono ? (
        <>
          Vinculado a <strong>{nombreCliente(cliente)}</strong>
        </>
      ) : (
        <>
          <span className={styles.mono}>{tel(n)}</span> vinculado a <strong>{nombreCliente(cliente)}</strong>. El número quedó guardado como
          teléfono del cliente.
        </>
      ),
      deshacer: () => deshacer(n, n.estado),
    });
  const marcarInterno = (n) => guardar(() => api.post(`/whatsapp/chats/${n.chat_id}/interno`, {}), `${tel(n)} marcado como interno`);

  const acciones = (n) => {
    const boton = (texto, onClick, clase = 'ghost') => (
      <button key={texto} type="button" className={`btn-tesla ${clase} sm`} aria-label={`${texto} ${tel(n)}`} disabled={guardando} onClick={onClick}>
        {texto}
      </button>
    );
    const abiertoAca = abierto === n.chat_id;
    const vincularBoton = (
      <button
        key="Vincular"
        type="button"
        className={`btn-tesla ${abiertoAca ? 'primary' : 'outline-subtle-primary'} sm`}
        aria-label={`Vincular ${tel(n)}`}
        aria-expanded={abiertoAca}
        disabled={guardando}
        onClick={() => setAbierto(abiertoAca ? null : n.chat_id)}
      >
        <Link2 size={14} aria-hidden="true" />
        Vincular
      </button>
    );
    const marcar = (clase) => boton('Marcar como interno', () => marcarInterno(n), clase);
    // Outside the Internos tab it is an icon (the artboard's row has room for three actions only).
    const marcarIcono = (
      <button
        key="Marcar como interno"
        type="button"
        className="btn-tesla ghost sm icon-only"
        aria-label={`Marcar como interno ${tel(n)}`}
        title="Marcar como interno"
        disabled={guardando}
        onClick={() => marcarInterno(n)}
      >
        <Building2 size={14} aria-hidden="true" />
      </button>
    );
    const descartar = boton('Descartar', () => estado(n, 'no_cliente', `${tel(n)} descartado`));
    const aPendientes = boton('A pendientes', () => estado(n, 'pendiente', `${tel(n)} volvió a pendientes`));
    if (n.estado === 'interno') return [];
    if (!puedeVincular) return puedeConfigurar && n.sugerido_interno ? [marcar('outline-subtle-primary')] : [];
    if (tab === 'interno') return puedeConfigurar && n.sugerido_interno ? [marcar('outline-subtle-primary')] : [];
    const out =
      n.estado === 'pendiente'
        ? [vincularBoton, boton('Prospecto', () => estado(n, 'prospecto', `${tel(n)} marcado como prospecto`)), descartar]
        : n.estado === 'prospecto'
          ? [vincularBoton, aPendientes, descartar]
          : [aPendientes, vincularBoton];
    if (puedeConfigurar) out.push(marcarIcono);
    return out;
  };

  const conteos = datos?.conteos ?? {};
  const items = datos?.items ?? [];
  const total = datos?.total ?? 0;
  const conEstado = tab === 'pendiente';
  const numeroAbierto = esTelefono ? items.find((n) => n.chat_id === abierto) : null;

  const lista = esTelefono ? (
    <ul className={styles.tarjetas} aria-label="Números">
      {items.map((n) => (
        <li key={n.chat_id} className={styles.tarjeta}>
          <Nombre numero={n} />
          <span className={styles.mono}>{tel(n)}</span>
          <span className={styles.meta}>
            {n.telefono_whatsapp} · <span className={styles.mono}>{fecha(n.ultimo_mensaje)}</span>
            <Chips numero={n} />
          </span>
          <div className={styles.accionesTarjeta}>{acciones(n)}</div>
        </li>
      ))}
    </ul>
  ) : (
    <div className={styles.scroll}>
      <table className={styles.tabla} aria-label={tab === 'interno' ? 'Chats internos' : 'Números'}>
        <thead>
          <tr>
            <th scope="col">Número</th>
            <th scope="col">{tab === 'interno' ? 'Nombre' : 'Nombre en WhatsApp'}</th>
            {tab !== 'interno' && <th scope="col">Línea</th>}
            {tab !== 'interno' && <th scope="col">Último mensaje</th>}
            {(conEstado || tab === 'interno') && <th scope="col">Estado</th>}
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
              interno={tab === 'interno'}
              conEstado={conEstado || tab === 'interno'}
              acciones={acciones(n)}
              abierto={abierto === n.chat_id}
              onElegir={(c) => vincular(n, c)}
              ocupado={guardando}
            />
          ))}
        </tbody>
      </table>
    </div>
  );

  const pie = (
    <>
      {total > 0 && (
        <div className={styles.pie}>
          <span className={styles.crece}>{`${offset + 1}–${Math.min(offset + POR_PAGINA, total)} de ${total} · los más recientes primero`}</span>
          <button type="button" className="btn-tesla outline-subtle-primary sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - POR_PAGINA))}>
            Anteriores
          </button>
          <button type="button" className="btn-tesla outline-subtle-primary sm" disabled={offset + POR_PAGINA >= total} onClick={() => setOffset(offset + POR_PAGINA)}>
            Siguientes
          </button>
        </div>
      )}
      {NOTAS[tab] && <p className={styles.nota}>{NOTAS[tab]}</p>}
    </>
  );

  const contenido = (
    <>
      {!datos && cargando && <p className={styles.vacio}>Cargando…</p>}
      {datos && items.length === 0 && <p className={styles.vacio}>No hay números en esta pestaña</p>}
      {items.length > 0 && lista}
      {pie}
    </>
  );

  return (
    <div className={esTelefono ? `${styles.pagina} ${styles.telefono}` : styles.pagina}>
      <header className={styles.encabezado}>
        <div className={styles.crece}>
          <h1>Números para vincular</h1>
          <p className={styles.bajada}>
            {esTelefono
              ? 'Chats de WhatsApp sin cliente'
              : 'Chats de WhatsApp que todavía no tienen cliente. Buscá el cliente por cualquier dato y vinculalo; si no es cliente, marcalo como prospecto o descartalo.'}
          </p>
        </div>
        {!enLineas && (
        <div className={styles.buscador}>
          <Search size={16} aria-hidden="true" />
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
        )}
      </header>

      {aviso && (
        <div role="status" className={aviso.detalle?.length ? `${styles.aviso} ${styles.avisoAtencion}` : styles.aviso}>
          {!aviso.reintentar && (aviso.detalle?.length ? <TriangleAlert size={16} aria-hidden="true" /> : <Check size={16} aria-hidden="true" />)}
          <span className={styles.crece}>
            {aviso.mensaje}
            {aviso.detalle?.length > 0 && (
              <ul className={styles.avisoDetalle} aria-label={aviso.detalleTitulo}>
                {aviso.detalle.map((linea, i) => (
                  <li key={`${i}-${linea}`}>{linea}</li>
                ))}
              </ul>
            )}
          </span>
          {aviso.reintentar && (
            <button type="button" className="btn-tesla outline-subtle-primary sm" disabled={guardando} onClick={aviso.reintentar}>
              <RotateCw size={14} aria-hidden="true" />
              Reintentar
            </button>
          )}
          {aviso.deshacer && (
            <button type="button" className="btn-tesla outline-subtle-primary sm" disabled={guardando} onClick={aviso.deshacer}>
              <Undo2 size={14} aria-hidden="true" />
              Deshacer
            </button>
          )}
          <button type="button" className="btn-tesla ghost sm icon-only" aria-label="Cerrar aviso" onClick={() => setAviso(null)}>
            <X size={14} aria-hidden="true" />
          </button>
        </div>
      )}
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}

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
            className={styles.tab}
            onClick={() => elegirTab(t.key)}
          >
            {t.label}
            {t.key !== TAB_LINEAS.key && <span className={styles.tabCount}>{conteos[t.key] ?? 0}</span>}
          </button>
        ))}
      </div>

      <div id={`${baseId}-panel`} role="tabpanel" aria-labelledby={`${baseId}-${tab}`} className={styles.panel}>
        {enLineas ? (
          <Lineas guardar={guardar} version={version} ocupado={guardando} />
        ) : tab === 'interno' ? (
          <div className={puedeConfigurar ? styles.dividido : undefined}>
            <section className={styles.mitad} aria-labelledby={`${baseId}-chats-internos`}>
              <h2 id={`${baseId}-chats-internos`}>Chats internos y sugeridos</h2>
              <p className={styles.bajada}>
                Los marcados no se vinculan a clientes ni cuentan en métricas. “¿Interno?” = el nombre parece de alguien de la empresa.
              </p>
              {contenido}
            </section>
            {puedeConfigurar && <ListaInternos guardar={guardar} version={version} ocupado={guardando} />}
          </div>
        ) : (
          contenido
        )}
      </div>

      {numeroAbierto && (
        <PhoneSheet
          open
          title={`Vincular ${tel(numeroAbierto)}`}
          onClose={() => setAbierto(null)}
          footer={
            numeroAbierto.estado !== 'no_cliente' && (
              <div className={styles.pieHoja}>
                {numeroAbierto.estado === 'pendiente' && (
                  <button
                    type="button"
                    className="btn-tesla outline-subtle-primary"
                    disabled={guardando}
                    onClick={() => estado(numeroAbierto, 'prospecto', `${tel(numeroAbierto)} marcado como prospecto`)}
                  >
                    Es prospecto
                  </button>
                )}
                <button
                  type="button"
                  className="btn-tesla ghost"
                  disabled={guardando}
                  onClick={() => estado(numeroAbierto, 'no_cliente', `${tel(numeroAbierto)} descartado`)}
                >
                  Descartar
                </button>
              </div>
            )
          }
        >
          <p className={styles.bajada}>
            {[numeroAbierto.nombre ?? 'Sin nombre', numeroAbierto.telefono_whatsapp, fecha(numeroAbierto.ultimo_mensaje)].join(' · ')}
          </p>
          <BuscarCliente variante="hoja" telefono={tel(numeroAbierto)} onElegir={(c) => vincular(numeroAbierto, c)} ocupado={guardando} />
        </PhoneSheet>
      )}
    </div>
  );
}

function FilaNumero({ numero: n, interno, conEstado, acciones, abierto, onElegir, ocupado }) {
  const columnas = 3 + (interno ? 0 : 2) + (conEstado ? 1 : 0);
  return (
    <>
      <tr className={abierto ? styles.filaAbierta : undefined}>
        <td className={styles.mono}>{tel(n)}</td>
        <td>
          <Nombre numero={n} />
          {!conEstado && n.nota && <small className={styles.secundario}>{n.nota}</small>}
        </td>
        {!interno && <td>{n.telefono_whatsapp}</td>}
        {!interno && <td className={styles.mono}>{fecha(n.ultimo_mensaje)}</td>}
        {conEstado && (
          <td>
            <Chips numero={n} />
          </td>
        )}
        <td>
          <div className={styles.acciones}>{acciones}</div>
        </td>
      </tr>
      {abierto && (
        <tr className={styles.filaVinculador}>
          <td colSpan={columnas}>
            <BuscarCliente telefono={tel(n)} onElegir={onElegir} ocupado={ocupado} />
          </td>
        </tr>
      )}
    </>
  );
}
