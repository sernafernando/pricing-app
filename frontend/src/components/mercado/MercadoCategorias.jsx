/**
 * MercadoCategorias — the "Categorías" tab of Mercado (handoffs/nubimetrics-plan.md PR6, owner L3 (c); API in
 * handoffs/nubimetrics-categorias-contrato.md): find a MercadoLibre leaf category, then its top-100 ranking by catalog,
 * listings, brands, sellers or official stores, in units or revenue, from Nubimetrics and approximate.
 *
 * A question Nubimetrics has not answered before costs 3 requests of the day's budget, a cached one costs nothing.
 * The ranking only names its rows, so our products are not marked in it (buscar 10/12: no reliable match). No
 * forecast or size: Nubimetrics refuses them to the company's B2C account (orchestrator 10/12).
 */
import { useEffect, useRef, useState } from 'react';
import { ArrowDown, ArrowLeft, ArrowUp, Info, Minus, RefreshCw, Search } from 'lucide-react';
import { nubimetricsAPI } from '../../services/api';
import { crecimiento, entero, mensajeDeError, mesesHasta, mesLargo, participacion, pesos } from './mercadoFormato';
import base from '../../pages/Mercado.module.css';
import styles from './MercadoCategorias.module.css';

const TEMAS = [
  { key: 'catalog', label: 'Catálogo' },
  { key: 'items', label: 'Publicaciones' },
  { key: 'brands', label: 'Marcas' },
  { key: 'seller', label: 'Vendedores' },
  { key: 'official_store', label: 'Tiendas oficiales' },
];
const TIPOS = [
  { key: 'si', label: 'Unidades' },
  { key: 'gmv', label: 'Facturación' },
];
const MESES_ELEGIBLES = 12;

function SinDatos({ motivo }) {
  return (
    <div className={base.sinDatos} role="status">
      <strong>Sin datos de mercado</strong>
      {motivo && <span>{motivo}</span>}
    </div>
  );
}

/**
 * One part's answer for `clave` (what was asked). `actualizar()` asks Nubimetrics again past the cache, once: the next
 * change of `clave` reads the cache as usual.
 */
function useParte(pedir, clave) {
  const [estado, setEstado] = useState({ datos: null, motivo: null, cargando: true });
  const [vuelta, setVuelta] = useState(0);
  const forzar = useRef(false);

  useEffect(() => {
    let vigente = true;
    const actualizar = forzar.current;
    forzar.current = false;
    setEstado((e) => ({ ...e, cargando: true }));
    pedir(actualizar)
      .then(({ data }) => vigente && setEstado({ datos: data, motivo: null, cargando: false }))
      .catch((error) => vigente && setEstado({ datos: null, motivo: mensajeDeError(error) || 'Nubimetrics no respondió.', cargando: false }));
    return () => {
      vigente = false;
    };
    // `pedir` is rebuilt every render; `clave` says what it asks.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [clave, vuelta]);

  const actualizar = () => {
    forzar.current = true;
    setVuelta((v) => v + 1);
  };
  return { ...estado, actualizar };
}

const conActualizar = (params, actualizar) => (actualizar ? { ...params, actualizar: true } : params);

function Datos({ datos, extra }) {
  return (
    <p className={base.resumen}>
      <Info size={16} aria-hidden="true" />
      <span>
        <strong>Aprox.</strong> {extra} · Datos del {new Date(datos.consultado_at).toLocaleString('es-AR')}
      </span>
    </p>
  );
}

function periodo(datos) {
  if (!datos.mes) return '';
  const pedido = datos.mes_pedido && datos.mes_pedido !== datos.mes ? ` (no había datos de ${mesLargo(datos.mes_pedido)})` : '';
  return `${mesLargo(datos.mes)}${pedido}`;
}

const TENDENCIAS = {
  sube: { Icono: ArrowUp, texto: 'sube', clase: 'sube' },
  baja: { Icono: ArrowDown, texto: 'baja', clase: 'baja' },
  igual: { Icono: Minus, texto: 'igual', clase: 'igual' },
};

/** The ranking position's trend (Nubimetrics' ranking_trend), not the growth's sign. */
function Tendencia({ valor }) {
  const t = TENDENCIAS[valor];
  if (!t) return <span className={base.secundario}>—</span>;
  return (
    <span role="img" aria-label={`Puesto: ${t.texto}`} title={`Puesto: ${t.texto}`} className={styles[t.clase]}>
      <t.Icono size={14} aria-hidden="true" />
    </span>
  );
}

function Opciones({ leyenda, opciones, valor, onChange, nombre }) {
  return (
    <fieldset className={styles.segmentos}>
      <legend className={styles.leyenda}>{leyenda}</legend>
      {opciones.map((o) => (
        <label key={o.key} className={valor === o.key ? styles.segmentoActivo : styles.segmento}>
          <input type="radio" name={nombre} value={o.key} checked={valor === o.key} onChange={() => onChange(o.key)} />
          {o.label}
        </label>
      ))}
    </fieldset>
  );
}

function Ranking({ categoria, registrar }) {
  const [tema, setTema] = useState('catalog');
  const [tipo, setTipo] = useState('si');
  const [mes, setMes] = useState('');
  const params = { tema, tipo, ...(mes ? { mes } : {}) };
  const parte = useParte((actualizar) => nubimetricsAPI.ranking(categoria.id, conActualizar(params, actualizar)), `${tema}|${tipo}|${mes}`);
  const [ultimoMes, setUltimoMes] = useState(null);
  // Braces: an arrow returning registrar's value would hand React the function as cleanup, which then asks again.
  useEffect(() => {
    registrar(parte.actualizar);
  });
  useEffect(() => {
    if (!ultimoMes && parte.datos?.mes) setUltimoMes(parte.datos.mes);
  }, [parte.datos, ultimoMes]);

  const { datos } = parte;
  const filas = datos?.filas ?? [];
  const meses = ultimoMes ? mesesHasta(ultimoMes, MESES_ELEGIBLES) : [];
  const porFacturacion = tipo === 'gmv';

  return (
    <>
      <div className={styles.controles}>
        <Opciones leyenda="Ranking de" opciones={TEMAS} valor={tema} onChange={setTema} nombre="tema" />
        <Opciones leyenda="Ordenado por" opciones={TIPOS} valor={tipo} onChange={setTipo} nombre="tipo" />
        <label className={base.campo}>
          <span>Mes</span>
          <select className={base.input} value={mes} onChange={(e) => setMes(e.target.value)}>
            <option value="">Último mes cerrado</option>
            {meses.map((m) => (
              <option key={m} value={m}>
                {mesLargo(m).replace(' de ', ' ').replace(/^./, (c) => c.toUpperCase())}
              </option>
            ))}
          </select>
        </label>
      </div>
      {parte.motivo && <SinDatos motivo={parte.motivo} />}
      {parte.cargando && !datos && <p className={base.secundario}>Consultando a Nubimetrics…</p>}
      {datos && (datos.sin_datos || filas.length === 0) && <SinDatos motivo={datos.sin_datos || 'Nubimetrics no tiene ranking para ese mes.'} />}
      {datos && filas.length > 0 && (
        <>
          <Datos datos={datos} extra={`${periodo(datos)} · Top ${entero(datos.total)}`} />
          <div className="table-container-tesla">
            <table className={`table-tesla striped ${base.tabla}`} aria-label={`Ranking de ${categoria.nombre}`}>
              <thead className="table-tesla-head">
                <tr>
                  <th className={base.num}>#</th>
                  <th>Nombre</th>
                  <th className={base.num}>Unidades/mes</th>
                  <th className={base.num}>Facturación</th>
                  <th className={base.num}>{porFacturacion ? 'Crec. facturación' : 'Crec. unidades'}</th>
                  <th>Puesto</th>
                  <th className={base.num}>Vendedores</th>
                  <th className={base.num}>Publicaciones</th>
                  <th className={base.num}>Participación</th>
                </tr>
              </thead>
              <tbody className="table-tesla-body">
                {filas.map((f) => (
                  <tr key={`${f.posicion}-${f.nombre}`}>
                    <td className={base.num}>{f.posicion}</td>
                    <td>
                      <span className={base.titulo} title={f.nombre}>
                        {f.nombre}
                      </span>
                      {(f.es_catalogo || f.full) && (
                        <span className={`${base.etiquetas} ${styles.etiquetasRanking}`}>
                          {f.es_catalogo && <span className={base.etiqueta}>Catálogo</span>}
                          {f.full && <span className={base.etiqueta}>Full</span>}
                        </span>
                      )}
                    </td>
                    <td className={base.num}>{entero(f.unidades)}</td>
                    <td className={`${base.num} ${base.nowrap}`}>{pesos(f.facturacion)}</td>
                    <td className={`${base.num} ${base.nowrap}`}>{crecimiento(porFacturacion ? f.crecimiento_facturacion : f.crecimiento_unidades)}</td>
                    <td>
                      <Tendencia valor={f.tendencia} />
                    </td>
                    <td className={base.num}>{entero(f.vendedores)}</td>
                    <td className={base.num}>{entero(f.publicaciones)}</td>
                    <td className={`${base.num} ${base.nowrap}`}>{participacion(f.participacion)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </>
  );
}

/** One category's ranking; Actualizar asks Nubimetrics again past the cache. */
function Categoria({ categoria, onVolver }) {
  const actualizar = useRef(null);
  return (
    <section className={styles.categoria} aria-label={categoria.nombre}>
      <div className={styles.categoriaHeader}>
        <div>
          <h2 className={styles.categoriaNombre}>{categoria.nombre}</h2>
          {categoria.ruta && <span className={base.secundario}>{categoria.ruta}</span>}
        </div>
        <div className={base.acciones}>
          <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={onVolver}>
            <ArrowLeft size={16} aria-hidden="true" /> Otra categoría
          </button>
          <button
            type="button"
            className="btn-tesla outline-subtle-primary sm"
            onClick={() => actualizar.current?.()}
            title="Vuelve a consultar a Nubimetrics aunque haya datos guardados (gasta pedidos del cupo)"
          >
            <RefreshCw size={16} aria-hidden="true" /> Actualizar
          </button>
        </div>
      </div>
      <Ranking
        categoria={categoria}
        registrar={(fn) => {
          actualizar.current = fn;
        }}
      />
    </section>
  );
}

export default function MercadoCategorias() {
  const [texto, setTexto] = useState('');
  const [buscado, setBuscado] = useState('');
  const [resultado, setResultado] = useState(null);
  const [motivo, setMotivo] = useState(null);
  const [aviso, setAviso] = useState(null);
  const [cargando, setCargando] = useState(false);
  const [elegida, setElegida] = useState(null);

  const buscar = async (event) => {
    event.preventDefault();
    const termino = texto.trim();
    if (termino.length < 2) {
      setAviso('Escribí al menos 2 letras del nombre de la categoría.');
      return;
    }
    setAviso(null);
    setCargando(true);
    setElegida(null);
    try {
      const { data } = await nubimetricsAPI.categorias({ buscar: termino });
      setResultado(data);
      setBuscado(termino);
      setMotivo(null);
    } catch (error) {
      setResultado(null);
      setMotivo(mensajeDeError(error) || 'Nubimetrics no respondió.');
    } finally {
      setCargando(false);
    }
  };

  if (elegida) return <Categoria categoria={elegida} onVolver={() => setElegida(null)} />;

  const categorias = resultado?.categorias ?? [];
  return (
    <div className={styles.buscador}>
      <div className={base.tarjeta}>
      <form className={base.form} onSubmit={buscar} role="search" aria-label="Buscar categorías">
        <label className={base.campo}>
          <span>Categoría</span>
          <input className={base.input} value={texto} onChange={(e) => setTexto(e.target.value)} placeholder="router" maxLength={60} />
        </label>
        <div className={base.acciones}>
          <button type="submit" className="btn-tesla primary sm" disabled={cargando} aria-label="Buscar categoría">
            <Search size={16} aria-hidden="true" /> {cargando ? 'Buscando…' : 'Buscar'}
          </button>
        </div>
      </form>
      {aviso && (
        <p className={base.aviso} role="alert">
          {aviso}
        </p>
      )}
      </div>
      {motivo && <SinDatos motivo={motivo} />}
      {resultado && categorias.length === 0 && (
        <div className={base.sinDatos} role="status">
          Ninguna categoría coincide con «{buscado}».
        </div>
      )}
      {categorias.length > 0 && (
        <>
          <Datos datos={resultado} extra="Unidades y ticket: promedio por mes de los últimos 12 meses cerrados" />
          <div className="table-container-tesla">
            <table className={`table-tesla striped ${base.tabla}`} aria-label="Categorías encontradas">
              <thead className="table-tesla-head">
                <tr>
                  <th>Categoría</th>
                  <th className={base.num}>Unidades/mes</th>
                  <th className={base.num}>Ticket promedio</th>
                  <th className={base.num}>Vendedores</th>
                  <th className={base.num}>Interanual</th>
                  <th className={base.num}>En el año</th>
                  <th aria-label="Acciones" />
                </tr>
              </thead>
              <tbody className="table-tesla-body">
                {categorias.map((c) => (
                  <tr key={c.id}>
                    <td>
                      <span className={base.fuerte}>{c.nombre}</span>
                      {c.ruta && <span className={`${base.secundario} ${styles.ruta}`}>{c.ruta}</span>}
                    </td>
                    <td className={base.num}>{entero(c.unidades)}</td>
                    <td className={`${base.num} ${base.nowrap}`}>{pesos(c.ticket_promedio)}</td>
                    <td className={base.num}>{entero(c.vendedores)}</td>
                    <td className={`${base.num} ${base.nowrap}`}>{crecimiento(c.crecimiento_interanual)}</td>
                    <td className={`${base.num} ${base.nowrap}`}>{crecimiento(c.crecimiento_anio)}</td>
                    <td>
                      <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={() => setElegida(c)} aria-label={`Ver ${c.nombre}`}>
                        Ver
                      </button>
                    </td>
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
