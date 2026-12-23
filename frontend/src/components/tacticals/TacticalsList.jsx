import { useEffect, useState } from 'react';
import useIsPhone from '../../hooks/useIsPhone';
import SearchInput from '../SearchInput';
import { Pagination, SegmentedControl } from '../kit';
import PhoneTable from '../kit/PhoneTable';
import PhoneFilters from '../kit/PhoneFilters';
import { tacticalsAPI } from '../../services/tacticalsAPI';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import CargasPendientes from './CargasPendientes';
import TacticalAnular from './TacticalAnular';
import OffsetAprobar from './OffsetAprobar';
import TacticalAprobar from './TacticalAprobar';
import TacticalEditar from './TacticalEditar';
import TacticalFila from './TacticalFila';
import { COLUMNAS_TACTICAL, FILTROS_VACIOS, formatMontosKpi, paramsDeFiltros } from './tacticalsFormat';
import tablaStyles from './TacticalFila.module.css';
import styles from './TacticalsList.module.css';

const TIPOS = [
  { value: 'todos', label: 'Todos' },
  { value: 'sell_in', label: 'Sell in' },
  { value: 'sell_out', label: 'Sell out' },
];
const ESTADOS = [
  { value: 'vigentes', label: 'Vigentes' },
  { value: 'vencidos', label: 'Vencidos' },
  { value: 'anulados', label: 'Anulados' },
  // Loads that apply nothing until someone with `tacticals.aprobar` approves them (tacticals approval S8).
  { value: 'pendientes_aprobacion', label: 'Pendientes de aprobación' },
];
const COBRANZAS = [
  { value: 'todos', label: 'Todos' },
  { value: 'pendientes', label: 'Pendientes de cobro' },
  { value: 'cobrados', label: 'Cobrados' },
];
// The kind of line a tactical holds (SISO S1): the list keeps the tacticals with at least one line of that kind.
const CONTIENE = [
  { value: '', label: 'Todas' },
  { value: 'productos', label: 'Productos' },
  { value: 'marca', label: 'Marca' },
  { value: 'categoria', label: 'Categoría' },
  { value: 'factura', label: 'Factura' },
];
const FILAS_POR_PAGINA = 50;

const cantidadDe = (n) => `${n} ${n === 1 ? 'tactical' : 'tacticals'}`;

const pendientesDe = (n) => `${n} ${n === 1 ? 'pendiente' : 'pendientes'} de aprobación`;

/** Pendientes de cobro and Cobrados over every approved tactical the other filters match (tactical cobranza S4): count,
 * generated of cap per currency and how many have no money cap (S6). What waits for approval applies no money, so it
 * is counted apart (`pendientesAprobacion`, tacticals approval S12: the pending tacticals plus the standalone loads);
 * the count selects the pending filter (`onVerPendientes`). */
function KpisCobranza({ kpis, pendientesAprobacion, onVerPendientes }) {
  return (
    <section className={styles.kpis} aria-label="Cobranza de los tacticals">
      {[
        // "de cobro": beside "N pendientes de aprobación", "Pendientes" alone read as the approval count (S16).
        ['Pendientes de cobro', kpis.pendientes],
        ['Cobrados', kpis.cobrados],
      ].map(([titulo, grupo]) => (
        <div key={titulo} className={styles.kpi}>
          <span className={styles.label}>{titulo}</span>
          <div className={styles.kpiCantidad}>{cantidadDe(grupo.cantidad)}</div>
          <div className={styles.kpiMonto}>{formatMontosKpi(grupo.montos)}</div>
          {grupo.sin_tope > 0 && <div className={styles.kpiSinTope}>{grupo.sin_tope} sin tope</div>}
        </div>
      ))}
      {typeof pendientesAprobacion === 'number' && (
        <div className={styles.kpiPendientes}>
          <button type="button" className={styles.kpiPendientesBoton} onClick={onVerPendientes}>
            {pendientesDe(pendientesAprobacion)}
          </button>
        </div>
      )}
      <p className={styles.kpiNota}>
        Monto: lo que generaron las líneas de cada tactical de su tope, por moneda. Sin los pendientes de aprobación.
      </p>
    </section>
  );
}

/**
 * The Tacticals tab (S7): the brands' programs filtered by tipo, brand, currency, state, dates and a search, one row per
 * tactical with its overall progress; expanding a row shows its lines with their caps and usage. A new `version`
 * (the page's "Actualizar") asks the list again. A row of a kind the user manages (`puedeGestionar(tipo)`) has an
 * actions menu (tacticals F1): Aprobar, on a pending tactical for a user with `tacticals.aprobar` (`puedeAprobar`,
 * even without the kind's gestionar; tacticals approval S8), asks for confirmation and approves it; Editar, on a tactical that is not voided, hands it to `onEditar` (the full edit, S8),
 * also a collected one (owner 18/12); without `onEditar` it opens the Editar dialog instead (only name, note, end date and caps) and
 * asks the list again after saving; Renovar hands the tactical to `onRenovar`; Anular, on a tactical that is not voided, asks for
 * confirmation, voids it and its children, asks the list again and tells `onCambio` (the page's tab count). An
 * expanded line's "Ver ventas" hands that line to `onVerLinea` (the page opens its record). `tipoInicial` (`todos`,
 * `sell_in` or `sell_out`) is the Tipo the list opens with; Limpiar filtros goes back to Todos.
 *
 * Cobranza (handoffs/tactical-cobranza-tarea.md S3, S4): a Cobranza filter (Todos | Pendientes | Cobrados), the
 * Pendientes / Cobrados KPIs the list answers over the other filters, and on each row a Pendiente / Cobrado pill; a
 * row the user manages opens its Cobranza box under it (one at a time), and a save or an undo asks the list again.
 *
 * Approval inbox (tacticals approval S11, S12): the money KPIs leave pending tacticals out, and a separate "N
 * pendientes de aprobación" count selects the pending filter; under it, the bonuses, purchases and campaigns loaded
 * on their own that wait for approval (`CargasPendientes`) each open their record through `onVerLinea`.
 */
export default function TacticalsList({ marcas = [], version = 0, puedeGestionar = () => false, puedeAprobar = false, puedeVerificar = false, onRenovar, onEditar, onCambio, onVerLinea, tipoInicial = 'todos' }) {
  const [filtros, setFiltros] = useState(() => ({ ...FILTROS_VACIOS, tipo: tipoInicial }));
  const isPhone = useIsPhone();
  const [offset, setOffset] = useState(0);
  const [pageSize, setPageSize] = useState(FILAS_POR_PAGINA);
  // The last answer with the query it answers: a new query shows the loading message until its own answer arrives.
  const [respuesta, setRespuesta] = useState(null);
  const [error, setError] = useState(false);
  // siso-pago-verificado S1: the tacticals whose payment is being (un)checked, and why the last change failed.
  const [verificando, setVerificando] = useState(() => new Set());
  const [errorVerificar, setErrorVerificar] = useState(null);
  const [abiertos, setAbiertos] = useState(() => new Set());
  const [editando, setEditando] = useState(null);
  const [anulando, setAnulando] = useState(null);
  const [aprobando, setAprobando] = useState(null);
  const [aprobandoOffset, setAprobandoOffset] = useState(null);
  const [guardados, setGuardados] = useState(0);
  // The tactical whose Cobranza box is open under its row (one at a time), or null.
  const [cobrando, setCobrando] = useState(null);

  const claveDe = (f, desde) => JSON.stringify(paramsDeFiltros(f, { page: Math.floor(desde / pageSize) + 1, pageSize }));
  const clave = claveDe(filtros, offset);
  const datos = respuesta?.clave === clave ? respuesta.data : null;
  useEffect(() => {
    let activo = true;
    setError(false);
    tacticalsAPI
      .listar(JSON.parse(clave))
      .then(({ data }) => activo && setRespuesta({ clave, data }))
      .catch(() => activo && setError(true));
    return () => {
      activo = false;
    };
  }, [clave, version, guardados]);

  // A reload can leave the page past the end (tacticals voided or expired meanwhile): go to the last page with some,
  // or to the first one when none are left.
  const fueraDeRango = datos != null && offset > 0 && offset >= datos.total;
  useEffect(() => {
    if (fueraDeRango) setOffset(Math.max(0, (Math.ceil(datos.total / pageSize) - 1) * pageSize));
  }, [fueraDeRango, datos, pageSize]);

  // Filters that ask something new start a new list on its first page with every row closed; a change that leaves the
  // same query (a trailing space in Buscar, Limpiar on clean filters) keeps the list as it is.
  const filtrar = (cambio) => {
    const nuevos = { ...filtros, ...cambio };
    setFiltros(nuevos);
    setErrorVerificar(null);
    if (claveDe(nuevos, offset) === clave) return;
    setOffset(0);
    setAbiertos(new Set());
    setCobrando(null);
  };
  const alternar = (id) =>
    setAbiertos((actual) => {
      const siguiente = new Set(actual);
      if (siguiente.has(id)) siguiente.delete(id);
      else siguiente.add(id);
      return siguiente;
    });

  const accionesDe = (tactical) => {
    // Approving needs only `tacticals.aprobar` (self-approval is allowed), not the kind's gestionar.
    const aprobar = puedeAprobar && tactical.estado === 'pendiente' ? [{ label: 'Aprobar', onSelect: () => setAprobando(tactical) }] : [];
    if (!puedeGestionar(tactical.tipo)) return aprobar;
    const acciones = [...aprobar];
    // Editar is always the full form (owner 18/12), a collected tactical too: that form keeps its money as it is.
    const editar = () => (onEditar ? onEditar(tactical) : setEditando(tactical));
    if (tactical.estado !== 'anulado') acciones.push({ label: 'Editar', onSelect: editar });
    if (onRenovar) acciones.push({ label: 'Renovar', onSelect: () => onRenovar(tactical) });
    if (tactical.estado !== 'anulado') acciones.push({ label: 'Anular', onSelect: () => setAnulando(tactical) });
    return acciones;
  };

  const verificar = (id, verificado) => {
    setVerificando((actual) => new Set(actual).add(id));
    setErrorVerificar(null);
    tacticalsAPI
      .verificarCobro(id, verificado)
      .then(() => setGuardados((n) => n + 1))
      .catch((err) => setErrorVerificar(apiErrorMessage(err, 'No se pudo guardar la verificación del pago.')))
      .finally(() =>
        setVerificando((actual) => {
          const quedan = new Set(actual);
          quedan.delete(id);
          return quedan;
        }),
      );
  };

  const cortos = (
    <>
      <div className={styles.campo}>
        <span className={styles.label}>Tipo</span>
        <SegmentedControl label="Tipo" options={TIPOS} value={filtros.tipo} onChange={(tipo) => filtrar({ tipo })} />
      </div>
      <label className={styles.campo}>
        <span className={styles.label}>Marca</span>
        <select className={styles.control} value={filtros.marca} onChange={(e) => filtrar({ marca: e.target.value })}>
          <option value="">Todas</option>
          {marcas.map((marca) => (
            <option key={marca} value={marca}>
              {marca}
            </option>
          ))}
        </select>
      </label>
      <label className={styles.campo}>
        <span className={styles.label}>Moneda</span>
        <select className={styles.control} value={filtros.moneda} onChange={(e) => filtrar({ moneda: e.target.value })}>
          <option value="">Todas</option>
          <option value="ARS">ARS</option>
          <option value="USD">USD</option>
        </select>
      </label>
      <label className={styles.campo}>
        <span className={styles.label}>Contiene</span>
        <select className={styles.control} value={filtros.contiene} onChange={(e) => filtrar({ contiene: e.target.value })}>
          {CONTIENE.map(({ value, label }) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <div className={styles.campo}>
        <span className={styles.label}>Estado</span>
        <SegmentedControl label="Estado" options={ESTADOS} value={filtros.estado} onChange={(estado) => filtrar({ estado })} />
      </div>
      <div className={styles.campo}>
        <span className={styles.label}>Cobranza</span>
        <SegmentedControl label="Cobranza" options={COBRANZAS} value={filtros.cobranza} onChange={(cobranza) => filtrar({ cobranza })} />
      </div>
      {/* Desde/Hasta are inline prefixes (as Nuevo tactical's Vigencia, #2177): one label line like the other filters,
          so every control shares the same baseline. */}
      <div className={styles.campo} role="group" aria-labelledby="tacticals-vigencia">
        <span id="tacticals-vigencia" className={styles.label}>
          Vigencia
        </span>
        <div className={styles.vigencia}>
          <label className={styles.fecha}>
            <span className={styles.prefix}>Desde</span>
            <input type="date" className={`${styles.control} ${styles.fechaControl}`} value={filtros.desde} onChange={(e) => filtrar({ desde: e.target.value })} />
          </label>
          <label className={styles.fecha}>
            <span className={styles.prefix}>Hasta</span>
            <input type="date" className={`${styles.control} ${styles.fechaControl}`} value={filtros.hasta} onChange={(e) => filtrar({ hasta: e.target.value })} />
          </label>
        </div>
      </div>
    </>
  );
  const buscar = (
    <div className={`${styles.campo} ${styles.buscar}`}>
      <span className={styles.label}>Buscar</span>
      <SearchInput value={filtros.q} onChange={(q) => filtrar({ q })} debounce={300} placeholder="Buscar por nombre o referencia" />
    </div>
  );
  // SISO S2: the tacticals one of whose lines reaches a product with this code or description, however the line
  // reaches it (the product itself, its brand, its category or an invoice that has it).
  // On a phone it lives in the sheet: a wait would lose what was typed right before closing it.
  const producto = (
    <div className={`${styles.campo} ${styles.buscar}`}>
      <span className={styles.label}>Producto</span>
      <SearchInput value={filtros.producto} onChange={(producto) => filtrar({ producto })} debounce={isPhone ? 0 : 300} placeholder="Buscar por código o descripción" />
    </div>
  );
  const limpiar = (
    <button type="button" className={styles.limpiar} onClick={() => filtrar(FILTROS_VACIOS)}>
      Limpiar filtros
    </button>
  );
  // On a phone the search stays on the page and the rest opens in a sheet, so the list is not three screens below.
  const puestos = Object.keys(FILTROS_VACIOS).filter((k) => k !== 'q' && filtros[k] !== FILTROS_VACIOS[k]).length;

  return (
    <>
      <section className={styles.filtros} aria-label="Filtros de tacticals">
        {!isPhone && cortos}
        {buscar}
        {isPhone ? (
          <PhoneFilters count={puestos} done={datos ? `Ver ${cantidadDe(datos.total)}` : 'Ver tacticals'}>
            <div className={styles.hoja}>
              {cortos}
              {producto}
              {limpiar}
            </div>
          </PhoneFilters>
        ) : (
          <>
            {producto}
            {limpiar}
          </>
        )}
      </section>

      {error && (
        <div className={styles.aviso} role="alert">
          No se pudieron cargar los tacticals.
        </div>
      )}
      {errorVerificar && (
        <div className={styles.aviso} role="alert">
          {errorVerificar}
        </div>
      )}
      {!error && !datos && <div className={styles.aviso}>Cargando tacticals…</div>}
      {!error && datos?.kpis && (
        <KpisCobranza
          kpis={datos.kpis}
          pendientesAprobacion={datos.pendientes_aprobacion}
          onVerPendientes={() => filtrar({ estado: 'pendientes_aprobacion' })}
        />
      )}
      {!error && datos && (
        <div className={styles.lista}>
          <PhoneTable className={styles.scroller} fixed={2} hint>
            <table className={tablaStyles.tabla}>
              <thead>
                <tr>
                  <th scope="col">
                    <span className={styles.srOnly}>Líneas</span>
                  </th>
                  <th scope="col">Nombre</th>
                  <th scope="col">Tipo</th>
                  <th scope="col">Marca</th>
                  <th scope="col">Vigencia</th>
                  <th scope="col" className={tablaStyles.num}>Líneas</th>
                  <th scope="col">Avance</th>
                  <th scope="col">Estado</th>
                  <th scope="col">Cobranza</th>
                  <th scope="col">
                    <span className={styles.srOnly}>Acciones</span>
                  </th>
                </tr>
              </thead>
              {datos.items.length === 0 && (
                <tbody>
                  <tr>
                    <td colSpan={COLUMNAS_TACTICAL} className={styles.vacio}>
                      No hay tacticals con estos filtros.
                    </td>
                  </tr>
                </tbody>
              )}
              {datos.items.map((tactical) => (
                <TacticalFila
                  key={tactical.id}
                  tactical={tactical}
                  abierto={abiertos.has(tactical.id)}
                  onAlternar={() => alternar(tactical.id)}
                  acciones={accionesDe(tactical)}
                  onVerLinea={onVerLinea}
                  cobranza={{
                    puede: puedeGestionar(tactical.tipo),
                    abierta: cobrando === tactical.id,
                    onAlternar: () => setCobrando((actual) => (actual === tactical.id ? null : tactical.id)),
                    onGuardado: () => {
                      setCobrando(null);
                      setGuardados((n) => n + 1);
                    },
                    puedeVerificar,
                    verificando: verificando.has(tactical.id),
                    onVerificar: (verificado) => verificar(tactical.id, verificado),
                  }}
                />
              ))}
            </table>
          </PhoneTable>
          <Pagination
            total={datos.total}
            offset={offset}
            pageSize={pageSize}
            onOffsetChange={setOffset}
            onPageSizeChange={(size) => {
              setPageSize(size);
              setOffset(0);
              setAbiertos(new Set());
            }}
            pageSizeOptions={[25, 50, 100]}
            summary={
              <span className={styles.cuenta}>
                mostrando {Math.min(offset + 1, datos.total)}-{Math.min(offset + pageSize, datos.total)} de {datos.total}
              </span>
            }
          />
        </div>
      )}
      {filtros.estado === 'pendientes_aprobacion' && (
        <CargasPendientes
          tipo={filtros.tipo}
          version={version + guardados}
          puedeAprobar={puedeAprobar}
          onVer={onVerLinea}
          onAprobarOffset={setAprobandoOffset}
        />
      )}
      {aprobando && (
        <TacticalAprobar
          tactical={aprobando}
          onCerrar={() => setAprobando(null)}
          onAprobado={() => {
            setAprobando(null);
            setGuardados((n) => n + 1);
            onCambio?.();
          }}
        />
      )}
      {aprobandoOffset && (
        <OffsetAprobar
          offset={aprobandoOffset}
          onCerrar={() => setAprobandoOffset(null)}
          onAprobado={() => {
            setAprobandoOffset(null);
            setGuardados((n) => n + 1);
            onCambio?.();
          }}
        />
      )}
      {anulando && (
        <TacticalAnular
          tactical={anulando}
          onCerrar={() => setAnulando(null)}
          onAnulado={() => {
            setAnulando(null);
            setGuardados((n) => n + 1);
            onCambio?.();
          }}
        />
      )}
      {editando && (
        <TacticalEditar
          tactical={editando}
          onCerrar={() => setEditando(null)}
          onGuardado={() => {
            setEditando(null);
            setGuardados((n) => n + 1);
          }}
        />
      )}
    </>
  );
}
