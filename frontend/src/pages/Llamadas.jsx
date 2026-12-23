import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { AlertTriangle, ArrowDown, ArrowLeftRight, ArrowUp, Download, PhoneIncoming, PhoneOutgoing, Play } from 'lucide-react';
import api from '../services/api';
import { usePermisos } from '../contexts/PermisosContext';
import DateRangeFilter from '../components/DateRangeFilter';
import Pagination from '../components/kit/Pagination';
import Reproductor from '../components/llamadas/Reproductor';
import { VincularCliente, VincularInterno } from '../components/llamadas/Vincular';
import { dia, DIRECCIONES, duracion, fecha, fechaHora, hora, RESULTADOS } from '../components/llamadas/formato';
import { errorApi } from '../components/mail/errorApi';
import { businessToday, calcularRangoPreset } from '../utils/dateRangePresets';
import styles from '../components/llamadas/Llamadas.module.css';

const REFRESCO_MS = 60_000;
// A longer period is not read again by itself: the whole history takes the server a couple of seconds each time.
const MAX_DIAS_REFRESCO = 93;
const esLargo = ({ desde, hasta }) => (Date.parse(hasta) - Date.parse(desde)) / 86_400_000 + 1 > MAX_DIAS_REFRESCO;
const ICONOS = { entrante: PhoneIncoming, saliente: PhoneOutgoing, interna: ArrowLeftRight };
const MINIMOS = [
  { valor: '', nombre: 'Cualquiera' },
  { valor: '30', nombre: '30 segundos o más' },
  { valor: '60', nombre: '1 minuto o más' },
  { valor: '300', nombre: '5 minutos o más' },
  { valor: '600', nombre: '10 minutos o más' },
];
const SIN_FILTRO = { direccion: '', quien: '', resultado: '', minimo_seg: '', grabada: false };

/** The request's parameters: only the filters that say something; a search needs 3 characters. */
const parametros = (rango, filtro, q) => {
  const params = { desde: rango.desde, hasta: rango.hasta };
  Object.entries(filtro).forEach(([clave, valor]) => {
    if (valor) params[clave] = valor;
  });
  if (q.trim().length >= 3) params.q = q.trim();
  return params;
};

function Opciones({ etiqueta, valor, onChange, children }) {
  return (
    <label className={styles.campo}>
      {etiqueta}
      <select className={styles.select} value={valor} onChange={(e) => onChange(e.target.value)}>
        {children}
      </select>
    </label>
  );
}

function Estado({ actualizacion, largo }) {
  const { leido_hasta: leido, detenida, cada_minutos: cada, diferencias } = actualizacion;
  return (
    <>
      {detenida && (
        <p role="alert" className={styles.detenida}>
          <AlertTriangle size={16} aria-hidden="true" />
          <span>
            {`Lectura detenida desde ${fecha(leido) === fecha(new Date()) ? 'las' : `el ${fecha(leido)} a las`} ${hora(leido)}. Las llamadas posteriores todavía no aparecen.`}
          </span>
        </p>
      )}
      <p className={styles.nota}>
        {largo
          ? `Las llamadas nuevas se leen de Anura cada ${cada} minutos. En períodos de más de 3 meses la lista no se actualiza sola.`
          : `Las llamadas nuevas se leen de Anura cada ${cada} minutos y aparecen solas.`}
        {leido && !detenida && ` Última lectura: ${hora(leido)}.`}
      </p>
      {diferencias.length > 0 && (
        <p className={styles.aviso}>
          <AlertTriangle size={14} aria-hidden="true" />
          <span>
            {'Días en que la cantidad de registros no coincide con el informe de Anura: '}
            {diferencias.map((d) => `${dia(d.dia)} (Anura ${d.anura}, Pricing ${d.pricing})`).join(', ')}.
          </span>
        </p>
      )}
    </>
  );
}

function Totales({ totales }) {
  const datos = [
    ['Llamadas', totales.llamadas],
    ['Atendidas', totales.atendidas],
    ['Perdidas', totales.perdidas],
    ['Buzón', totales.buzon],
    ['Menú/preatendedor', totales.menu],
    ['Tiempo hablado', duracion(totales.hablado_seg)],
    ['Promedio por atendida', duracion(totales.hablado_promedio_seg)],
  ];
  const n = totales.sueltas;
  return (
    <>
      <dl className={styles.totales} aria-label="Totales del filtro">
        {datos.map(([nombre, valor]) => (
          <div key={nombre}>
            <dt>{nombre}</dt>
            <dd>{valor}</dd>
          </div>
        ))}
      </dl>
      {n > 0 && (
        <p className={styles.nota}>
          {n === 1
            ? 'Además hay 1 tramo sin unir en la lista: no suma en estos totales.'
            : `Además hay ${n} tramos sin unir en la lista: no suman en estos totales.`}
        </p>
      )}
    </>
  );
}

function Orden({ campo, orden, onOrdenar, children }) {
  const activo = orden.campo === campo;
  const Flecha = orden.descendente ? ArrowDown : ArrowUp;
  return (
    <th scope="col" aria-sort={activo ? (orden.descendente ? 'descending' : 'ascending') : 'none'}>
      <button type="button" className={styles.ordenar} onClick={() => onOrdenar(campo)}>
        {children}
        {activo && <Flecha size={12} aria-hidden="true" />}
      </button>
    </th>
  );
}

function OtraPunta({ llamada, permisos, onVinculado }) {
  if (llamada.clientes.length > 0) {
    return (
      <div>
        {llamada.clientes.map((c) => (
          <Link key={c.cust_id} className={`${styles.enlace} ${styles.nombre}`} to={`/clientes?cliente=${c.cust_id}`}>
            {c.nombre || `Cliente ${c.cust_id}`}
          </Link>
        ))}
        <span className={styles.detalle}>{llamada.numero}</span>
      </div>
    );
  }
  return (
    <div>
      <span className={styles.nombre}>{llamada.numero ?? llamada.otra_punta}</span>
      {llamada.numero && permisos.cliente && <VincularCliente numero={llamada.numero} onVinculado={onVinculado} />}
    </div>
  );
}

function Fila({ llamada, abierta, onAbrir, onSonar, permisos, onVinculado }) {
  const Icono = ICONOS[llamada.direccion];
  const camino = llamada.recorrido.length > 1 ? llamada.recorrido.join(' → ') : llamada.linea;
  return (
    <tr>
      <td data-label="Fecha y hora" className={styles.fecha}>
        <span>{fecha(llamada.fecha)}</span> <span>{hora(llamada.fecha)}</span>
      </td>
      <td data-label="Dirección">
        <span className={styles.direccion}>
          <Icono size={14} aria-hidden="true" /> {DIRECCIONES[llamada.direccion]}
        </span>
      </td>
      <td data-label="Quién">
        <div>
          <span className={styles.nombre}>{llamada.quien}</span>
          {camino && camino !== llamada.quien && <span className={styles.detalle}>{camino}</span>}
          {llamada.vinculable && permisos.interno && (
            <VincularInterno cuentaId={llamada.cuenta_id} nombre={llamada.quien} onVinculado={onVinculado} />
          )}
        </div>
      </td>
      <td data-label="Con quién">
        <OtraPunta llamada={llamada} permisos={permisos} onVinculado={onVinculado} />
      </td>
      <td data-label="Resultado">
        <div>
          <span className={llamada.resultado === 'perdida' ? styles.perdida : undefined}>
            {RESULTADOS[llamada.resultado]}
          </span>
          {llamada.suelta && (
            <span className={styles.detalle} title="Anura la registra como parte de otra llamada, pero no se puede saber con certeza de cuál">
              Tramo sin unir
            </span>
          )}
        </div>
      </td>
      <td data-label="Hablado" className={styles.num}>
        {duracion(llamada.hablado_seg)}
      </td>
      <td data-label="Espera" className={styles.num}>
        {duracion(llamada.espera_seg)}
      </td>
      <td data-label="Grabación" className={styles.grabacion}>
        {!llamada.grabada && <span className={styles.sinAudio}>Sin grabación</span>}
        {llamada.grabada && !permisos.escuchar && <span className={styles.sinAudio}>Grabada</span>}
        {llamada.grabada && permisos.escuchar && abierta && <Reproductor llamada={llamada} onSonar={onSonar} />}
        {llamada.grabada && permisos.escuchar && !abierta && (
          <button
            type="button"
            className={styles.boton}
            aria-label={`Escuchar la llamada del ${fechaHora(llamada.fecha)}`}
            title="Escuchar"
            onClick={onAbrir}
          >
            <Play size={14} aria-hidden="true" />
          </button>
        )}
      </td>
    </tr>
  );
}

/**
 * CRM → Llamadas (owner 23/12): every Anura call, one row per real call, with who talked, the other side, how it
 * ended, the talk and the recording; the filters, the totals of the whole filter and the Excel. Opened by
 * `clientes.ver_registro_llamadas`; listening also needs `clientes.escuchar_llamadas` (the backend enforces both).
 * New calls appear by themselves: it reads again every minute, except while a recording sounds or in a long period.
 */
export default function Llamadas() {
  const { tienePermiso } = usePermisos();
  const permisos = {
    escuchar: tienePermiso('clientes.escuchar_llamadas'),
    cliente: tienePermiso('clientes.ver') && tienePermiso('clientes.editar_contacto'),
    interno: tienePermiso('rrhh.ver') && tienePermiso('rrhh.unificar'),
  };
  const [rango, setRango] = useState(() => ({ ...calcularRangoPreset('7d', businessToday()), filtro: '7d' }));
  const [filtro, setFiltro] = useState(SIN_FILTRO);
  const [texto, setTexto] = useState('');
  const [q, setQ] = useState('');
  const [orden, setOrden] = useState({ campo: 'fecha', descendente: true });
  const [pagina, setPagina] = useState({ offset: 0, limit: 50 });
  const largo = esLargo(rango);
  const [quienes, setQuienes] = useState([]);
  const [datos, setDatos] = useState(null);
  const [error, setError] = useState(null);
  const [recarga, setRecarga] = useState(0);
  const [vinculos, setVinculos] = useState(0);
  const [abierta, setAbierta] = useState(null); // the anura_id with the player open: one at a time
  const [sonando, setSonando] = useState(false);
  const [exportando, setExportando] = useState(false);

  // A change of what is listed goes back to the first page and closes the player.
  const cambiar = (aplicar) => {
    aplicar();
    setPagina((p) => ({ ...p, offset: 0 }));
    setAbierta(null);
  };
  const filtrar = (campo) => (valor) => cambiar(() => setFiltro((f) => ({ ...f, [campo]: valor })));
  const ordenar = (campo) =>
    cambiar(() => setOrden((o) => ({ campo, descendente: o.campo === campo ? !o.descendente : true })));
  const vinculado = () => {
    setRecarga((n) => n + 1);
    setVinculos((n) => n + 1);
  };

  useEffect(() => {
    if (texto === q) return undefined;
    const espera = setTimeout(() => cambiar(() => setQ(texto)), 350);
    return () => clearTimeout(espera);
  }, [texto, q]);

  useEffect(() => {
    api
      .get('/crm/llamadas/quienes')
      .then(({ data }) => setQuienes(data))
      .catch(() => {}); // the filter stays with "Todos"; the list itself says when the API fails
  }, [vinculos]);

  useEffect(() => {
    let vigente = true;
    const params = { ...parametros(rango, filtro, q), orden: orden.campo, descendente: orden.descendente, ...pagina };
    api
      .get('/crm/llamadas', { params })
      .then(({ data }) => {
        if (!vigente) return;
        setDatos(data);
        setError(null);
      })
      .catch((err) => vigente && setError(errorApi(err, 'No se pudieron leer las llamadas.')));
    return () => {
      vigente = false;
    };
  }, [rango, filtro, q, orden, pagina, recarga]);

  useEffect(() => {
    if (sonando || largo) return undefined;
    const reloj = setInterval(() => !document.hidden && setRecarga((n) => n + 1), REFRESCO_MS);
    return () => clearInterval(reloj);
  }, [sonando, largo]);

  const exportar = async () => {
    setExportando(true);
    try {
      const { data } = await api.get('/crm/llamadas/exportar', {
        params: parametros(rango, filtro, q),
        responseType: 'blob',
      });
      const url = window.URL.createObjectURL(data);
      const enlace = document.createElement('a');
      enlace.href = url;
      enlace.download = `llamadas_${rango.desde}_${rango.hasta}.xlsx`;
      enlace.click();
      window.URL.revokeObjectURL(url);
    } catch {
      setError('No se pudo exportar.');
    } finally {
      setExportando(false);
    }
  };

  const personas = quienes.filter((o) => o.tipo === 'persona');
  const lineas = quienes.filter((o) => o.tipo === 'linea');
  const total = datos ? datos.totales.llamadas + datos.totales.sueltas : 0; // every row of the list
  return (
    <div className={styles.pagina}>
      <header className={styles.encabezado}>
        <h1>Llamadas</h1>
        <button type="button" className="btn-tesla outline sm" disabled={exportando || total === 0} onClick={exportar}>
          <Download size={14} aria-hidden="true" /> {exportando ? 'Exportando…' : 'Exportar a Excel'}
        </button>
      </header>
      {datos && <Estado actualizacion={datos.actualizacion} largo={largo} />}
      <div className={styles.periodo}>
        <DateRangeFilter
          fechaDesde={rango.desde}
          fechaHasta={rango.hasta}
          filtroActivo={rango.filtro}
          onChange={(nuevo) => cambiar(() => setRango(nuevo))}
        />
      </div>
      <div className={styles.filtros}>
        <label className={styles.campo}>
          Cliente o número
          <input
            type="search"
            className={styles.input}
            placeholder="Desde 3 caracteres"
            value={texto}
            onChange={(e) => setTexto(e.target.value)}
          />
        </label>
        <Opciones etiqueta="Dirección" valor={filtro.direccion} onChange={filtrar('direccion')}>
          <option value="">Todas</option>
          {Object.entries(DIRECCIONES).map(([valor, nombre]) => (
            <option key={valor} value={valor}>
              {nombre}
            </option>
          ))}
        </Opciones>
        <Opciones etiqueta="Quién" valor={filtro.quien} onChange={filtrar('quien')}>
          <option value="">Todos</option>
          {[
            ['Personas', personas],
            ['Internos y grupos', lineas],
          ].map(
            ([grupo, opciones]) =>
              opciones.length > 0 && (
                <optgroup key={grupo} label={grupo}>
                  {opciones.map((o) => (
                    <option key={o.valor} value={o.valor}>
                      {o.nombre}
                    </option>
                  ))}
                </optgroup>
              ),
          )}
        </Opciones>
        <Opciones etiqueta="Resultado" valor={filtro.resultado} onChange={filtrar('resultado')}>
          <option value="">Todos</option>
          {Object.entries(RESULTADOS).map(([valor, nombre]) => (
            <option key={valor} value={valor}>
              {nombre}
            </option>
          ))}
        </Opciones>
        <Opciones etiqueta="Tiempo hablado" valor={filtro.minimo_seg} onChange={filtrar('minimo_seg')}>
          {MINIMOS.map((m) => (
            <option key={m.valor} value={m.valor}>
              {m.nombre}
            </option>
          ))}
        </Opciones>
        <label className={styles.casilla}>
          <input type="checkbox" checked={filtro.grabada} onChange={(e) => filtrar('grabada')(e.target.checked)} />
          Con grabación
        </label>
      </div>
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
      {!datos && !error && <p className={styles.nota}>Cargando llamadas…</p>}
      {datos && (
        <>
          <Totales totales={datos.totales} />
          {total === 0 ? (
            <p className={styles.nota}>No hay llamadas con estos filtros.</p>
          ) : (
            <>
              <div className={styles.contenedor}>
                <table className={styles.tabla} aria-label="Registro de llamadas">
                  <thead>
                    <tr>
                      <Orden campo="fecha" orden={orden} onOrdenar={ordenar}>
                        Fecha y hora
                      </Orden>
                      <th scope="col">Dirección</th>
                      <th scope="col">Quién</th>
                      <th scope="col">Con quién</th>
                      <th scope="col">Resultado</th>
                      <Orden campo="hablado" orden={orden} onOrdenar={ordenar}>
                        Hablado
                      </Orden>
                      <Orden campo="espera" orden={orden} onOrdenar={ordenar}>
                        Espera
                      </Orden>
                      <th scope="col">Grabación</th>
                    </tr>
                  </thead>
                  <tbody>
                    {datos.items.map((llamada) => (
                      <Fila
                        key={llamada.anura_id}
                        llamada={llamada}
                        permisos={permisos}
                        abierta={abierta === llamada.anura_id}
                        onAbrir={() => setAbierta(llamada.anura_id)}
                        onSonar={setSonando}
                        onVinculado={vinculado}
                      />
                    ))}
                  </tbody>
                </table>
              </div>
              <Pagination
                total={total}
                offset={pagina.offset}
                pageSize={pagina.limit}
                pageSizeOptions={[50, 100, 200]}
                onOffsetChange={(offset) => {
                  setAbierta(null);
                  setPagina((p) => ({ ...p, offset }));
                }}
                onPageSizeChange={(limit) => {
                  setAbierta(null);
                  setPagina({ offset: 0, limit });
                }}
                summary={
                  <span>{`${pagina.offset + 1}-${Math.min(pagina.offset + pagina.limit, total)} de ${total} filas`}</span>
                }
              />
            </>
          )}
        </>
      )}
    </div>
  );
}
