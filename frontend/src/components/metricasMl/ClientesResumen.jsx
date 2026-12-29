import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Columns3, IdCard, MessageCircle, X } from 'lucide-react';
import api from '../../services/api';
import { usePermisos } from '../../contexts/PermisosContext';
import { pedirChats } from './clientesChats';
import { MIN_RESIZE_WIDTH, layoutView, useLayoutStore } from '../../hooks/useColumnLayout';
import TableShell from '../kit/TableShell';
import ProductFiltersPanel from '../shared/ProductFiltersPanel';
import ClienteContacto from './ClienteContacto';
import ClienteLlamadas from './ClienteLlamadas';
import { formatMoney } from '../../utils/formatMoney';
import { formatDeltaPct, formatPct, formatUnits } from '../../utils/metricasMlFormat';
import { formatDateOnly } from '../../utils/dateUtils';
import { COSTO_LABELS } from '../../utils/metricasMlCanal';
import listStyles from '../shared/ProductFiltersPanel.module.css';
import styles from './ClientesResumen.module.css';

const URL = '/ml-metricas/board/clientes';
const COMPRAS_URL = '/ml-metricas/board/clientes/compras';
const INT_FORMAT = new Intl.NumberFormat('es-AR');
const DAYS_FORMAT = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 1 });
const DATE = { day: '2-digit', month: '2-digit', year: 'numeric' };

const money = (value) => formatMoney(value) ?? '—';
const fecha = (iso) => (iso ? formatDateOnly(iso, DATE) : '—');
const texto = (value) => value || '—';
const lista = (values) => (values?.length ? values.join(', ') : '—');

// The Venta the page's "Con IVA" switch shows (metricas-fuera-iva: without VAT by default).
const ventaKey = (conIva) => (conIva ? 'ventas_con_iva' : 'ventas_sin_iva');
const ivaTexto = (conIva) => (conIva ? 'con IVA' : 'sin IVA');
// The returns' amount the switch shows.
const devolucion = (row, conIva) => (conIva ? row.devoluciones_importe_con_iva : row.devoluciones_importe);
// The backend's ticket is without VAT; with VAT it is the Venta with VAT over the purchases.
const ticket = (row, conIva) => (conIva ? (row.compras ? row.ventas_con_iva / row.compras : null) : row.ticket_promedio);

// Shown until the user picks others (owner-accepted plan): the rest wait in the column picker.
// A late customer reads in Sin comprar itself (red, with its rhythm in the tooltip): its own column waits in the picker,
// so the default columns fit a 1440 screen.
const DEFAULT_VISIBLE = ['vendedores', 'unidades', 'venta', 'compras', 'ticket', 'ultima_compra', 'dias_sin_comprar', 'variacion_pct'];

// The customer's GBP code as a number (company 1 `cust_id`); a customer known only by name has none.
const custId = (codigo) => (codigo && /^\d+$/.test(codigo.trim()) ? Number(codigo) : null);

// What the ranking can be by (Daniela D1: "por unidades netas de devoluciones o por importe sin IVA").
const RANKING_POR = ['venta', 'unidades'];

/**
 * The ranking (metricas-fuera-ranking-clientes L1, Daniela D1): each customer's position, highest first and ties by
 * name, by the Venta shown (with or without VAT) or by its units net of returns (`por`: the last of the two the table
 * was sorted by), and its share of the Venta total; both stay put while the table is sorted by another column.
 */
function rankear(rows, conIva, por) {
  const venta = ventaKey(conIva);
  const key = por === 'unidades' ? 'unidades' : venta;
  const total = rows.reduce((sum, row) => sum + (row[venta] ?? 0), 0);
  const orden = [...rows].sort((a, b) => (b[key] ?? 0) - (a[key] ?? 0) || (a.nombre ?? '').localeCompare(b.nombre ?? ''));
  const puesto = new Map(orden.map((row, index) => [row.cliente, index + 1]));
  return rows.map((row) => ({
    ...row,
    posicion: puesto.get(row.cliente),
    participacion: total ? ((row[venta] ?? 0) / total) * 100 : null,
  }));
}

// A link inside a row: it goes where it says and never opens the row's detail.
const sinDetalle = (event) => event.stopPropagation();

/**
 * The Cliente cell: position, name, and the links that tie the customer to the rest of Pricing (L2: "que todo tenga
 * que ver con todo"): its WhatsApp chat in the inbox when the user reads one, and its ficha in Clientes.
 */
function ClienteCelda({ row, conFicha }) {
  const cust = custId(row.codigo);
  return (
    <span className={styles.clienteCelda}>
      <span className={styles.puesto} aria-label={`Puesto ${row.posicion}`}>
        {row.posicion}
      </span>
      <span className={styles.nombre} title={row.nombre}>
        {row.nombre}
      </span>
      {row.chat_id && (
        <Link
          to={`/whatsapp?chat=${row.chat_id}`}
          className={styles.enlace}
          aria-label={`WhatsApp de ${row.nombre}`}
          title="Abrir el chat de WhatsApp"
          onClick={sinDetalle}
        >
          <MessageCircle size={14} aria-hidden="true" />
        </Link>
      )}
      {conFicha && cust && (
        <Link
          to={`/clientes?cliente=${cust}`}
          className={styles.enlace}
          aria-label={`Ficha de ${row.nombre}`}
          title="Abrir la ficha del cliente"
          onClick={sinDetalle}
        >
          <IdCard size={14} aria-hidden="true" />
        </Link>
      )}
    </span>
  );
}
const PROFIT = ['costo', 'total_gauss', 'markup_pct'];
// The view's column widths, per user on the server like the other tables (owner L3: "hacé que las columnas se pueda
// resizear").
const CLIENTES_VISTA = 'metricas_clientes';

function Desde({ label, desde }) {
  if (!desde) return label;
  return (
    <span className={styles.hint} title={`Desde ${fecha(desde)}, el primer dato cargado`}>
      {label}
    </span>
  );
}

// One salesperson as is; several as the first and how many more, the whole list in the tooltip (a row stays one line).
function Vendedores({ row }) {
  const [primero, ...otros] = row.vendedores ?? [];
  if (!primero) return '—';
  if (!otros.length) {
    return (
      <span className={styles.nombre} title={primero}>
        {primero}
      </span>
    );
  }
  return (
    <span className={`${styles.hint} ${styles.nombre}`} title={row.vendedores.join(', ')}>
      {`${primero} +${otros.length}`}
    </span>
  );
}

function SinComprar({ row }) {
  if (row.dias_sin_comprar == null) return '—';
  const dias = `${INT_FORMAT.format(row.dias_sin_comprar)} d`;
  if (!row.atrasado) return dias;
  return (
    <span className={`${styles.hint} ${styles.late}`} title={`Atrasado: suele comprar cada ${DAYS_FORMAT.format(row.frecuencia_dias)} días`}>
      {dias}
    </span>
  );
}

function Condicion({ row }) {
  if (!row.condicion_venta) return '—';
  return (
    <span className={styles.hint} title={`Condiciones: ${row.condiciones_venta.join(', ')}`}>
      {row.condicion_venta}
    </span>
  );
}

/** Every column of the view; the first (Cliente) is always shown and pinned. */
function columnas({ costo, conIva, desde, conFicha }) {
  // A `width` is the least a fit column takes: with one on every column the table is the sum of its columns from the
  // first paint, not full width until the browser has measured them.
  const numero = (key, header, render, sortValue) => ({ key, header, sortable: true, align: 'right', fit: true, width: 72, render, sortValue });
  const dato = (key, header, render = (row) => texto(row[key])) => ({ key, header, sortable: true, fit: true, width: 96, render });
  return [
    {
      key: 'nombre',
      header: 'Cliente',
      sortable: true,
      width: 207,
      // One line: a long name is cut, the whole of it in the tooltip.
      render: (row) => <ClienteCelda row={row} conFicha={conFicha} />,
    },
    { key: 'vendedores', header: 'Vendedor', sortable: true, width: 135, render: (row) => <Vendedores row={row} /> },
    numero('unidades', 'Unidades', (row) => formatUnits(row.unidades)),
    // Its header ("Venta sin IVA" and the sort arrow) is wider than its figures: its least width keeps it whole.
    { ...numero('venta', `Venta ${ivaTexto(conIva)}`, (row) => money(row[ventaKey(conIva)]), (row) => row[ventaKey(conIva)]), width: 132 },
    numero('participacion', '% del total', (row) => formatPct(row.participacion)),
    numero('compras', 'Compras', (row) => INT_FORMAT.format(row.compras)),
    numero('ticket', 'Ticket prom.', (row) => money(ticket(row, conIva)), (row) => ticket(row, conIva)),
    dato('ultima_compra', 'Última compra', (row) => fecha(row.ultima_compra)),
    numero('dias_sin_comprar', 'Sin comprar', (row) => <SinComprar row={row} />),
    dato('atrasado', 'Atrasado', (row) => (row.atrasado ? <strong className={styles.late}>Sí</strong> : '—')),
    {
      ...numero('variacion_pct', 'Variación', (row) => formatDeltaPct(row.variacion_pct)),
      // A customer with nothing in the previous period (or a period before the first loaded data) has no change.
      header: desde ? (
        <span className={styles.hint} title={`Contra el período anterior. Hay datos desde ${fecha(desde)}`}>
          Variación
        </span>
      ) : (
        'Variación'
      ),
      label: 'Variación',
    },
    dato('cuit', 'CUIT'),
    dato('condicion_iva', 'Condición IVA'),
    dato('razon_social', 'Razón social'),
    dato('localidad', 'Localidad'),
    dato('provincia', 'Provincia'),
    dato('telefono', 'Teléfono', (row) => <Varios valor={row.telefono} todos={row.telefonos} />),
    dato('email', 'Email', (row) => <Varios valor={row.email} todos={row.emails} />),
    {
      // The customer's vendedor (GBP's person, else the one assigned in Pricing), not the salespeople of its documents.
      ...dato('vendedor_cliente', 'Vendedor del cliente', (row) =>
        texto(row.vendedor_cliente?.nombre ?? (row.vendedor_cliente ? 'Sin asignar' : null)),
      ),
      sortValue: (row) => row.vendedor_cliente?.nombre ?? '',
    },
    dato('lista_precios', 'Lista de precios'),
    dato('condicion_venta', 'Condición de venta', (row) => <Condicion row={row} />),
    numero('frecuencia_dias', 'Frecuencia (días)', (row) => (row.frecuencia_dias == null ? '—' : DAYS_FORMAT.format(row.frecuencia_dias))),
    dato('top_marcas', 'Top marcas', (row) => lista(row.top_marcas)),
    dato('top_rubros', 'Top rubros', (row) => lista(row.top_rubros)),
    {
      ...numero('devoluciones', 'Devoluciones', (row) =>
        row.devoluciones_unidades ? `${formatUnits(row.devoluciones_unidades)} u. · ${money(devolucion(row, conIva))}` : '—',
      (row) => devolucion(row, conIva)),
      header: <Desde label="Devoluciones" desde={desde} />,
      label: 'Devoluciones',
    },
    { ...dato('primera_compra', 'Primera compra', (row) => fecha(row.primera_compra)), header: <Desde label="Primera compra" desde={desde} />, label: 'Primera compra' },
    numero('costo', `Costo (${COSTO_LABELS[costo] ?? costo})`, (row) => money(row.costo)),
    numero('total_gauss', 'Total Gauss', (row) => money(row.total_gauss)),
    numero('markup_pct', 'Markup', (row) => formatPct(row.markup_pct)),
  ];
}

const etiqueta = (column) => column.label ?? column.header;

function ordenar(rows, sort, columns) {
  const column = columns.find((c) => c.key === sort.key);
  const value = column?.sortValue ?? ((row) => row[sort.key]);
  const factor = sort.dir === 'asc' ? 1 : -1;
  return [...rows].sort((a, b) => {
    let x = value(a);
    let y = value(b);
    if (Array.isArray(x)) x = x.join(', ');
    if (Array.isArray(y)) y = y.join(', ');
    if (typeof x === 'string' || typeof y === 'string') return factor * String(x ?? '').localeCompare(String(y ?? ''), 'es');
    return factor * ((x ?? -Infinity) - (y ?? -Infinity));
  });
}

/** The "Columnas" button: a checklist of every column but Cliente. */
function Selector({ columns, visibles, onToggle }) {
  const [abierto, setAbierto] = useState(false);
  const ref = useRef(null);
  useEffect(() => {
    if (!abierto) return undefined;
    const fuera = (event) => {
      if (ref.current && !ref.current.contains(event.target)) setAbierto(false);
    };
    const escape = (event) => event.key === 'Escape' && setAbierto(false);
    document.addEventListener('mousedown', fuera);
    window.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('mousedown', fuera);
      window.removeEventListener('keydown', escape);
    };
  }, [abierto]);
  return (
    <div className={listStyles.panel} ref={ref}>
      <button type="button" className={listStyles.filterButton} aria-expanded={abierto} onClick={() => setAbierto((open) => !open)}>
        <Columns3 size={14} aria-hidden="true" /> Columnas
      </button>
      {abierto && (
        <div className={`${listStyles.dropdown} ${styles.dropdown}`}>
          <div className={listStyles.content}>
            {columns.map((column) => (
              <label key={column.key} className={listStyles.item}>
                <input type="checkbox" checked={visibles.includes(column.key)} onChange={() => onToggle(column.key)} />
                <span>{etiqueta(column)}</span>
              </label>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/** The effective phone or email (GBP's first) and, when there are more, how many with all of them in the tooltip. */
function Varios({ valor, todos = [] }) {
  if (!valor) return '—';
  if (todos.length < 2) return valor;
  return (
    <span className={styles.hint} title={todos.map((c) => c.valor).join(' · ')}>
      {`${valor} +${todos.length - 1}`}
    </span>
  );
}

function Dato({ label, children }) {
  return (
    <div className={styles.dato}>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

/**
 * A customer's purchases of the period (Daniela D1: what it bought, how much and when), asked with the page's own
 * filters: one row per product of each document, newest first; the amount follows the "Con IVA" switch. A credit note
 * is a return (negative).
 */
function Compras({ row, params, conIva }) {
  const [compras, setCompras] = useState(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    let vigente = true;
    setCompras(null);
    setError(false);
    api
      .get(COMPRAS_URL, { params: { ...params, cliente: row.cliente } })
      .then(({ data }) => vigente && setCompras(data.compras))
      .catch(() => vigente && setError(true));
    return () => {
      vigente = false;
    };
  }, [params, row.cliente]);
  const importe = conIva ? 'importe_con_iva' : 'importe_sin_iva';

  if (error) {
    return (
      <p role="alert" className={styles.message}>
        No se pudieron cargar las compras del cliente.
      </p>
    );
  }
  if (!compras) return <p className={styles.message}>Cargando compras…</p>;
  if (!compras.length) return <p className={styles.message}>Sin compras en el período.</p>;
  return (
    <div className={styles.comprasScroll}>
      <table className={styles.compras} aria-label={`Compras de ${row.nombre}`}>
        <thead>
          <tr>
            <th scope="col">Fecha</th>
            <th scope="col">Documento</th>
            <th scope="col">Vendedor</th>
            <th scope="col">Producto</th>
            <th scope="col">Marca</th>
            <th scope="col" className={styles.num}>
              Unidades
            </th>
            <th scope="col" className={styles.num}>{`Importe ${ivaTexto(conIva)}`}</th>
          </tr>
        </thead>
        <tbody>
          {compras.flatMap((compra) =>
            compra.lineas.map((linea, index) => (
              <tr key={`${compra.operacion_id}-${index}`} className={index === 0 ? styles.compraInicio : undefined}>
                {index === 0 && (
                  <>
                    <td rowSpan={compra.lineas.length} className={styles.nowrap}>
                      {fecha(compra.fecha)}
                    </td>
                    <td rowSpan={compra.lineas.length} className={styles.nowrap}>
                      {compra.documento}
                      {compra.devolucion && <span className={styles.devolucion}>Devolución</span>}
                    </td>
                    <td rowSpan={compra.lineas.length}>{texto(compra.vendedor)}</td>
                  </>
                )}
                <td>{texto(linea.articulo)}</td>
                <td>{texto(linea.marca)}</td>
                <td className={styles.num}>{formatUnits(linea.unidades)}</td>
                <td className={styles.num}>{money(linea[importe])}</td>
              </tr>
            )),
          )}
        </tbody>
      </table>
    </div>
  );
}

/** A customer's detail (Daniela D1): what it bought, how much and when, its data from GBP, its own contacts, and its
 * calls and last contact (anura-etapa1, Daniela D4b). */
function Detalle({ row, params, conIva, onClose, onContacto }) {
  return (
    <section className={styles.detalle} aria-label={`Cliente ${row.nombre}`}>
      <header className={styles.detalleHeader}>
        <h3>{row.nombre}</h3>
        <button type="button" className={styles.cerrar} aria-label="Cerrar" title="Cerrar" onClick={onClose}>
          <X size={16} aria-hidden="true" />
        </button>
      </header>
      <dl className={styles.datos}>
        <Dato label="Qué compra">{lista(row.top_marcas)}</Dato>
        <Dato label="Rubros">{lista(row.top_rubros)}</Dato>
        <Dato label={`Venta ${ivaTexto(conIva)}`}>{money(row[ventaKey(conIva)])}</Dato>
        <Dato label="Unidades">{formatUnits(row.unidades)}</Dato>
        <Dato label="Compras">{INT_FORMAT.format(row.compras)}</Dato>
        <Dato label="Ticket promedio">{money(ticket(row, conIva))}</Dato>
        <Dato label="Primera compra">{fecha(row.primera_compra)}</Dato>
        <Dato label="Última compra">{fecha(row.ultima_compra)}</Dato>
        <Dato label="Ritmo">{row.frecuencia_dias == null ? '—' : `cada ${DAYS_FORMAT.format(row.frecuencia_dias)} días`}</Dato>
        <Dato label="Condición de venta">{lista(row.condiciones_venta)}</Dato>
        <Dato label="Vendedor de sus compras">{lista(row.vendedores)}</Dato>
        <Dato label="CUIT">{texto(row.cuit)}</Dato>
        <Dato label="Condición IVA">{texto(row.condicion_iva)}</Dato>
        <Dato label="Localidad">{[row.localidad, row.provincia].filter(Boolean).join(', ') || '—'}</Dato>
        <Dato label="Lista de precios">{texto(row.lista_precios)}</Dato>
      </dl>
      {/* Keyed by customer: its form and any refusal message never carry over to another customer. */}
      <ClienteContacto key={row.cliente} row={row} onChange={onContacto} />
      <h4 className={styles.comprasTitulo}>Compras del período</h4>
      <Compras row={row} params={params} conIva={conIva} />
      <h4 className={styles.comprasTitulo}>Llamadas y último contacto</h4>
      <ClienteLlamadas cliente={row.cliente} nombre={row.nombre} canal={params?.canal} />
    </section>
  );
}

/**
 * Ventas por fuera's "Clientes" view (vpf-vendedores-multi PR2, Daniela D1), read-only: one row per customer of the
 * fuera lines the page keeps (`params` = the board's own filters, `GET /ml-metricas/board/clientes`); consumidor final
 * is no customer and is only counted in the totals. Venta, the ticket and the totals follow the page's "Con IVA"
 * switch (`conIva`); cost, Total Gauss and markup are offered only when the backend sends them (the por fuera profit
 * view), on the page's cost basis (`costo`). A row opens the customer's detail.
 */
// Each profit column's figure in `figurasOcultas` (metricas-vendedor-scope S3).
const FIGURA = { costo: 'costo', total_gauss: 'total_gauss', markup_pct: 'markup' };
const SIN_OCULTAS = new Set();

export default function ClientesResumen({ params, costo, conIva = false, ocultas = SIN_OCULTAS, filtroMarcas }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(false);
  const [sort, setSort] = useState({ key: 'venta', dir: 'desc' });
  const [rankingPor, setRankingPor] = useState('venta');
  const [visibles, setVisibles] = useState(DEFAULT_VISIBLE);
  const layoutStore = useLayoutStore(CLIENTES_VISTA);
  const [abierto, setAbierto] = useState(null);
  // "Mis clientes" (usuario-vendedor S3): only those whose effective vendedor is the GBP vendedor linked to the user.
  const [mios, setMios] = useState(false);
  // Daniela D1 "ranking por marcas" (owner L4): the page's Marca filter (`filtroMarcas`, its value / onChange / options),
  // shown in this bar too; with brands chosen the customers rank by their purchases of those brands only.
  const marcasElegidas = filtroMarcas?.value?.marcas ?? [];
  const { tienePermiso } = usePermisos();
  const verChats = tienePermiso('whatsapp.ver');
  // `{cust_id: chat_id}`: each customer's newest WhatsApp chat the user may read (L2); only with `whatsapp.ver`.
  const [chats, setChats] = useState({});
  const [chatsError, setChatsError] = useState(false);
  const custIds = data ? [...new Set(data.rows.map((row) => custId(row.codigo)).filter(Boolean))].join(',') : '';

  useEffect(() => {
    const controller = new AbortController();
    let vigente = true;
    setError(false);
    api
      .get(URL, { params: mios ? { ...params, mios: true } : params, signal: controller.signal })
      .then(({ data: body }) => vigente && setData(body))
      .catch(() => vigente && setError(true));
    return () => {
      vigente = false;
      controller.abort();
    };
  }, [params, mios]);

  useEffect(() => {
    let vigente = true;
    setChats({});
    setChatsError(false);
    if (verChats && custIds) {
      pedirChats(custIds.split(',').map(Number))
        .then((encontrados) => vigente && setChats(encontrados))
        // The ranking still works without them; a quiet note says why the WhatsApp icons are missing.
        .catch(() => vigente && setChatsError(true));
    }
    return () => {
      vigente = false;
    };
  }, [verChats, custIds]);

  if (error) {
    return (
      <p role="alert" className={styles.message}>
        No se pudo cargar la vista de clientes. Probá de nuevo en un rato.
      </p>
    );
  }
  if (!data) return <p className={styles.message}>Cargando clientes…</p>;

  // The profit view computed (any figure sent), each figure by its own permission (`ocultas`, S3).
  const calculadas = data.rows.some((row) => PROFIT.some((key) => row[key] !== undefined && row[key] !== null));
  const todas = columnas({ costo, conIva, desde: data.datos_desde, conFicha: tienePermiso('clientes.ver') }).filter(
    (c) => !PROFIT.includes(c.key) || (calculadas && !ocultas.has(FIGURA[c.key])),
  );
  const [cliente, ...resto] = todas;
  // Widths only (the shared layout of Métricas / Tienda): which columns show stays the picker's choice below.
  const columnLayout = layoutView(
    layoutStore,
    todas,
    Object.fromEntries(resto.map((c) => [c.key, DEFAULT_VISIBLE.includes(c.key)])),
  );
  const shown = [cliente, ...resto.filter((c) => visibles.includes(c.key))].map((c) => ({
    ...c,
    resizable: true,
    minWidth: Math.max(c.minWidth ?? 0, MIN_RESIZE_WIDTH),
  }));
  const rows = ordenar(
    rankear(
      data.rows.map((row) => ({ ...row, key: row.cliente, chat_id: chats[custId(row.codigo)] ?? null })),
      conIva,
      rankingPor,
    ),
    sort,
    todas,
  );
  const detalle = abierto && rows.find((row) => row.key === abierto);
  const venta = data.rows.reduce((sum, row) => sum + (row[ventaKey(conIva)] ?? 0), 0);
  const unidades = data.rows.reduce((sum, row) => sum + (row.unidades ?? 0), 0);
  const cf = data.consumidor_final_operaciones;
  // A contact or vendedor saved in the detail: the row takes the customer's effective data the backend answered.
  const contacto = (key, datos) =>
    setData((prev) => ({
      ...prev,
      rows: prev.rows.map((row) =>
        row.cliente === key
          ? {
              ...row,
              telefonos: datos.telefonos,
              emails: datos.emails,
              vendedor_cliente: datos.vendedor,
              telefono: datos.telefonos[0]?.valor ?? null,
              email: datos.emails[0]?.valor ?? null,
            }
          : row,
      ),
    }));
  const toggle = (key) => setVisibles((prev) => (prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]));
  const onSort = (key) => {
    // Sorting by Venta or Unidades also says what the ranking is by; any other column keeps it.
    if (RANKING_POR.includes(key)) setRankingPor(key);
    setSort((prev) => ({ key, dir: prev.key === key ? (prev.dir === 'desc' ? 'asc' : 'desc') : typeof data.rows[0]?.[key] === 'string' ? 'asc' : 'desc' }));
  };

  return (
    <div className={styles.vista} data-clientes>
      <div className={styles.barra}>
        {/* Stat blocks like Métricas' KPI cards (owner 16/12): a small muted label over its figure. */}
        <section aria-label="Totales de clientes">
          <dl className={styles.totales}>
            <div className={styles.stat}>
              <dt className={styles.statLabel}>Clientes</dt>
              <dd className={styles.statValue}>{INT_FORMAT.format(data.rows.length)}</dd>
            </div>
            <div className={styles.stat}>
              <dt className={styles.statLabel}>{`Venta ${ivaTexto(conIva)}`}</dt>
              <dd className={styles.statValue}>{money(venta)}</dd>
            </div>
            <div className={styles.stat}>
              <dt className={styles.statLabel}>Unidades</dt>
              <dd className={styles.statValue}>{formatUnits(unidades)}</dd>
            </div>
          </dl>
        </section>
        <div className={styles.acciones}>
          {filtroMarcas && (
            <div role="group" aria-label="Filtrar el ranking por marca">
              <ProductFiltersPanel
                value={filtroMarcas.value}
                onChange={filtroMarcas.onChange}
                options={filtroMarcas.options}
                hideCategorias
                hideSubcategorias
                hidePm
              />
            </div>
          )}
          <label className={styles.mios} title="Los clientes cuyo vendedor es el vendedor de GBP vinculado a tu usuario">
            <input type="checkbox" checked={mios} onChange={(e) => setMios(e.target.checked)} />
            Mis clientes
          </label>
          <Selector columns={resto} visibles={visibles} onToggle={toggle} />
        </div>
      </div>
      {(marcasElegidas.length > 0 || cf > 0) && (
        <p className={styles.notas}>
          {marcasElegidas.length > 0 && <span>{`Solo compras de ${marcasElegidas.join(', ')}`}</span>}
          {cf > 0 && <span>{`Además ${INT_FORMAT.format(cf)} comprobantes a consumidor final (no son clientes)`}</span>}
        </p>
      )}
      {chatsError && (
        <p role="status" className={styles.aviso}>
          No se pudieron cargar los chats de WhatsApp: los clientes se ven sin su ícono.
        </p>
      )}
      {detalle && (
        <Detalle
          row={detalle}
          params={params}
          conIva={conIva}
          onClose={() => setAbierto(null)}
          onContacto={(datos) => contacto(detalle.cliente, datos)}
        />
      )}
      <TableShell
        columns={shown}
        columnWidths={columnLayout.widths}
        onColumnResize={columnLayout.resize}
        rows={rows}
        getRowKey={(row) => row.key}
        sort={sort}
        onSort={onSort}
        onRowClick={(row) => setAbierto((prev) => (prev === row.key ? null : row.key))}
        ariaLabel="Clientes"
        emptyMessage={
          mios
            ? 'No tenés clientes en el período. Tus clientes son los del vendedor de GBP vinculado a tu usuario (Admin > Usuarios).'
            : 'Sin clientes con ventas por fuera en el período'
        }
      />
    </div>
  );
}
