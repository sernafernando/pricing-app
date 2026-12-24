/**
 * Mercado (handoffs/nubimetrics-plan.md PR2, owner L1-L3 (a)): how a product moves in the whole MercadoLibre market,
 * including products we do not sell, from Nubimetrics' estimates.
 *
 * Search by title words + brand (+ leaf category) → a summary per model (units/month, price range, sellers, gtins)
 * and every matching listing (units, price, seller, catalog/Full, model/gtin). Every figure is labeled approximate
 * with its window. When Nubimetrics is off, out of budget or refuses (L7: the account can be cut without notice),
 * the screen says "Sin datos de mercado" and why, never a broken page. Admins (`nubimetrics.config`) also get the
 * integration's panel: switch, budgets, usage per day and the limit Nubimetrics stated.
 *
 * Two tabs: Por producto (above) and Por categoría (PR6, use (c): a category's top-100 ranking). The product search
 * stays mounted while the other tab is open, so its results survive the switch. `?vista=categorias` opens the second.
 */
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Search, RefreshCw, Info } from 'lucide-react';
import { nubimetricsAPI } from '../services/api';
import { usePermisos } from '../contexts/PermisosContext';
import MercadoEstado from '../components/mercado/MercadoEstado';
import MercadoCategorias from '../components/mercado/MercadoCategorias';
import {
  decimal,
  entero,
  mensajeDeError,
  pesos,
  porMes,
  rangoPrecios,
  ventana,
} from '../components/mercado/mercadoFormato';
import PhoneTable from '../components/kit/PhoneTable';
import styles from './Mercado.module.css';
import phone from '../styles/phone.module.css';

const VACIO = { titulo: '', marca: '', categoria: '' };

/** The search a product's "Ver en Mercado" link brings (?titulo&marca&categoria); nothing is asked until Buscar. */
function busquedaDeLaUrl() {
  const params = new URLSearchParams(window.location.search);
  return Object.fromEntries(Object.keys(VACIO).map((campo) => [campo, params.get(campo) ?? '']));
}
const CATEGORIA = /^MLA\d{1,12}$/i;

const VISTAS = [
  { key: 'productos', label: 'Por producto' },
  { key: 'categorias', label: 'Por categoría' },
];
const vistaDeLaUrl = () => (new URLSearchParams(window.location.search).get('vista') === 'categorias' ? 'categorias' : 'productos');

function SinDatos({ motivo }) {
  return (
    <div className={styles.sinDatos} role="status">
      <strong>Sin datos de mercado</strong>
      {motivo && <span>{motivo}</span>}
    </div>
  );
}

/** Whether we sell a market model: ours links to its product in Publicaciones ML (panel with its ficha), for who sees
 * Productos; otherwise our code. `sinSaber`: no model matched ours, which is also what a failed read of our side
 * answers, so it never claims we do not sell them. */
function Nosotros({ nuestro, verProductos, sinSaber }) {
  if (sinSaber) return <span className={styles.secundario}>No pudimos saber cuáles vendemos</span>;
  if (!nuestro) return <span className={styles.secundario}>No lo vendemos</span>;
  if (!verProductos) return <span className={styles.nuestro}>Lo vendemos · {nuestro.codigo}</span>;
  return (
    <Link
      className={styles.nuestro}
      to={`/ml-publicaciones?vista=producto&prod=${nuestro.item_id}`}
      title={nuestro.descripcion || undefined}
    >
      Lo vendemos · {nuestro.codigo}
    </Link>
  );
}

function Modelos({ modelos, conNuestro = false, verProductos = false, sinSaber = false }) {
  return (
    <PhoneTable className="table-container-tesla">
      <table className={`table-tesla striped ${styles.tabla}`} aria-label="Resumen por modelo">
        <thead className="table-tesla-head">
          <tr>
            <th>Modelo / EAN</th>
            {conNuestro && <th>Nosotros</th>}
            <th className={styles.num}>Unidades/mes</th>
            <th className={styles.num} title="Unidades vendidas en toda la ventana que mide Nubimetrics">
              En la ventana
            </th>
            <th>Precio</th>
            <th className={styles.num}>Mediana</th>
            <th className={styles.num} title="Publicaciones">
              Publ.
            </th>
            <th className={styles.num} title="Vendedores">
              Vend.
            </th>
          </tr>
        </thead>
        <tbody className="table-tesla-body">
          {modelos.map((m) => (
            <tr key={m.modelo ?? '—'}>
              <td>
                <span className={styles.fuerte}>{m.modelo || 'Sin modelo'}</span>
                {m.gtins.map((g) => (
                  <span key={g} className={styles.codigo}>
                    {g}
                  </span>
                ))}
              </td>
              {conNuestro && (
                <td className={styles.nowrap}>
                  <Nosotros nuestro={m.nuestro} verProductos={verProductos} sinSaber={sinSaber} />
                </td>
              )}
              <td className={styles.num}>{decimal(porMes(m.unidades_por_dia))}</td>
              <td className={styles.num}>{entero(m.unidades)}</td>
              <td className={styles.nowrap}>{rangoPrecios(m.precio_min, m.precio_max)}</td>
              <td className={styles.num}>{pesos(m.precio_mediana)}</td>
              <td className={styles.num}>{m.publicaciones}</td>
              <td className={styles.num}>{m.vendedores}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </PhoneTable>
  );
}

function Publicaciones({ publicaciones }) {
  return (
    <PhoneTable className="table-container-tesla">
      <table className={`table-tesla striped ${styles.tabla}`} aria-label="Publicaciones del mercado">
        <thead className="table-tesla-head">
          <tr>
            <th>Publicación</th>
            <th>Vendedor</th>
            <th className={styles.num}>Unidades/mes</th>
            <th className={styles.num} title="Unidades vendidas en toda la ventana que mide Nubimetrics">
              En la ventana
            </th>
            <th className={styles.num}>Precio</th>
            <th>Tipo</th>
            <th>Modelo / EAN</th>
          </tr>
        </thead>
        <tbody className="table-tesla-body">
          {publicaciones.map((p, i) => (
            <tr key={`${p.titulo}-${p.vendedor}-${i}`}>
              <td className={styles.titulo}>
                <span title={p.titulo}>{p.titulo}</span>
                {p.categoria && <span className={styles.secundario}>{p.categoria}</span>}
              </td>
              <td>{p.vendedor || '—'}</td>
              <td className={styles.num}>{decimal(porMes(p.unidades_por_dia))}</td>
              <td className={styles.num}>{entero(p.unidades)}</td>
              <td className={styles.num}>{pesos(p.precio)}</td>
              <td className={styles.etiquetas}>
                {p.catalogo && <span className={styles.etiqueta}>Catálogo</span>}
                {p.full && <span className={styles.etiqueta}>Full</span>}
                {!p.catalogo && !p.full && '—'}
              </td>
              <td>
                {p.modelo || '—'}
                {p.gtin && <span className={styles.codigo}>{p.gtin}</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </PhoneTable>
  );
}

export default function Mercado() {
  const { tienePermiso } = usePermisos();
  const [form, setForm] = useState(busquedaDeLaUrl);
  const [datos, setDatos] = useState(null);
  const [motivo, setMotivo] = useState(null);
  const [aviso, setAviso] = useState(null);
  const [cargando, setCargando] = useState(false);
  const [soloNoVendidos, setSoloNoVendidos] = useState(false);
  const [vista, setVista] = useState(vistaDeLaUrl);

  // Use (a): which models we sell (`nuestro`, read live by the backend by EAN/model). An answer without it says
  // nothing either way, so neither the column nor the filter shows.
  const conNuestro = Boolean(datos?.modelos.some((m) => 'nuestro' in m));
  // The backend answers nuestro = null for every model when it cannot read our side: with no match at all the screen
  // cannot tell that from "we sell none", so it says it could not tell and offers no filter.
  const sinSaber = conNuestro && datos.modelos.every((m) => !m.nuestro);
  const nuestros = new Set(conNuestro ? datos.modelos.filter((m) => m.nuestro).map((m) => m.modelo) : []);
  const filtrar = conNuestro && !sinSaber && soloNoVendidos;
  const modelos = datos ? datos.modelos.filter((m) => !filtrar || !m.nuestro) : [];
  const publicaciones = datos ? datos.publicaciones.filter((p) => !filtrar || !nuestros.has(p.modelo)) : [];
  const noVendidos = conNuestro ? datos.modelos.filter((m) => !m.nuestro).length : 0;

  const cambiar = (campo) => (event) => setForm((actual) => ({ ...actual, [campo]: event.target.value }));

  const buscar = async (actualizar = false) => {
    const titulo = form.titulo.trim();
    const categoria = form.categoria.trim();
    if (titulo.length < 2) {
      setAviso('Escribí al menos 2 letras del título.');
      return;
    }
    if (categoria && !CATEGORIA.test(categoria)) {
      setAviso('La categoría es un código como MLA430901.');
      return;
    }
    setAviso(null);
    setCargando(true);
    try {
      const params = { titulo };
      if (form.marca.trim()) params.marca = form.marca.trim();
      if (categoria) params.categoria = categoria;
      if (actualizar) params.actualizar = true;
      const { data } = await nubimetricsAPI.mercado(params);
      setDatos(data);
      setMotivo(null);
    } catch (error) {
      setDatos(null);
      setMotivo(mensajeDeError(error) || 'Nubimetrics no respondió.');
    } finally {
      setCargando(false);
    }
  };

  const enviar = (event) => {
    event.preventDefault();
    buscar(false);
  };

  const rango = datos && ventana(datos.desde, datos.hasta, datos.dias);

  return (
    <div className={`${styles.page} ${phone.screen}`}>
      <header className={styles.header}>
        <h1 className={styles.title}>Mercado</h1>
        <p className={styles.description}>
          Cuánto vende todo MercadoLibre de un producto o de una categoría, aunque no lo vendamos: unidades, precios y
          vendedores según Nubimetrics. Las cifras son aproximadas.
        </p>
        <div role="tablist" aria-label="Buscar por" className={styles.vistas}>
          {VISTAS.map((v) => (
            <button
              key={v.key}
              type="button"
              role="tab"
              id={`mercado-tab-${v.key}`}
              aria-selected={vista === v.key}
              aria-controls={`mercado-panel-${v.key}`}
              className={vista === v.key ? styles.vistaActiva : styles.vista}
              onClick={() => setVista(v.key)}
            >
              {v.label}
            </button>
          ))}
        </div>
      </header>

      {/* Rendered only while open (it asks nothing until a search): a hidden panel would still carry its label. */}
      {vista === 'categorias' && (
        <div role="tabpanel" id="mercado-panel-categorias" aria-labelledby="mercado-tab-categorias">
          <MercadoCategorias />
        </div>
      )}

      <div
        role="tabpanel"
        id="mercado-panel-productos"
        aria-labelledby="mercado-tab-productos"
        hidden={vista !== 'productos'}
        className={styles.panelProductos}
      >
        <div className={styles.tarjeta}>
          <form className={styles.form} onSubmit={enviar} role="search" aria-label="Buscar en el mercado">
            <label className={styles.campo}>
              <span>Título</span>
              <input
                className={styles.input}
                value={form.titulo}
                onChange={cambiar('titulo')}
                placeholder="hex s"
                maxLength={100}
                required
              />
            </label>
            <label className={styles.campo}>
              <span>Marca</span>
              <input
                className={styles.input}
                value={form.marca}
                onChange={cambiar('marca')}
                placeholder="Mikrotik"
                maxLength={60}
              />
            </label>
            <label className={styles.campo}>
              <span>Categoría (opcional)</span>
              <input
                className={styles.input}
                value={form.categoria}
                onChange={cambiar('categoria')}
                placeholder="MLA430901"
                maxLength={20}
              />
            </label>
            <div className={styles.acciones}>
              <button type="submit" className="btn-tesla primary sm" disabled={cargando}>
                <Search size={16} aria-hidden="true" /> {cargando ? 'Buscando…' : 'Buscar'}
              </button>
              {datos && (
                <button
                  type="button"
                  className="btn-tesla outline-subtle-primary sm"
                  onClick={() => buscar(true)}
                  disabled={cargando}
                  title="Vuelve a consultar si los datos tienen más de una hora"
                >
                  <RefreshCw size={16} aria-hidden="true" /> Actualizar
                </button>
              )}
            </div>
          </form>
          {aviso && (
            <p className={styles.aviso} role="alert">
              {aviso}
            </p>
          )}
        </div>

      <section className={styles.resultados} aria-live="polite">
        {motivo && <SinDatos motivo={motivo} />}
        {datos && datos.publicaciones.length === 0 && (
          <SinDatos motivo="Nubimetrics no encontró publicaciones con esa búsqueda." />
        )}
        {datos && datos.publicaciones.length > 0 && (
          <>
            <p className={styles.resumen}>
              <Info size={16} aria-hidden="true" />
              <span>
                <strong>Aprox.</strong> {rango ? `Ventana ${rango}` : 'Sin ventana informada'} ·{' '}
                {entero(datos.total_publicaciones)} publicaciones en total, se muestran las {datos.publicaciones.length}{' '}
                que más venden · Datos del {new Date(datos.obtenido_en).toLocaleString('es-AR')}
              </span>
            </p>
            {conNuestro && !sinSaber && (
              <div className={styles.filtroNuestros}>
                <label>
                  <input type="checkbox" checked={soloNoVendidos} onChange={(e) => setSoloNoVendidos(e.target.checked)} />
                  Solo los que no vendemos
                </label>
                <span>
                  {noVendidos} de {datos.modelos.length} modelos no los vendemos
                </span>
              </div>
            )}
            {filtrar && modelos.length === 0 ? (
              <p className={styles.secundario}>Vendemos todos los modelos de esta búsqueda.</p>
            ) : (
              <>
                <h2 className={styles.subtitulo}>Por modelo</h2>
                <Modelos
                  modelos={modelos}
                  conNuestro={conNuestro}
                  verProductos={tienePermiso('productos.ver')}
                  sinSaber={sinSaber}
                />
                <h2 className={styles.subtitulo}>Publicaciones</h2>
                <Publicaciones publicaciones={publicaciones} />
              </>
            )}
          </>
        )}
      </section>
      </div>

      {/* Below the tabs' content, so the tabs stay next to what they switch. */}
      {tienePermiso('nubimetrics.config') && <MercadoEstado />}
    </div>
  );
}
