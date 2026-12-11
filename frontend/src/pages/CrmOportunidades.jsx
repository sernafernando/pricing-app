import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { DndContext, KeyboardSensor, PointerSensor, useDroppable, useSensor, useSensors } from '@dnd-kit/core';
import { Plus } from 'lucide-react';
import api from '../services/api';
import { usePermisos } from '../contexts/PermisosContext';
import Tarjeta from '../components/crmOportunidades/Tarjeta';
import OportunidadModal from '../components/crmOportunidades/OportunidadModal';
import { motivo, pesos, sinDetalle } from '../components/crmOportunidades/formato';
import styles from '../components/crmOportunidades/Oportunidades.module.css';

const ZONA = 'America/Argentina/Buenos_Aires';
const hoyLocal = () => new Intl.DateTimeFormat('en-CA', { timeZone: ZONA }).format(new Date());

function Columna({ etapa, items, children }) {
  const { setNodeRef, isOver } = useDroppable({ id: `etapa-${etapa.id}`, disabled: !etapa.activa });
  const ponderado = items.reduce((suma, o) => suma + o.monto_ponderado, 0);
  const nombre = etapa.activa ? etapa.nombre : `${etapa.nombre} (inactiva)`;
  return (
    <section ref={setNodeRef} className={isOver ? `${styles.columna} ${styles.sobre}` : styles.columna} aria-label={`Etapa ${nombre}`}>
      <header className={styles.columnaCabecera}>
        <h2>{nombre}</h2>
        <span className={styles.nota}>
          {items.length} · {pesos(ponderado)} · {etapa.probabilidad}%
        </span>
      </header>
      <div className={styles.columnaCuerpo}>{children}</div>
    </section>
  );
}

/** The weighted amount of the open opportunities per seller, the pipeline sheet's per-seller total. */
function Totales({ items }) {
  const abiertas = items.filter((o) => o.estado === 'abierta');
  const porVendedor = new Map();
  for (const o of abiertas) {
    // By seller id: two sellers with the same name are two rows.
    const actual = porVendedor.get(o.usuario_id) ?? { nombre: o.vendedor ?? `Usuario ${o.usuario_id}`, cantidad: 0, ponderado: 0 };
    porVendedor.set(o.usuario_id, { ...actual, cantidad: actual.cantidad + 1, ponderado: actual.ponderado + o.monto_ponderado });
  }
  const filas = [...porVendedor.entries()].sort(([, a], [, b]) => a.nombre.localeCompare(b.nombre, 'es'));
  const total = abiertas.reduce((suma, o) => suma + o.monto_ponderado, 0);
  return (
    <table className={styles.totales} aria-label="Ponderado por vendedor">
      <thead>
        <tr>
          <th scope="col">Vendedor</th>
          <th scope="col">Abiertas</th>
          <th scope="col">Ponderado</th>
        </tr>
      </thead>
      <tbody>
        {filas.map(([id, t]) => (
          <tr key={id}>
            <td>{t.nombre}</td>
            <td>{t.cantidad}</td>
            <td>{pesos(t.ponderado)}</td>
          </tr>
        ))}
      </tbody>
      <tfoot>
        <tr>
          <th scope="row">Total</th>
          <td>{abiertas.length}</td>
          <td>{pesos(total)}</td>
        </tr>
      </tfoot>
    </table>
  );
}

/**
 * CRM → Oportunidades (D4b pipeline, the CRM_PIPELINE sheet): one column per stage in funnel order. A card is dragged
 * to another active stage (it takes that stage's default probability, as the server answers); its probability is
 * edited on the card. `crm.ver_equipo` sees every seller's and may show one; the rest see their own.
 */
export default function CrmOportunidades() {
  const { tienePermiso } = usePermisos();
  const equipo = tienePermiso('crm.ver_equipo');
  const [etapas, setEtapas] = useState(null);
  const [items, setItems] = useState(null);
  const [vendedor, setVendedor] = useState('');
  const [vendedores, setVendedores] = useState([]); // GET /crm/vendedores, only with crm.ver_equipo
  // `?cliente=<cust_id>`: the cliente ficha and the WhatsApp panel link here for one customer's opportunities.
  const [searchParams, setSearchParams] = useSearchParams();
  const clienteParam = searchParams.get('cliente');
  const cliente = clienteParam && /^\d+$/.test(clienteParam) ? Number(clienteParam) : null;
  const quitarCliente = () =>
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.delete('cliente');
        return next;
      },
      { replace: true },
    );
  const [error, setError] = useState(null);
  const [aviso, setAviso] = useState(null);
  const [ocupado, setOcupado] = useState(false);
  const [modal, setModal] = useState(null); // {oportunidad: null|row}
  const hoy = hoyLocal(); // per render: a tab left open overnight marks the newly overdue ones
  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 6 } }), useSensor(KeyboardSensor));

  useEffect(() => {
    api
      .get('/crm/etapas')
      .then(({ data }) => setEtapas(data.etapas))
      .catch((e) => setError(motivo(e, 'No se pudieron leer las etapas.')));
  }, []);
  useEffect(() => {
    if (!equipo) return;
    api
      .get('/crm/vendedores')
      .then(({ data }) => setVendedores(data.items))
      .catch(() => setVendedores([]));
  }, [equipo]);
  useEffect(() => {
    let vigente = true;
    const params = {};
    if (vendedor) params.usuario_id = Number(vendedor);
    if (cliente) params.cust_id = cliente;
    api
      .get('/crm/oportunidades', { params })
      .then(({ data }) => vigente && setItems(data.items))
      .catch((e) => vigente && setError(motivo(e, 'No se pudieron leer las oportunidades.')));
    return () => {
      vigente = false;
    };
  }, [vendedor, cliente]);
  const nombreCliente = cliente ? (items?.find((o) => o.cust_id === cliente)?.cliente ?? `el cliente ${cliente}`) : null;

  // Only what the board's filters (seller, ?cliente=) show: a saved one outside them leaves the board.
  const enVista = (fila) => (!vendedor || fila.usuario_id === Number(vendedor)) && (cliente === null || fila.cust_id === cliente);
  const reemplazar = (fila) =>
    setItems((actuales) => {
      const otras = actuales.filter((o) => o.id !== fila.id);
      if (!enVista(fila)) return otras;
      return actuales.some((o) => o.id === fila.id) ? actuales.map((o) => (o.id === fila.id ? fila : o)) : [fila, ...actuales];
    });
  const guardar = async (o, cambios, mensaje) => {
    setOcupado(true);
    setError(null);
    setAviso(null);
    try {
      const { data } = await api.put(`/crm/oportunidades/${o.id}`, cambios);
      const fila = sinDetalle(data);
      reemplazar(fila);
      setAviso(mensaje(fila));
      return true;
    } catch (e) {
      setError(motivo(e, 'No se pudo guardar el cambio.'));
      return false;
    } finally {
      setOcupado(false);
    }
  };
  const alSoltar = ({ active, over }) => {
    if (!over) return;
    const o = items.find((x) => `op-${x.id}` === active.id);
    const etapa = etapas.find((e) => `etapa-${e.id}` === over.id);
    if (!o || !etapa || !etapa.activa || etapa.id === o.etapa_id) return;
    guardar(o, { etapa_id: etapa.id }, (fila) => `Movida a ${etapa.nombre} (${fila.probabilidad}%)`);
  };

  const columnas = etapas
    ? etapas
        .filter((e) => e.activa || items?.some((o) => o.etapa_id === e.id))
        .sort((a, b) => a.orden - b.orden)
    : [];

  return (
    <div className={styles.pagina}>
      <header className={styles.encabezado}>
        <div>
          <h1>Oportunidades</h1>
          <p className={styles.nota}>
            Arrastrá una tarjeta a otra etapa. La probabilidad se cambia en la tarjeta.{' '}
            <Link className={styles.enlace} to="/crm/pipeline/metricas">
              Ver métricas
            </Link>
          </p>
        </div>
        <div className={styles.acciones}>
          {equipo && (
            <div className={styles.campoLinea}>
              <label htmlFor="crm-vendedor">Vendedor</label>
              <select id="crm-vendedor" className={styles.select} value={vendedor} onChange={(e) => setVendedor(e.target.value)}>
                <option value="">Todos</option>
                {vendedores.map((v) => (
                  <option key={v.usuario_id} value={v.usuario_id}>
                    {v.nombre}
                  </option>
                ))}
              </select>
            </div>
          )}
          <button type="button" className="btn-tesla outline-subtle-primary sm" disabled={!etapas} onClick={() => setModal({ oportunidad: null })}>
            <Plus size={14} aria-hidden="true" /> Nueva oportunidad
          </button>
        </div>
      </header>

      {cliente && (
        <p className={styles.filtroCliente}>
          <span>Solo {nombreCliente}</span>
          <button type="button" className="btn-tesla ghost sm" onClick={quitarCliente}>
            Ver todas
          </button>
        </p>
      )}
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
      {aviso && (
        <p role="status" className={styles.aviso}>
          {aviso}
        </p>
      )}

      {!etapas || !items ? (
        !error && <p className={styles.nota}>Cargando…</p>
      ) : (
        <>
          <Totales items={items} />
          <DndContext sensors={sensors} onDragEnd={alSoltar}>
            <div className={styles.tablero}>
              {columnas.map((etapa) => {
                const propias = items.filter((o) => o.etapa_id === etapa.id);
                return (
                  <Columna key={etapa.id} etapa={etapa} items={propias}>
                    {propias.map((o) => (
                      <Tarjeta
                        key={o.id}
                        oportunidad={o}
                        conVendedor={equipo}
                        hoy={hoy}
                        ocupado={ocupado}
                        onAbrir={(fila) => setModal({ oportunidad: fila })}
                        onProbabilidad={(fila, n) => guardar(fila, { probabilidad: n }, () => `Probabilidad ${n}%`)}
                      />
                    ))}
                  </Columna>
                );
              })}
            </div>
          </DndContext>
        </>
      )}

      {modal && (
        <OportunidadModal
          oportunidad={modal.oportunidad}
          etapas={etapas}
          vendedores={equipo ? vendedores : null}
          onCerrar={() => setModal(null)}
          onGuardada={(fila) => {
            reemplazar(fila);
            setAviso(modal.oportunidad ? 'Oportunidad guardada' : 'Oportunidad cargada');
            setModal(null);
          }}
        />
      )}
    </div>
  );
}
