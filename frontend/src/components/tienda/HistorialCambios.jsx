/**
 * A product's change history (`GET /productos/{id}/auditoria`) as a table: date (Argentina time), user, kind of
 * change and the values before / after. Shared by the page's "Historial de Cambios" modal and the row panel's
 * Historial tab, so both read the same. Moved from pages/Tienda.jsx unchanged.
 */

const TIPOS_ACCION = {
  modificar_precio_clasica: '💰 Precio Clásica',
  modificar_precio_web: '🌐 Precio Web',
  activar_rebate: '✅ Activar Rebate',
  desactivar_rebate: '❌ Desactivar Rebate',
  modificar_porcentaje_rebate: '📊 % Rebate',
  marcar_out_of_cards: '🚫 Out of Cards ON',
  desmarcar_out_of_cards: '✅ Out of Cards OFF',
  activar_web_transferencia: '✅ Web Transf. ON',
  desactivar_web_transferencia: '❌ Web Transf. OFF',
  modificacion_masiva: '📦 Modificación Masiva',
};

const formatearTipoAccion = (tipo) => TIPOS_ACCION[tipo] || tipo;

// The server stores UTC without a zone: read it as UTC and show it in Argentina's time.
const formatearFechaGMT3 = (fechaString) => new Date(`${fechaString}Z`).toLocaleString('es-AR', {
  day: '2-digit',
  month: '2-digit',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
  timeZone: 'America/Argentina/Buenos_Aires',
});

const formatearValores = (valores) => {
  // Empty after the server hid a cost the user may not see: a dash, never a blank cell.
  if (!valores || Object.keys(valores).length === 0) return '-';
  return Object.entries(valores).map(([key, value]) => (
    <div key={key}>
      <strong>{key}:</strong> {typeof value === 'number' ? value.toFixed(2) : String(value)}
    </div>
  ));
};

/** @param {{ datos: Array<object> }} props The audit entries, newest first as the server sends them. */
export function HistorialCambios({ datos }) {
  if (datos.length === 0) return <p className="text-muted">No hay cambios registrados</p>;
  return (
    <table className="table">
      <thead className="table-head">
        <tr>
          <th>Fecha</th>
          <th>Usuario</th>
          <th>Tipo de Cambio</th>
          <th>Valores Anteriores</th>
          <th>Valores Nuevos</th>
        </tr>
      </thead>
      <tbody className="table-tesla-body">
        {datos.map((item) => (
          <tr key={item.id}>
            <td>{formatearFechaGMT3(item.fecha_cambio)}</td>
            <td>
              <div>
                <strong>{item.usuario_nombre}</strong>
                <br />
                <small className="text-muted">{item.usuario_email}</small>
              </div>
            </td>
            <td>{formatearTipoAccion(item.tipo_accion)}</td>
            <td className="text-09em">{formatearValores(item.valores_anteriores)}</td>
            <td className="text-09em">{formatearValores(item.valores_nuevos)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
