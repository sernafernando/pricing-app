import { Fragment, useCallback, useEffect, useState } from 'react';
import { Printer, RefreshCw, ChevronDown, ChevronRight } from 'lucide-react';
import api from '../services/api';
import { printZpl } from '../services/zebraPrint';
import styles from './TabEtiquetasML.module.css';
import {
  DOMICILIOS,
  TAMANOS,
  TIPOS_CON_ZONA,
  ZONAS,
  agrupar,
  domicilioLabel,
  unidades,
  zonaLabel,
} from './etiquetasMlGrupos';

const TIPOS = [
  { key: '', label: 'Todos' },
  { key: 'flex', label: 'Flex' },
  { key: 'turbo', label: 'Turbo' },
  { key: 'colecta', label: 'Colecta' },
];

function resumenCarga(r) {
  const partes = [];
  if (r.flex) partes.push(`Envíos Flex: ${r.flex.nuevas} nuevas, ${r.flex.duplicadas} ya estaban`);
  if (r.colecta) partes.push(`Colecta: ${r.colecta.nuevas} nuevas, ${r.colecta.duplicadas} ya estaban`);
  return partes.join(' · ');
}

export default function TabEtiquetasML() {
  const [envios, setEnvios] = useState([]);
  const [tipo, setTipo] = useState('');
  const [tamano, setTamano] = useState('');
  const [domicilio, setDomicilio] = useState('');
  const [zonaElegida, setZona] = useState('');
  const [agruparZonaElegido, setAgruparZona] = useState(false);
  const [agruparDomicilio, setAgruparDomicilio] = useState(false);
  const [incluirImpresos, setIncluirImpresos] = useState(false);
  const [loading, setLoading] = useState(false);
  const [imprimiendo, setImprimiendo] = useState(false);
  const [seleccion, setSeleccion] = useState(new Set());
  const [abiertos, setAbiertos] = useState(new Set());
  const [mensaje, setMensaje] = useState(null);

  // Zone (cordón) only exists for Flex and Turbo: with any other method its filter and grouping are off and hidden.
  const conZona = TIPOS_CON_ZONA.includes(tipo);
  const zona = conZona ? zonaElegida : '';
  const agruparZona = conZona && agruparZonaElegido;

  const cargar = useCallback(async () => {
    setLoading(true);
    try {
      const params = { incluir_impresos: incluirImpresos };
      if (tipo) params.tipo = tipo;
      if (tamano) params.tamano = tamano;
      if (domicilio) params.domicilio = domicilio;
      if (zona) params.zona = zona;
      const { data } = await api.get('/preparacion/etiquetas-ml', { params });
      setEnvios(data);
      setSeleccion(new Set());
    } catch (err) {
      setMensaje({ tipo: 'error', texto: err.response?.data?.detail || 'No se pudo cargar la lista' });
    } finally {
      setLoading(false);
    }
  }, [tipo, tamano, domicilio, zona, incluirImpresos]);

  useEffect(() => {
    cargar();
  }, [cargar]);

  const imprimir = async (ids, nombre) => {
    if (ids.length === 0) return;
    setImprimiendo(true);
    setMensaje(null);
    try {
      const { data } = await api.post('/preparacion/etiquetas-ml/imprimir', { shipment_ids: ids });
      if (data.zpl) await printZpl(data.zpl, nombre);
      const lineas = [`Impresas: ${data.impresos.length} de ${ids.length}`];
      if (data.carga_activa && !data.carga_omitida) {
        const carga = resumenCarga(data);
        if (carga) lineas.push(`Cargadas → ${carga}`);
      }
      if (data.carga_omitida) lineas.push(data.carga_omitida);
      data.errores.forEach((e) => lineas.push(`${e.shipment_id}: ${e.error}`));
      setMensaje({ tipo: data.errores.length || data.carga_omitida ? 'aviso' : 'ok', texto: lineas.join('\n') });
      await cargar();
    } catch (err) {
      setMensaje({ tipo: 'error', texto: err.response?.data?.detail || 'No se pudo imprimir' });
    } finally {
      setImprimiendo(false);
    }
  };

  const alternar = (setter, key) =>
    setter((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  const grupos = agrupar(envios, { zona: agruparZona, domicilio: agruparDomicilio });
  const idsDe = (lista) => lista.map((e) => e.shipment_id);

  const productosDe = (t, g) =>
    g.productos.map((p) => {
      const clave = `${t.key}:${g.key}:${p.key}`;
      const abierto = abiertos.has(clave);
      return (
        <div key={p.key} className={styles.producto}>
          <div className={styles.productoFila}>
            <button
              className={styles.expandir}
              onClick={() => alternar(setAbiertos, clave)}
              aria-expanded={abierto}
              aria-label={`Ver envíos de ${p.nombre}`}
            >
              {abierto ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
            </button>
            <span className={styles.productoNombre}>{p.nombre}</span>
            <span className={styles.conteo}>
              {p.envios.length} envíos · {unidades(p.envios)} u.
            </span>
            <button
              className={styles.boton}
              onClick={() => imprimir(idsDe(p.envios), `producto-${p.key}`)}
              disabled={imprimiendo}
            >
              <Printer size={14} /> Imprimir producto
            </button>
          </div>
          {abierto && (
            <ul className={styles.envios}>
              {p.envios.map((e) => (
                <li key={e.shipment_id}>
                  <label className={styles.check}>
                    <input
                      type="checkbox"
                      checked={seleccion.has(e.shipment_id)}
                      onChange={() => alternar(setSeleccion, e.shipment_id)}
                      aria-label={`Seleccionar envío ${e.shipment_id}`}
                    />
                    {e.shipment_id}
                  </label>
                  <span className={styles.tipo}>{e.tipo}</span>
                  <span className={styles.tipo}>{domicilioLabel(e.domicilio ?? 'sin_dato')}</span>
                  {e.zona && <span className={styles.tipo}>{zonaLabel(e.zona)}</span>}
                  {e.impreso && <span className={styles.impreso}>Impreso</span>}
                  <span className={styles.detalle}>
                    {e.productos.map((x) => `${x.cantidad} × ${x.codigo}`).join(', ')}
                  </span>
                  <button
                    className={styles.boton}
                    onClick={() => imprimir([e.shipment_id], e.shipment_id)}
                    disabled={imprimiendo}
                    aria-label={`Imprimir envío ${e.shipment_id}`}
                  >
                    <Printer size={14} />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      );
    });

  return (
    <div className={styles.container}>
      <div className={styles.controles}>
        <div className={styles.segmentos} role="group" aria-label="Tipo de envío">
          {TIPOS.map((t) => (
            <button
              key={t.key || 'todos'}
              className={`${styles.segmento} ${tipo === t.key ? styles.segmentoActivo : ''}`}
              onClick={() => setTipo(t.key)}
            >
              {t.label}
            </button>
          ))}
        </div>
        <select value={tamano} onChange={(e) => setTamano(e.target.value)} aria-label="Tamaño" className={styles.select}>
          <option value="">Todos los tamaños</option>
          {TAMANOS.map((t) => (
            <option key={t.key} value={t.key}>{t.label}</option>
          ))}
        </select>
        <select
          value={domicilio}
          onChange={(e) => setDomicilio(e.target.value)}
          aria-label="Tipo de domicilio"
          className={styles.select}
        >
          <option value="">Todos los domicilios</option>
          {DOMICILIOS.map((d) => (
            <option key={d.key} value={d.key}>{d.label}</option>
          ))}
        </select>
        {conZona && (
          <select value={zona} onChange={(e) => setZona(e.target.value)} aria-label="Zona" className={styles.select}>
            <option value="">Todas las zonas</option>
            {ZONAS.map((z) => (
              <option key={z.key} value={z.key}>{z.label}</option>
            ))}
          </select>
        )}
        {conZona && (
          <button
            className={`${styles.boton} ${agruparZona ? styles.segmentoActivo : ''}`}
            aria-pressed={agruparZona}
            onClick={() => setAgruparZona(!agruparZona)}
          >
            Agrupar por zona
          </button>
        )}
        <button
          className={`${styles.boton} ${agruparDomicilio ? styles.segmentoActivo : ''}`}
          aria-pressed={agruparDomicilio}
          onClick={() => setAgruparDomicilio(!agruparDomicilio)}
        >
          Agrupar por tipo
        </button>
        <label className={styles.check}>
          <input type="checkbox" checked={incluirImpresos} onChange={(e) => setIncluirImpresos(e.target.checked)} />
          Incluir ya impresos
        </label>
        <button className={styles.boton} onClick={cargar} disabled={loading}>
          <RefreshCw size={14} /> Actualizar
        </button>
        <button
          className={styles.botonPrimario}
          onClick={() => imprimir([...seleccion], 'seleccion')}
          disabled={imprimiendo || seleccion.size === 0}
        >
          <Printer size={14} /> Imprimir seleccionadas ({seleccion.size})
        </button>
      </div>

      {mensaje && (
        <div className={`${styles.mensaje} ${styles[mensaje.tipo]}`} role="status">
          {mensaje.texto}
        </div>
      )}

      {!loading && grupos.length === 0 && <p className={styles.vacio}>No hay etiquetas para imprimir.</p>}

      {grupos.map((t) => (
        <section key={t.key} className={styles.tamano} aria-label={t.label}>
          <header className={styles.tamanoHeader}>
            <h3>
              {t.label} <span className={styles.conteo}>· {t.envios.length} envíos · {unidades(t.envios)} u.</span>
            </h3>
            <button
              className={styles.botonPrimario}
              onClick={() => imprimir(idsDe(t.envios), `lote-${t.key}`)}
              disabled={imprimiendo}
            >
              <Printer size={14} /> Imprimir lote {t.label.toLowerCase()}
            </button>
          </header>
          {t.subgrupos.map((g) =>
            g.label === null ? (
              <Fragment key={g.key || 'todos'}>{productosDe(t, g)}</Fragment>
            ) : (
              <section key={g.key} className={styles.subgrupo} aria-label={`${t.label} · ${g.label}`}>
                <header className={styles.subgrupoHeader}>
                  <h4>
                    {g.label} <span className={styles.conteo}>· {g.envios.length} envíos · {unidades(g.envios)} u.</span>
                  </h4>
                  <button
                    className={styles.boton}
                    onClick={() => imprimir(idsDe(g.envios), `lote-${t.key}-${g.key.replace(/\|/g, '-')}`)}
                    disabled={imprimiendo}
                  >
                    <Printer size={14} /> Imprimir lote {g.label.toLowerCase()}
                  </button>
                </header>
                {productosDe(t, g)}
              </section>
            ),
          )}
        </section>
      ))}
    </div>
  );
}
