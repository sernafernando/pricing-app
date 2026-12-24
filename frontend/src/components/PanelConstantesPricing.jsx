import { useState, useEffect } from 'react';
import { Pencil } from 'lucide-react';
import api from '../services/api';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import { formatDateOnly, toLocalDateString } from '../utils/dateUtils';
import PhoneTable from './kit/PhoneTable';
import phone from '../styles/phone.module.css';
import './PanelConstantesPricing.css';
import { useModalClickOutside } from '../hooks/useModalClickOutside';

export default function PanelConstantesPricing() {
  const modalNuevaVersion = useModalClickOutside(() => { setMostrarFormNuevaVersion(false); setEditandoId(null); });
  const [constanteActual, setConstanteActual] = useState(null);
  const [versiones, setVersiones] = useState([]);
  const [mostrarFormNuevaVersion, setMostrarFormNuevaVersion] = useState(false);
  const [cargando, setCargando] = useState(false);
  // A validation error of the version form, shown inside it (never a browser alert).
  const [errorForm, setErrorForm] = useState(null);
  // A new version dated before existing ones (backdating): the API answers 409 with the later versions, and the
  // admin chooses whether they take the new Costo D too (`aplicar_a_posteriores`).
  const [posteriores, setPosteriores] = useState(null);
  // The result of the last save, inline (never a browser alert).
  const [aviso, setAviso] = useState(null);

  // null = creando nueva versión, número = editando versión existente
  const [editandoId, setEditandoId] = useState(null);

  // Estado para nueva versión
  const [nuevaVersion, setNuevaVersion] = useState({
    monto_tier1: 15000,
    monto_tier2: 24000,
    monto_tier3: 33000,
    comision_tier1: 1095,
    comision_tier2: 2190,
    comision_tier3: 2628,
    varios_porcentaje: 6.5,
    costo_d_porcentaje: 6.5,
    grupo_comision_default: 1,
    markup_adicional_cuotas: 4.0,
    comision_tienda_nube: 1.0,
    comision_tienda_nube_tarjeta: 3.0,
    offset_flex: '',
    fecha_desde: toLocalDateString()
  });

  useEffect(() => {
    cargarDatos();
  }, []);

  const cargarDatos = async () => {
    setCargando(true);
    try {
      // Cargar constantes actuales
      const actual = await api.get('/pricing-constants/actual');
      setConstanteActual(actual.data);

      // Cargar todas las versiones
      const todasVersiones = await api.get('/pricing-constants');
      setVersiones(todasVersiones.data);

    } catch {
      alert('Error al cargar constantes de pricing');
    } finally {
      setCargando(false);
    }
  };

  const copiarDatosActuales = () => {
    if (!constanteActual) return;

    setNuevaVersion({
      ...constanteActual,
      offset_flex: constanteActual.offset_flex ?? '',
      fecha_desde: toLocalDateString()
    });
  };

  // A new version dated before an existing one (a backdate) only changes Costo D (owner).
  const atrasada =
    !editandoId && Boolean(nuevaVersion.fecha_desde) && versiones.some((v) => v.fecha_desde > nuevaVersion.fecha_desde);

  const handleGuardarNuevaVersion = async (aplicarAPosteriores = null) => {
    if (!nuevaVersion.fecha_desde) {
      alert('Debe especificar una fecha de inicio');
      return;
    }
    const costoD = nuevaVersion.costo_d_porcentaje;
    if (!Number.isFinite(costoD) || costoD < 0 || costoD > 100) {
      setErrorForm('Costo D (%) es obligatorio: un porcentaje entre 0 y 100');
      return;
    }
    setErrorForm(null);
    setAviso(null);

    try {
      setCargando(true);

      // A backdate only changes Costo D: just the date and the % (the API keeps the other values of that date).
      const payload = atrasada
        ? { fecha_desde: nuevaVersion.fecha_desde, costo_d_porcentaje: nuevaVersion.costo_d_porcentaje }
        : {
            ...nuevaVersion,
            offset_flex: nuevaVersion.offset_flex === '' ? null : nuevaVersion.offset_flex,
          };

      if (editandoId) {
        await api.put(`/pricing-constants/${editandoId}`, payload);
        setAviso('Constantes actualizadas correctamente');
      } else if (aplicarAPosteriores === null) {
        await api.post('/pricing-constants', payload);
        setAviso('Nueva versión de constantes creada correctamente');
      } else {
        await api.post('/pricing-constants', payload, { params: { aplicar_a_posteriores: aplicarAPosteriores } });
        setAviso('Nueva versión de constantes creada correctamente');
      }

      setPosteriores(null);
      setMostrarFormNuevaVersion(false);
      setEditandoId(null);
      cargarDatos();
    } catch (error) {
      // A dict detail comes as the body itself (app/core/exceptions.py): `{ mensaje, posteriores }`.
      const datos = error?.response?.data;
      if (error?.response?.status === 409 && datos?.posteriores) {
        setPosteriores(datos);
        return;
      }
      setErrorForm(apiErrorMessage(error, 'Error al guardar versión'));
    } finally {
      setCargando(false);
    }
  };

  const handleEliminarVersion = async (id) => {
    if (!confirm('¿Está seguro de eliminar esta versión?')) return;

    try {
      setCargando(true);

      await api.delete(`/pricing-constants/${id}`);

      alert('Versión eliminada correctamente');
      cargarDatos();
    } catch (error) {
      alert(error?.response?.data?.detail || 'Error al eliminar versión');
    } finally {
      setCargando(false);
    }
  };

  if (cargando && !constanteActual) {
    return <div className={`panel-constantes-pricing ${phone.screen}`}><p>Cargando...</p></div>;
  }

  const campoCostoD = (
    <div className="form-group">
      <label>Costo D (%):</label>
      <input
        type="number"
        step="0.1"
        min="0"
        max="100"
        value={Number.isNaN(nuevaVersion.costo_d_porcentaje) ? '' : nuevaVersion.costo_d_porcentaje}
        onChange={e => setNuevaVersion({...nuevaVersion, costo_d_porcentaje: parseFloat(e.target.value)})}
      />
    </div>
  );

  return (
    <div className={`panel-constantes-pricing ${phone.screen}`}>
      <div className="constantes-header">
        <h2>Constantes de Pricing</h2>
        {aviso && (
          <p className="form-aviso" role="status">{aviso}</p>
        )}
        <div className="header-buttons">
          <button
            className="btn-secondary"
            onClick={() => {
              copiarDatosActuales();
              setEditandoId(constanteActual?.id ?? null);
              setMostrarFormNuevaVersion(true);
            }}
            disabled={!constanteActual}
          >
            <Pencil size={14} /> Editar Valores Actuales
          </button>
          <button
            className="btn-tesla outline-subtle-primary"
            onClick={() => {
              copiarDatosActuales();
              setEditandoId(null);
              setMostrarFormNuevaVersion(true);
            }}
            disabled={!constanteActual}
          >
            + Nueva Versión (Futuro)
          </button>
        </div>
      </div>

      {/* Constantes Actuales */}
      {constanteActual && (
        <div className="constantes-actuales">
          <h3>Valores Vigentes</h3>
          <div className="constantes-grid">
            <div className="constante-item">
              <label>Monto Tier 1 (&lt; este monto):</label>
              <span>${constanteActual.monto_tier1?.toLocaleString('es-AR')}</span>
            </div>
            <div className="constante-item">
              <label>Comisión Tier 1:</label>
              <span>${constanteActual.comision_tier1?.toLocaleString('es-AR')}</span>
            </div>
            <div className="constante-item">
              <label>Monto Tier 2:</label>
              <span>${constanteActual.monto_tier2?.toLocaleString('es-AR')}</span>
            </div>
            <div className="constante-item">
              <label>Comisión Tier 2:</label>
              <span>${constanteActual.comision_tier2?.toLocaleString('es-AR')}</span>
            </div>
            <div className="constante-item">
              <label>Monto Tier 3 (envío gratis):</label>
              <span>${constanteActual.monto_tier3?.toLocaleString('es-AR')}</span>
            </div>
            <div className="constante-item">
              <label>Comisión Tier 3:</label>
              <span>${constanteActual.comision_tier3?.toLocaleString('es-AR')}</span>
            </div>
            <div className="constante-item">
              <label>Varios (%):</label>
              <span>{constanteActual.varios_porcentaje}%</span>
            </div>
            <div className="constante-item">
              <label>Costo D (%):</label>
              <span>{constanteActual.costo_d_porcentaje}%</span>
            </div>
            <div className="constante-item">
              <label>Grupo Comisión Default:</label>
              <span>{constanteActual.grupo_comision_default}</span>
            </div>
            <div className="constante-item">
              <label>Markup Adicional Cuotas (%):</label>
              <span>{constanteActual.markup_adicional_cuotas}%</span>
            </div>
          </div>

          <h4 style={{marginTop: '20px', marginBottom: '10px'}}>Otros Parámetros</h4>
          <div className="constantes-grid">
            <div className="constante-item">
              <label>Offset Flex ($):</label>
              <span>{constanteActual.offset_flex != null ? `$${Number(constanteActual.offset_flex).toLocaleString('es-AR')}` : 'Sin asignar'}</span>
            </div>
          </div>

          <h4 style={{marginTop: '20px', marginBottom: '10px'}}>Comisiones Tienda Nube</h4>
          <div className="constantes-grid">
            <div className="constante-item">
              <label>Comisión Efectivo/Transferencia (%):</label>
              <span>{constanteActual.comision_tienda_nube || 1.0}%</span>
            </div>
            <div className="constante-item">
              <label>Comisión Tarjeta (%):</label>
              <span>{constanteActual.comision_tienda_nube_tarjeta || 3.0}%</span>
            </div>
          </div>
        </div>
      )}

      {/* Formulario Nueva Versión */}
      {mostrarFormNuevaVersion && (
        <div
          ref={modalNuevaVersion.overlayRef}
          className={`modal-overlay ${phone.overlay}`}
          onMouseDown={modalNuevaVersion.handleOverlayMouseDown}
          onClick={modalNuevaVersion.handleOverlayClick}
        >
          <div className={`modal-content ${phone.fields}`} onClick={e => e.stopPropagation()}>
            <h3>{editandoId ? 'Editar Constantes Vigentes' : 'Nueva Versión de Constantes'}</h3>

            <div className="form-constantes">
              <div className="form-group">
                <label>Fecha Desde:</label>
                <input
                  type="date"
                  value={nuevaVersion.fecha_desde}
                  onChange={e => setNuevaVersion({...nuevaVersion, fecha_desde: e.target.value})}
                />
              </div>

              {atrasada ? (
                <>
                  <p className="form-aviso" role="note">
                    Fecha anterior a otras versiones: solo cambia el Costo D. Los demás valores quedan como estaban en
                    la versión vigente esa fecha. Para cambiar Varios o los tiers, cargá una versión nueva con la fecha
                    de hoy.
                  </p>
                  {campoCostoD}
                </>
              ) : (
              <>
              <h4>Tiers de Precio</h4>
              <div className="form-row">
                <div className="form-group">
                  <label>Monto Tier 1:</label>
                  <input
                    type="number"
                    value={nuevaVersion.monto_tier1}
                    onChange={e => setNuevaVersion({...nuevaVersion, monto_tier1: parseFloat(e.target.value)})}
                  />
                </div>
                <div className="form-group">
                  <label>Comisión Tier 1:</label>
                  <input
                    type="number"
                    value={nuevaVersion.comision_tier1}
                    onChange={e => setNuevaVersion({...nuevaVersion, comision_tier1: parseFloat(e.target.value)})}
                  />
                </div>
              </div>

              <div className="form-row">
                <div className="form-group">
                  <label>Monto Tier 2:</label>
                  <input
                    type="number"
                    value={nuevaVersion.monto_tier2}
                    onChange={e => setNuevaVersion({...nuevaVersion, monto_tier2: parseFloat(e.target.value)})}
                  />
                </div>
                <div className="form-group">
                  <label>Comisión Tier 2:</label>
                  <input
                    type="number"
                    value={nuevaVersion.comision_tier2}
                    onChange={e => setNuevaVersion({...nuevaVersion, comision_tier2: parseFloat(e.target.value)})}
                  />
                </div>
              </div>

              <div className="form-row">
                <div className="form-group">
                  <label>Monto Tier 3 (envío gratis):</label>
                  <input
                    type="number"
                    value={nuevaVersion.monto_tier3}
                    onChange={e => setNuevaVersion({...nuevaVersion, monto_tier3: parseFloat(e.target.value)})}
                  />
                </div>
                <div className="form-group">
                  <label>Comisión Tier 3:</label>
                  <input
                    type="number"
                    value={nuevaVersion.comision_tier3}
                    onChange={e => setNuevaVersion({...nuevaVersion, comision_tier3: parseFloat(e.target.value)})}
                  />
                </div>
              </div>

              <h4>Otros Parámetros</h4>
              <div className="form-row">
                <div className="form-group">
                  <label>Varios (%):</label>
                  <input
                    type="number"
                    step="0.1"
                    value={nuevaVersion.varios_porcentaje}
                    onChange={e => setNuevaVersion({...nuevaVersion, varios_porcentaje: parseFloat(e.target.value)})}
                  />
                </div>
                {campoCostoD}
                <div className="form-group">
                  <label>Grupo Comisión Default:</label>
                  <input
                    type="number"
                    value={nuevaVersion.grupo_comision_default}
                    onChange={e => setNuevaVersion({...nuevaVersion, grupo_comision_default: parseInt(e.target.value)})}
                  />
                </div>
                <div className="form-group">
                  <label>Markup Adicional Cuotas (%):</label>
                  <input
                    type="number"
                    step="0.1"
                    value={nuevaVersion.markup_adicional_cuotas}
                    onChange={e => setNuevaVersion({...nuevaVersion, markup_adicional_cuotas: parseFloat(e.target.value)})}
                  />
                </div>
                <div className="form-group">
                  <label>Offset Flex ($):</label>
                  <input
                    type="number"
                    step="0.01"
                    value={nuevaVersion.offset_flex}
                    onChange={e => setNuevaVersion({...nuevaVersion, offset_flex: e.target.value === '' ? '' : parseFloat(e.target.value)})}
                    placeholder="Sin asignar"
                  />
                </div>
              </div>

              <h4>Comisiones Tienda Nube</h4>
              <div className="form-row">
                <div className="form-group">
                  <label>Comisión Efectivo/Transferencia (%):</label>
                  <input
                    type="number"
                    step="0.1"
                    value={nuevaVersion.comision_tienda_nube}
                    onChange={e => setNuevaVersion({...nuevaVersion, comision_tienda_nube: parseFloat(e.target.value)})}
                  />
                </div>
                <div className="form-group">
                  <label>Comisión Tarjeta (%):</label>
                  <input
                    type="number"
                    step="0.1"
                    value={nuevaVersion.comision_tienda_nube_tarjeta}
                    onChange={e => setNuevaVersion({...nuevaVersion, comision_tienda_nube_tarjeta: parseFloat(e.target.value)})}
                  />
                </div>
              </div>
              </>
              )}
            </div>

            {errorForm && (
              <div className="form-error" role="alert">{errorForm}</div>
            )}
            {posteriores && (
              <div className="posteriores-pregunta" role="dialog" aria-label="Versiones posteriores">
                <p>{posteriores.mensaje}</p>
                <PhoneTable>
                  <table className="version-detail-table">
                    <thead>
                      <tr>
                        <th>Desde</th>
                        <th>Hasta</th>
                        <th>Costo D si aplicás a las posteriores</th>
                        <th>Costo D si no</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr>
                        <td>{nuevaVersion.fecha_desde}</td>
                        <td>{posteriores.posteriores[0].fecha_desde}</td>
                        <td>{nuevaVersion.costo_d_porcentaje}%</td>
                        <td>{nuevaVersion.costo_d_porcentaje}%</td>
                      </tr>
                      {posteriores.posteriores.map((v) => (
                        <tr key={v.id}>
                          <td>{v.fecha_desde}</td>
                          <td>{v.fecha_hasta || 'abierta'}</td>
                          <td>{nuevaVersion.costo_d_porcentaje}%</td>
                          <td>{v.costo_d_porcentaje}%</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </PhoneTable>
                <div className="modal-actions">
                  <button className="btn-secondary" onClick={() => setPosteriores(null)}>
                    Cancelar
                  </button>
                  <button
                    className="btn-secondary"
                    onClick={() => handleGuardarNuevaVersion(false)}
                    disabled={cargando}
                  >
                    Solo hasta la próxima versión
                  </button>
                  <button
                    className="btn-tesla outline-subtle-primary"
                    onClick={() => handleGuardarNuevaVersion(true)}
                    disabled={cargando}
                  >
                    Aplicar también a las posteriores
                  </button>
                </div>
              </div>
            )}
            <div className="modal-actions">
              <button
                className="btn-secondary"
                onClick={() => { setMostrarFormNuevaVersion(false); setEditandoId(null); setErrorForm(null); setPosteriores(null); }}
              >
                Cancelar
              </button>
              <button
                className="btn-tesla outline-subtle-primary"
                onClick={() => handleGuardarNuevaVersion()}
                disabled={cargando}
              >
                {cargando ? 'Guardando...' : 'Guardar'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Historial de Versiones */}
      <div className="versiones-historial">
        <h3>Historial de Versiones</h3>
        {versiones.map(version => (
          <div key={version.id} className="version-card">
            <div className="version-card-header">
              <div className="version-fechas">
                <span className="version-fecha-desde">
                  Desde: {formatDateOnly(version.fecha_desde)}
                </span>
                <span className="version-fecha-hasta">
                  Hasta: {version.fecha_hasta ? formatDateOnly(version.fecha_hasta) : <strong>Vigente</strong>}
                </span>
              </div>
              {versiones.length > 1 && (
                <button
                  className="btn-tesla outline-subtle-danger sm"
                  onClick={() => handleEliminarVersion(version.id)}
                  disabled={cargando}
                >
                  Eliminar
                </button>
              )}
            </div>
            <div className="version-card-body">
              <PhoneTable>
                <table className="version-detail-table">
                  <thead>
                    <tr>
                      <th></th>
                      <th>Tier 1</th>
                      <th>Tier 2</th>
                      <th>Tier 3 (envío gratis)</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td className="version-row-label">Monto</td>
                      <td>${version.monto_tier1?.toLocaleString('es-AR')}</td>
                      <td>${version.monto_tier2?.toLocaleString('es-AR')}</td>
                      <td>${version.monto_tier3?.toLocaleString('es-AR')}</td>
                    </tr>
                    <tr>
                      <td className="version-row-label">Comisión</td>
                      <td>${version.comision_tier1?.toLocaleString('es-AR')}</td>
                      <td>${version.comision_tier2?.toLocaleString('es-AR')}</td>
                      <td>${version.comision_tier3?.toLocaleString('es-AR')}</td>
                    </tr>
                  </tbody>
                </table>
              </PhoneTable>
              <div className="version-params">
                <div className="version-param">
                  <span className="version-param-label">Varios</span>
                  <span className="version-param-value">{version.varios_porcentaje}%</span>
                </div>
                <div className="version-param">
                  <span className="version-param-label">Costo D</span>
                  <span className="version-param-value">{version.costo_d_porcentaje}%</span>
                </div>
                <div className="version-param">
                  <span className="version-param-label">Markup Cuotas</span>
                  <span className="version-param-value">{version.markup_adicional_cuotas}%</span>
                </div>
                <div className="version-param">
                  <span className="version-param-label">Grupo Comisión</span>
                  <span className="version-param-value">{version.grupo_comision_default}</span>
                </div>
                <div className="version-param">
                  <span className="version-param-label">Offset Flex</span>
                  <span className="version-param-value">{version.offset_flex != null ? `$${Number(version.offset_flex).toLocaleString('es-AR')}` : '—'}</span>
                </div>
                <div className="version-param">
                  <span className="version-param-label">TN Efectivo/Transf.</span>
                  <span className="version-param-value">{version.comision_tienda_nube || 1.0}%</span>
                </div>
                <div className="version-param">
                  <span className="version-param-label">TN Tarjeta</span>
                  <span className="version-param-value">{version.comision_tienda_nube_tarjeta || 3.0}%</span>
                </div>
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
