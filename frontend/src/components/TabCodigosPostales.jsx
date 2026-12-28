import { Fragment, useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { Upload, MapPin, ExternalLink, RefreshCw, AlertCircle, CheckCircle, ChevronDown, ChevronRight, Pencil } from 'lucide-react';
import api from '../services/api';
import SearchInput from './SearchInput';
import PhoneTable from './kit/PhoneTable';
import SegmentedControl from './kit/SegmentedControl';
import { useExpandedSet } from '../hooks/useExpandedSet';
import EditarBarrio from './logisticasZonas/EditarBarrio';
import MatrizZonas from './logisticasZonas/MatrizZonas';
import { CORDONES, SIN_CORDON, agruparZonas, buscarEnZonas, contarBarrios, plural } from './logisticasZonas/zonas';
import styles from './TabCodigosPostales.module.css';

const VISTAS = [
  { value: 'cps', label: 'Códigos postales' },
  { value: 'zonas', label: 'Zonas por logística' },
];

/** Preparación → Códigos Postales: the postal codes with their cordón and barrio, and which logistics does each zone. */
export default function TabCodigosPostales() {
  const [vista, setVista] = useState('cps');
  return (
    <div className={styles.container}>
      <div>
        <SegmentedControl label="Vista" options={VISTAS} value={vista} onChange={setVista} />
      </div>
      {vista === 'cps' ? <ListaCodigosPostales /> : <MatrizZonas />}
    </div>
  );
}

function ListaCodigosPostales() {
  const [codigosPostales, setCodigosPostales] = useState([]);
  const [estadisticas, setEstadisticas] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  // Filtros
  const [search, setSearch] = useState('');
  const [filtroCordon, setFiltroCordon] = useState('');
  const [soloSinAsignar, setSoloSinAsignar] = useState(false);

  // Upload
  const [uploading, setUploading] = useState(false);
  const [uploadResult, setUploadResult] = useState(null);
  const fileInputRef = useRef(null);

  // Actualizando cordón
  const [actualizando, setActualizando] = useState(new Set());

  // Folding and the barrio being renamed
  const { isOpen, toggle } = useExpandedSet();
  const [editando, setEditando] = useState(null);

  // Everything at once: the filters only hide rows, so a barrio is always counted and renamed whole.
  const cargarDatos = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [cpResponse, statsResponse] = await Promise.all([
        api.get('/codigos-postales'),
        api.get('/codigos-postales/estadisticas'),
      ]);

      setCodigosPostales(cpResponse.data);
      setEstadisticas(statsResponse.data);
    } catch {
      setError('Error cargando códigos postales');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    cargarDatos();
  }, [cargarDatos]);

  const actualizarCordon = async (codigoPostal, nuevoCordon) => {
    setActualizando(prev => new Set([...prev, codigoPostal]));

    try {
      const cordonValue = nuevoCordon === '' ? null : nuevoCordon;
      await api.put(`/codigos-postales/${codigoPostal}/cordon`, {
        cordon: cordonValue,
      });

      // Actualizar localmente
      setCodigosPostales(prev =>
        prev.map(cp =>
          cp.codigo_postal === codigoPostal
            ? { ...cp, cordon: cordonValue }
            : cp
        )
      );

      // Refrescar estadísticas
      const statsResponse = await api.get('/codigos-postales/estadisticas');
      setEstadisticas(statsResponse.data);
    } catch (err) {
      alert(`Error actualizando cordón: ${err.response?.data?.detail || err.message}`);
    } finally {
      setActualizando(prev => {
        const next = new Set(prev);
        next.delete(codigoPostal);
        return next;
      });
    }
  };

  const handleUpload = async (event) => {
    const file = event.target.files?.[0];
    if (!file) return;

    setUploading(true);
    setUploadResult(null);

    try {
      const formData = new FormData();
      formData.append('file', file);

      const response = await api.post('/codigos-postales/import-xlsx', formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });

      setUploadResult(response.data);
      // Refrescar datos
      cargarDatos();
    } catch (err) {
      setUploadResult({
        errores: 1,
        detalle_errores: [err.response?.data?.detail || err.message],
      });
    } finally {
      setUploading(false);
      // Reset file input
      if (fileInputRef.current) {
        fileInputRef.current.value = '';
      }
    }
  };

  const getCordonBadgeClass = (cordon) => {
    if (!cordon) return styles.cordonSinAsignar;
    switch (cordon) {
      case 'CABA': return styles.cordonCaba;
      case 'Cordón 1': return styles.cordonUno;
      case 'Cordón 2': return styles.cordonDos;
      case 'Cordón 3': return styles.cordonTres;
      default: return styles.cordonSinAsignar;
    }
  };

  const cordones = useMemo(() => agruparZonas(codigosPostales), [codigosPostales]);
  const cordonElegido = soloSinAsignar ? SIN_CORDON : filtroCordon;
  const buscando = search.trim() !== '';
  const visibles = buscarEnZonas(cordones, search).filter((c) => !cordonElegido || c.id === cordonElegido);
  const cantidadVisible = visibles.reduce(
    (total, cordon) => total + cordon.visibles.reduce((n, barrio) => n + barrio.visibles.length, 0),
    0,
  );

  return (
    <>
      {/* Estadísticas */}
      {estadisticas && (
        <div className={styles.statsGrid}>
          <div className={styles.statCard}>
            <div className={styles.statValue}>{estadisticas.total_cps}</div>
            <div className={styles.statLabel}>CPs totales</div>
          </div>
          <div className={styles.statCard}>
            <div className={`${styles.statValue} ${styles.sinAsignarValue}`}>
              {estadisticas.sin_asignar}
            </div>
            <div className={styles.statLabel}>Sin asignar</div>
          </div>
          {Object.entries(estadisticas.por_cordon).map(([cordon, cantidad]) => (
            <div key={cordon} className={styles.statCard}>
              <div className={styles.statValue}>{cantidad}</div>
              <div className={styles.statLabel}>{cordon}</div>
            </div>
          ))}
        </div>
      )}

      {/* Controles */}
      <div className={styles.controls}>
        <div className={styles.filtros}>
          <SearchInput
            value={search}
            onChange={setSearch}
            placeholder="Buscar CP o barrio..."
            className={styles.searchInput}
            size="sm"
          />

          <select
            value={filtroCordon}
            onChange={(e) => {
              setFiltroCordon(e.target.value);
              setSoloSinAsignar(false);
            }}
            className={styles.select}
          >
            <option value="">Todos los cordones</option>
            {CORDONES.map(c => (
              <option key={c} value={c}>{c}</option>
            ))}
          </select>

          <button
            onClick={() => {
              setSoloSinAsignar(!soloSinAsignar);
              setFiltroCordon('');
            }}
            className={`btn-tesla sm ${soloSinAsignar ? 'outline-subtle-primary toggle-active' : 'secondary'}`}
          >
            {soloSinAsignar ? '✓ ' : ''}Sin asignar
          </button>
        </div>

        <div className={styles.actions}>
          <button
            onClick={cargarDatos}
            className={styles.btnRefresh}
            disabled={loading}
            aria-label="Actualizar lista"
          >
            <RefreshCw size={16} />
            Actualizar
          </button>

          <input
            ref={fileInputRef}
            type="file"
            accept=".xlsx,.xls"
            onChange={handleUpload}
            className={styles.fileInputHidden}
            id="xlsx-upload"
          />
          <label
            htmlFor="xlsx-upload"
            className={`${styles.btnUpload} ${uploading ? styles.btnDisabled : ''}`}
          >
            <Upload size={16} />
            {uploading ? 'Importando...' : 'Importar XLSX'}
          </label>
        </div>
      </div>

      {/* Resultado de upload */}
      {uploadResult && (
        <div className={uploadResult.errores > 0 && !uploadResult.creados ? styles.uploadError : styles.uploadSuccess}>
          {uploadResult.creados !== undefined && (
            <div className={styles.uploadStats}>
              <CheckCircle size={16} />
              <span>
                {uploadResult.creados} creados, {uploadResult.actualizados} actualizados
                {uploadResult.errores > 0 && `, ${uploadResult.errores} errores`}
              </span>
            </div>
          )}
          {uploadResult.detalle_errores?.length > 0 && (
            <div className={styles.uploadErrors}>
              <AlertCircle size={16} />
              <ul>
                {uploadResult.detalle_errores.slice(0, 5).map((err, i) => (
                  <li key={i}>{err}</li>
                ))}
              </ul>
            </div>
          )}
          <button
            className={styles.btnDismiss}
            onClick={() => setUploadResult(null)}
            aria-label="Cerrar mensaje"
          >
            Cerrar
          </button>
        </div>
      )}

      {/* Tabla */}
      {loading && codigosPostales.length === 0 ? (
        <div className={styles.loading}>Cargando códigos postales...</div>
      ) : error ? (
        <div className={styles.error}>{error}</div>
      ) : (
        <PhoneTable className={styles.tableContainer}>
          <table className={styles.table}>
            <thead>
              <tr>
                <th>Código Postal</th>
                <th>Barrio</th>
                <th>Cordón</th>
                <th>Envíos</th>
              </tr>
            </thead>
            <tbody>
              {visibles.length === 0 ? (
                <tr>
                  <td colSpan={4} className={styles.empty}>
                    No hay códigos postales para mostrar
                  </td>
                </tr>
              ) : (
                visibles.map((cordon) => {
                  const abierto = buscando || Boolean(cordonElegido) || isOpen(cordon.id);
                  return (
                    <Fragment key={cordon.id}>
                      <FilaGrupo
                        className={styles.filaCordon}
                        nombre={cordon.nombre}
                        detalle={`${contarBarrios(cordon)} · ${plural(cordon.cps.length, 'CP', 'CP')}`}
                        envios={cordon.envios}
                        abierto={abierto}
                        onToggle={() => toggle(cordon.id)}
                      />
                      {abierto && cordon.visibles.map((barrio) => {
                        const barrioAbierto = buscando || isOpen(barrio.id);
                        return (
                          <Fragment key={barrio.id}>
                            <FilaGrupo
                              className={styles.filaBarrio}
                              nombre={barrio.nombre}
                              detalle={plural(barrio.cps.length, 'CP', 'CP')}
                              envios={barrio.envios}
                              abierto={barrioAbierto}
                              onToggle={() => toggle(barrio.id)}
                              onEditar={barrio.clave ? () => setEditando({
                                titulo: `Cambiar el nombre de ${barrio.nombre}`,
                                nombre: barrio.nombre,
                                cps: barrio.cps.map((cp) => cp.codigo_postal),
                                aMano: barrio.cps.some((cp) => cp.barrio_a_mano),
                                cordon: cordon.id,
                                entero: { cordon: cordon.id === SIN_CORDON ? null : cordon.id, barrio: barrio.nombre },
                              }) : undefined}
                            />
                            {barrioAbierto && barrio.visibles.map((cp) => (
                              <tr key={cp.codigo_postal}>
                                <td className={styles.celdaCp}>
                                  <a
                                    href={`https://www.google.com/maps/search/${cp.codigo_postal}+${cp.localidad || 'Buenos Aires'}+Argentina`}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className={styles.cpLink}
                                    title={`Ver CP ${cp.codigo_postal} en Google Maps`}
                                  >
                                    <MapPin size={14} className={styles.cpIcon} />
                                    <strong>{cp.codigo_postal}</strong>
                                    <ExternalLink size={12} className={styles.externalIcon} />
                                  </a>
                                </td>
                                <td className={styles.localidad}>
                                  <span className={styles.conLapiz}>
                                    {cp.barrio || 'Sin barrio'}
                                    <button
                                      type="button"
                                      className={styles.lapiz}
                                      aria-label={`Cambiar el barrio del CP ${cp.codigo_postal}`}
                                      title="Cambiar el barrio de este CP"
                                      onClick={() => setEditando({
                                        titulo: `Barrio del CP ${cp.codigo_postal}`,
                                        nombre: cp.barrio || '',
                                        cps: [cp.codigo_postal],
                                        aMano: cp.barrio_a_mano,
                                        cordon: cp.cordon || SIN_CORDON,
                                      })}
                                    >
                                      <Pencil size={13} />
                                    </button>
                                  </span>
                                </td>
                                <td>
                                  <select
                                    value={cp.cordon || ''}
                                    onChange={(e) => actualizarCordon(cp.codigo_postal, e.target.value)}
                                    disabled={actualizando.has(cp.codigo_postal)}
                                    className={`${styles.cordonSelect} ${getCordonBadgeClass(cp.cordon)}`}
                                  >
                                    <option value="">Sin Asignar</option>
                                    {CORDONES.map(c => (
                                      <option key={c} value={c}>{c}</option>
                                    ))}
                                  </select>
                                </td>
                                <td className={styles.cantidadEnvios}>
                                  {cp.cantidad_envios}
                                </td>
                              </tr>
                            ))}
                          </Fragment>
                        );
                      })}
                    </Fragment>
                  );
                })
              )}
            </tbody>
          </table>
        </PhoneTable>
      )}

      {/* Footer */}
      <div className={styles.footer}>
        <span>Mostrando {cantidadVisible} códigos postales</span>
      </div>

      {editando && (
        <EditarBarrio
          objetivo={editando}
          barrios={(cordones.find((c) => c.id === editando.cordon)?.barrios ?? []).filter((b) => b.clave).map((b) => b.nombre)}
          onClose={() => setEditando(null)}
          onGuardado={() => {
            setEditando(null);
            cargarDatos();
          }}
        />
      )}
    </>
  );
}

/** A cordón or a barrio: its name opens it, and the total of its shipments goes in the shipments' column. */
function FilaGrupo({ className, nombre, detalle, envios, abierto, onToggle, onEditar }) {
  const Icono = abierto ? ChevronDown : ChevronRight;
  return (
    <tr className={className}>
      <th scope="row" colSpan={3} className={styles.celdaGrupo}>
        <span className={styles.conLapiz}>
          <button type="button" className={styles.abrirGrupo} aria-expanded={abierto} onClick={onToggle}>
            <Icono size={16} aria-hidden="true" />
            <span className={styles.nombreGrupo}>{nombre}</span>{' '}
            <span className={styles.detalleGrupo}>{detalle}</span>
          </button>
          {onEditar && (
            <button type="button" className={styles.lapiz} aria-label={`Cambiar el nombre de ${nombre}`} title="Cambiar el nombre del barrio" onClick={onEditar}>
              <Pencil size={13} />
            </button>
          )}
        </span>
      </th>
      <td className={styles.cantidadEnvios}>{envios.toLocaleString('es-AR')}</td>
    </tr>
  );
}
