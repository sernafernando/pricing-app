/**
 * The "Mercado" tab of one of our products (handoffs/nubimetrics-plan.md PR4): on demand, the market for the same EAN
 * or model next to our stock and list price. Nubimetrics is asked only on "Buscar en el mercado" (a search already
 * made comes from the cache and costs nothing); any failure shows "Sin datos de mercado" with the reason. "Ver en
 * Mercado" opens the Mercado screen with the same search.
 */
import { useState } from 'react';
import { Search, Info, ExternalLink } from 'lucide-react';
import { nubimetricsAPI } from '../../services/api';
import {
  decimal,
  entero,
  mensajeDeError,
  modelosDelProducto,
  pesos,
  porMes,
  rangoPrecios,
  ventana,
} from './mercadoFormato';
import styles from './MercadoProducto.module.css';

const OTROS = 5;

function Dato({ etiqueta, children }) {
  return (
    <div>
      <dt>{etiqueta}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function EnElMercado({ modelos }) {
  const unidadesPorDia = modelos.reduce((total, m) => total + (m.unidades_por_dia ?? 0), 0);
  const precios = modelos.flatMap((m) => [m.precio_min, m.precio_max]).filter((p) => p !== null && p !== undefined);
  return (
    <section className={styles.bloque} aria-label="Este producto en el mercado">
      <h3 className={styles.bloqueTitulo}>
        En el mercado <span className={styles.aprox}>Aprox.</span>
      </h3>
      <p className={styles.modelos}>
        {modelos.map((m) => (
          <span key={m.modelo ?? '—'} className={styles.codigo}>
            {m.modelo || 'Sin modelo'}
          </span>
        ))}
      </p>
      <dl className={styles.datos}>
        <Dato etiqueta="Unidades/mes">{decimal(porMes(unidadesPorDia))}</Dato>
        <Dato etiqueta="En la ventana">{entero(modelos.reduce((t, m) => t + (m.unidades ?? 0), 0))}</Dato>
        <Dato etiqueta="Precio">
          {precios.length ? rangoPrecios(Math.min(...precios), Math.max(...precios)) : '—'}
        </Dato>
        {modelos.length === 1 && <Dato etiqueta="Mediana">{pesos(modelos[0].precio_mediana)}</Dato>}
        <Dato etiqueta="Publicaciones">{entero(modelos.reduce((t, m) => t + m.publicaciones, 0))}</Dato>
        <Dato etiqueta="Vendedores">{entero(modelos.reduce((t, m) => t + m.vendedores, 0))}</Dato>
      </dl>
    </section>
  );
}

function OtrosModelos({ modelos }) {
  return (
    <div className="table-container-tesla">
      <table className={`table-tesla striped ${styles.tabla}`} aria-label="Modelos que más venden">
        <thead className="table-tesla-head">
          <tr>
            <th>Modelo / EAN</th>
            <th className={styles.num}>Unidades/mes</th>
            <th>Precio</th>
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
              <td className={styles.num}>{decimal(porMes(m.unidades_por_dia))}</td>
              <td className={styles.nowrap}>{rangoPrecios(m.precio_min, m.precio_max)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/**
 * @param {object} props
 * @param {string|null} props.ean Our EAN (the ERP code).
 * @param {string|null} props.modelo Our model (manufacturer code).
 * @param {string|null} props.nombre Our product name, the search when there is no model.
 * @param {string|null} props.marca
 * @param {number|null} props.stock
 * @param {number|null} props.precioLista Our ML list price.
 */
export default function MercadoProducto({ ean, modelo, nombre, marca, stock, precioLista }) {
  const [form, setForm] = useState({ titulo: (modelo || nombre || '').slice(0, 100), marca: marca || '' });
  const [datos, setDatos] = useState(null);
  const [motivo, setMotivo] = useState(null);
  const [aviso, setAviso] = useState(null);
  const [cargando, setCargando] = useState(false);

  const titulo = form.titulo.trim();
  const params = { titulo, ...(form.marca.trim() ? { marca: form.marca.trim() } : {}) };
  const producto = [ean && `el EAN ${ean}`, modelo && `el modelo ${modelo}`].filter(Boolean).join(' ni ');

  const buscar = async (event) => {
    event.preventDefault();
    if (titulo.length < 2) {
      setAviso('Escribí al menos 2 letras del título.');
      return;
    }
    setAviso(null);
    setCargando(true);
    try {
      const { data } = await nubimetricsAPI.mercado(params);
      if (!data?.modelos?.length && !data?.publicaciones?.length) {
        // Nothing to compare: no empty table, the same "Sin datos de mercado" as any other case without data.
        setDatos(null);
        setMotivo(`No hay publicaciones para ${producto || 'esta búsqueda'}. Probá otro título o la marca.`);
        return;
      }
      setDatos(data);
      setMotivo(null);
    } catch (error) {
      setDatos(null);
      setMotivo(mensajeDeError(error) || 'Nubimetrics no respondió.');
    } finally {
      setCargando(false);
    }
  };

  const cambiar = (campo) => (event) => setForm((actual) => ({ ...actual, [campo]: event.target.value }));
  const nuestros = datos ? modelosDelProducto(datos.modelos, { ean, modelo }) : [];
  const rango = datos && ventana(datos.desde, datos.hasta, datos.dias);

  return (
    <div className={styles.panel}>
      <form className={styles.form} onSubmit={buscar} noValidate>
        <label className={styles.campo}>
          <span>Título</span>
          <input className={styles.input} value={form.titulo} onChange={cambiar('titulo')} maxLength={100} />
        </label>
        <label className={styles.campo}>
          <span>Marca</span>
          <input className={styles.input} value={form.marca} onChange={cambiar('marca')} maxLength={60} />
        </label>
        <div className={styles.acciones}>
          <button type="submit" className="btn-tesla outline-subtle-primary sm" disabled={cargando}>
            <Search size={16} aria-hidden="true" /> {cargando ? 'Buscando…' : 'Buscar en el mercado'}
          </button>
          <a className="btn-tesla ghost sm" href={`/mercado?${new URLSearchParams(params)}`}>
            <ExternalLink size={16} aria-hidden="true" /> Ver en Mercado
          </a>
        </div>
      </form>
      <p className={styles.nota}>
        Datos de Nubimetrics: se piden solo al tocar Buscar, y repetir una búsqueda no gasta cupo.
      </p>
      {aviso && (
        <p className={styles.aviso} role="alert">
          {aviso}
        </p>
      )}

      {motivo && (
        <div className={styles.sinDatos} role="status">
          <strong>Sin datos de mercado</strong>
          <span>{motivo}</span>
        </div>
      )}

      {datos && (
        <>
          <p className={styles.resumen}>
            <Info size={16} aria-hidden="true" />
            <span>
              <strong>Aprox.</strong>
              {rango ? ` Ventana ${rango}` : ''} · {entero(datos.total_publicaciones)} publicaciones en la búsqueda
            </span>
          </p>
          <div className={styles.comparacion}>
            <section className={styles.bloque} aria-label="Nosotros">
              <h3 className={styles.bloqueTitulo}>Nosotros</h3>
              <dl className={styles.datos}>
                <Dato etiqueta="Stock">{entero(stock)}</Dato>
                <Dato etiqueta="Precio lista ML">{pesos(precioLista)}</Dato>
              </dl>
            </section>
            {nuestros.length > 0 && <EnElMercado modelos={nuestros} />}
          </div>
          {nuestros.length === 0 && (
            <>
              <p className={styles.sinCoincidencia}>
                Ningún modelo del mercado coincide con {producto || 'este producto'} en esta búsqueda. Probá
                otro título o la marca. Los que más venden:
              </p>
              <OtrosModelos modelos={datos.modelos.slice(0, OTROS)} />
            </>
          )}
        </>
      )}
    </div>
  );
}
