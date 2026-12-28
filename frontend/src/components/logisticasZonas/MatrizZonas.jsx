import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, History, RefreshCw, Undo2 } from 'lucide-react';
import api from '../../services/api';
import { usePermisos } from '../../contexts/PermisosContext';
import { useExpandedSet } from '../../hooks/useExpandedSet';
import SearchInput from '../SearchInput';
import HistorialZonas from './HistorialZonas';
import { SIN_CORDON, agruparZonas, buscarEnZonas, contarBarrios, estadoZona, plural } from './zonas';
import styles from './MatrizZonas.module.css';

// Who creates and edits the logísticas also says where each one goes. The server checks the same two.
const PERMISOS_EDITAR = ['envios_flex.gestionar_logisticas', 'envios_flex.config'];

function Casilla({ estado, nombre, logistica, disabled, onClick }) {
  return (
    <input
      type="checkbox"
      className={styles.casilla}
      aria-label={`${logistica} hace ${nombre}`}
      checked={estado === 'todo'}
      disabled={disabled}
      ref={(input) => {
        if (input) input.indeterminate = estado === 'parte';
      }}
      onChange={onClick}
    />
  );
}

/**
 * Logísticas x zones: a row per cordón that opens into its barrios, and those into their postal codes; a column per
 * logistics. A tick saves right away, for every postal code of its row (never only the ones a search shows). Half tick:
 * it does some of them, and a click turns them all on; "Deshacer" brings back exactly what that click changed.
 */
export default function MatrizZonas() {
  const { tienePermiso } = usePermisos();
  const puedeEditar = PERMISOS_EDITAR.some((permiso) => tienePermiso(permiso));
  const [matriz, setMatriz] = useState(null);
  const [error, setError] = useState(null);
  const [busqueda, setBusqueda] = useState('');
  const [guardando, setGuardando] = useState(() => new Set());
  const [ultimo, setUltimo] = useState(null);
  const [verHistorial, setVerHistorial] = useState(false);
  const { isOpen, toggle } = useExpandedSet();

  const cambios = useRef(0);

  const cargar = useCallback(async () => {
    setError(null);
    try {
      let data;
      let desde;
      // Read again when a tick was saved meanwhile: that reading may be from before it.
      do {
        desde = cambios.current;
        ({ data } = await api.get('/logisticas-zonas'));
      } while (desde !== cambios.current);
      setMatriz(data);
    } catch {
      setError('No se pudieron cargar las zonas');
    }
  }, []);

  useEffect(() => {
    cargar();
  }, [cargar]);

  const cordones = useMemo(() => agruparZonas(matriz?.codigos_postales ?? []), [matriz?.codigos_postales]);
  const logisticas = useMemo(
    () => (matriz?.logisticas ?? []).map((l) => ({ ...l, fuera: new Set(l.apagados) })),
    [matriz?.logisticas],
  );

  const guardar = async (logistica, nombre, cps, hace, esDeshacer = false) => {
    setGuardando((prev) => new Set(prev).add(logistica.id));
    setError(null);
    setUltimo(null);
    try {
      const { data } = await api.put(`/logisticas-zonas/${logistica.id}`, { codigos_postales: cps, hace });
      cambios.current += 1;
      setMatriz((prev) => ({
        ...prev,
        logisticas: prev.logisticas.map((l) => (l.id === logistica.id ? { ...l, apagados: data.apagados } : l)),
      }));
      // What the server really changed, not what this screen had loaded: another person may have changed it meanwhile.
      setUltimo({ logistica: logistica.id, nombre, cps: data.cambiados, hace, esDeshacer });
    } catch (err) {
      setError(err.response?.data?.detail || `No se pudo guardar el cambio de ${logistica.nombre}`);
    } finally {
      setGuardando((prev) => {
        const next = new Set(prev);
        next.delete(logistica.id);
        return next;
      });
    }
  };

  const celdas = (nombre, cps) =>
    logisticas.map((logistica) => {
      const estado = estadoZona(cps, logistica.fuera);
      return (
        <td key={logistica.id} className={estado === 'nada' ? styles.celdaApagada : styles.celda}>
          <Casilla
            estado={estado}
            nombre={nombre}
            logistica={logistica.nombre}
            disabled={!puedeEditar || guardando.has(logistica.id)}
            onClick={() => guardar(logistica, nombre, cps.map((cp) => cp.codigo_postal), estado !== 'todo')}
          />
        </td>
      );
    });

  if (!matriz) {
    return error ? (
      <div role="alert" className={styles.vacio}>
        {error}{' '}
        <button type="button" className="btn-tesla secondary sm" onClick={cargar}>Reintentar</button>
      </div>
    ) : (
      <div className={styles.vacio}>Cargando zonas...</div>
    );
  }

  const buscando = busqueda.trim() !== '';
  const visibles = buscarEnZonas(cordones, busqueda);
  const sinCordon = cordones.find((cordon) => cordon.id === SIN_CORDON)?.cps.length ?? 0;
  const logisticaDelUltimo = ultimo && logisticas.find((l) => l.id === ultimo.logistica);

  return (
    <div className={styles.wrapper}>
      <p className={styles.explicacion}>
        Destildá la zona que una logística no hace. Lo que nadie tocó lo hacen todas, también un código postal nuevo.
        {sinCordon > 0 && ` Hay ${plural(sinCordon, 'código postal', 'códigos postales')} sin cordón: ${sinCordon === 1 ? 'está' : 'están'} en la primera fila.`}
        {!puedeEditar && ' Podés ver la matriz, pero no cambiarla.'}
      </p>
      <div className={styles.controles}>
        <SearchInput value={busqueda} onChange={setBusqueda} placeholder="Buscar barrio o CP..." size="sm" className={styles.buscador} />
        <button type="button" className="btn-tesla secondary sm" onClick={cargar}>
          <RefreshCw size={14} /> Actualizar
        </button>
        <button type="button" className="btn-tesla secondary sm" onClick={() => setVerHistorial(true)}>
          <History size={14} /> Historial
        </button>
      </div>

      {error && <div role="alert" className={styles.error}>{error}</div>}
      {logisticaDelUltimo && (
        <div role="status" className={styles.aviso}>
          <span>
            <strong>{logisticaDelUltimo.nombre}</strong>{' '}
            {ultimo.esDeshacer
              ? `volvió a como estaba en ${ultimo.nombre}.`
              : `${ultimo.hace ? 'ahora hace' : 'ya no hace'} ${ultimo.nombre} (${plural(ultimo.cps.length, 'CP', 'CP')}).`}
          </span>
          {!ultimo.esDeshacer && ultimo.cps.length > 0 && (
            <button
              type="button"
              className="btn-tesla ghost sm"
              onClick={() => guardar(logisticaDelUltimo, ultimo.nombre, ultimo.cps, !ultimo.hace, true)}
            >
              <Undo2 size={14} /> Deshacer
            </button>
          )}
        </div>
      )}

      {visibles.length === 0 ? (
        <div className={styles.vacio}>{buscando ? 'Ningún barrio ni código postal coincide.' : 'No hay códigos postales para mostrar.'}</div>
      ) : (
        <div className={styles.scroll}>
          <table className={styles.tabla} aria-label="Matriz de logísticas y zonas">
            <thead>
              <tr>
                <th scope="col" className={styles.colZona}>Zona</th>
                {logisticas.map((logistica) => (
                  <th key={logistica.id} scope="col" className={styles.colLogistica}>{logistica.nombre}</th>
                ))}
              </tr>
            </thead>
            {visibles.map((cordon) => {
              const abierto = buscando || isOpen(cordon.id);
              return (
                <tbody key={cordon.id}>
                  <tr className={styles.filaCordon}>
                    <th scope="row" className={styles.zona}>
                      <Abrir abierto={abierto} fijo={buscando} onClick={() => toggle(cordon.id)}>
                        <span className={styles.nombre}>{cordon.nombre}</span>{' '}
                        <span className={styles.detalle}>
                          {contarBarrios(cordon)} · {plural(cordon.cps.length, 'CP', 'CP')}
                        </span>
                      </Abrir>
                    </th>
                    {celdas(cordon.nombre, cordon.cps)}
                  </tr>
                  {abierto &&
                    cordon.visibles.map((barrio) => {
                      const unico = barrio.cps.length === 1;
                      const barrioAbierto = !unico && (isOpen(barrio.id) || barrio.visibles.length < barrio.cps.length);
                      return (
                        <Fragment key={barrio.id}>
                          <tr className={styles.fila}>
                            <th scope="row" className={styles.zonaBarrio}>
                              {unico ? (
                                <span className={styles.hoja}>
                                  <span className={styles.nombre}>{barrio.nombre}</span>{' '}
                                  <span className={styles.detalle}>CP {barrio.cps[0].codigo_postal}</span>
                                </span>
                              ) : (
                                <Abrir abierto={barrioAbierto} onClick={() => toggle(barrio.id)}>
                                  <span className={styles.nombre}>{barrio.nombre}</span>{' '}
                                  <span className={styles.detalle}>{plural(barrio.cps.length, 'CP', 'CP')}</span>
                                </Abrir>
                              )}
                            </th>
                            {celdas(`${barrio.nombre}, ${cordon.nombre}`, barrio.cps)}
                          </tr>
                          {barrioAbierto &&
                            barrio.visibles.map((cp) => (
                              <tr key={cp.codigo_postal} className={styles.fila}>
                                <th scope="row" className={styles.zonaCp}>CP {cp.codigo_postal}</th>
                                {celdas(`CP ${cp.codigo_postal}`, [cp])}
                              </tr>
                            ))}
                        </Fragment>
                      );
                    })}
                </tbody>
              );
            })}
          </table>
        </div>
      )}

      {verHistorial && <HistorialZonas onClose={() => setVerHistorial(false)} />}
    </div>
  );
}

function Abrir({ abierto, fijo = false, onClick, children }) {
  const Icono = abierto ? ChevronDown : ChevronRight;
  return (
    <button type="button" className={styles.abrir} aria-expanded={abierto} disabled={fijo} onClick={onClick}>
      <Icono size={16} aria-hidden="true" />
      <span className={styles.textos}>{children}</span>
    </button>
  );
}
