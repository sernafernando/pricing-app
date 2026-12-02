import { COLORES_DISPONIBLES } from './tiendaCellUtils';

/** The row actions: info, pricing detail, history, cuotas config, color and banlist, each behind its permission. */
export function AccionesCell({ p, ctx }) {
  const {
    puedeEditar, puedeMarcarColor, user, setProductoInfo, setMostrarModalInfo, setProductoSeleccionado, verAuditoria, abrirModalConfig, colorDropdownAbierto, setColorDropdownAbierto, cambiarColorProducto, abrirModalBan,
  } = ctx;
  return (
    <>
      <div className="table-actions-group">
        <button
          onClick={() => {
            setProductoInfo(p.item_id);
            setMostrarModalInfo(true);
          }}
          className="btn-tesla outline-subtle-primary icon-only sm"
          title="Información del producto"
          aria-label="Información del producto"
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 15h-2v-6h2v6zm0-8h-2V7h2v2z"/></svg>
        </button>
        {puedeEditar && (
          <button
            onClick={() => setProductoSeleccionado(p)}
            className="btn-tesla outline-subtle-primary icon-only sm"
            title="Ver detalle"
            aria-label="Ver detalle del producto"
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M15.5 14h-.79l-.28-.27A6.471 6.471 0 0 0 16 9.5 6.5 6.5 0 1 0 9.5 16c1.61 0 3.09-.59 4.23-1.57l.27.28v.79l5 4.99L20.49 19l-4.99-5zm-6 0C7.01 14 5 11.99 5 9.5S7.01 5 9.5 5 14 7.01 14 9.5 11.99 14 9.5 14z"/></svg>
          </button>
        )}
        <button
          onClick={() => verAuditoria(p.item_id)}
          className="btn-tesla outline-subtle-primary icon-only sm"
          title="Ver historial de cambios"
          aria-label="Ver historial de cambios"
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M14 2H6c-1.1 0-1.99.9-1.99 2L4 20c0 1.1.89 2 1.99 2H18c1.1 0 2-.9 2-2V8l-6-6zm2 16H8v-2h8v2zm0-4H8v-2h8v2zm-3-5V3.5L18.5 9H13z"/></svg>
        </button>
        {puedeEditar && (
          <button
            onClick={() => abrirModalConfig(p)}
            className="btn-tesla outline-subtle-primary icon-only sm"
            title="Configuración de cuotas"
            aria-label="Configuración de cuotas"
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M19.14 12.94c.04-.3.06-.61.06-.94 0-.32-.02-.64-.07-.94l2.03-1.58a.49.49 0 0 0 .12-.61l-1.92-3.32a.488.488 0 0 0-.59-.22l-2.39.96c-.5-.38-1.03-.7-1.62-.94L14.4 2.81c-.04-.24-.24-.41-.48-.41h-3.84c-.24 0-.43.17-.47.41l-.36 2.54c-.59.24-1.13.57-1.62.94l-2.39-.96c-.22-.08-.47 0-.59.22L2.74 8.87c-.12.21-.08.47.12.61l2.03 1.58c-.05.3-.09.63-.09.94s.02.64.07.94l-2.03 1.58a.49.49 0 0 0-.12.61l1.92 3.32c.12.22.37.29.59.22l2.39-.96c.5.38 1.03.7 1.62.94l.36 2.54c.05.24.24.41.48.41h3.84c.24 0 .44-.17.47-.41l.36-2.54c.59-.24 1.13-.56 1.62-.94l2.39.96c.22.08.47 0 .59-.22l1.92-3.32c.12-.22.07-.47-.12-.61l-2.01-1.58zM12 15.6c-1.98 0-3.6-1.62-3.6-3.6s1.62-3.6 3.6-3.6 3.6 1.62 3.6 3.6-1.62 3.6-3.6 3.6z"/></svg>
          </button>
        )}
        {puedeMarcarColor && (
        <div className="relative inline-block">
          <button
            onClick={() => setColorDropdownAbierto(colorDropdownAbierto === p.item_id ? null : p.item_id)}
            className="btn-tesla outline-subtle-primary icon-only sm"
            title="Marcar con color"
            aria-label="Marcar producto con color"
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M12 3c-4.97 0-9 4.03-9 9s4.03 9 9 9c.83 0 1.5-.67 1.5-1.5 0-.39-.15-.74-.39-1.01-.23-.26-.38-.61-.38-.99 0-.83.67-1.5 1.5-1.5H16c2.76 0 5-2.24 5-5 0-4.42-4.03-8-9-8zm-5.5 9c-.83 0-1.5-.67-1.5-1.5S5.67 9 6.5 9 8 9.67 8 10.5 7.33 12 6.5 12zm3-4C8.67 8 8 7.33 8 6.5S8.67 5 9.5 5s1.5.67 1.5 1.5S10.33 8 9.5 8zm5 0c-.83 0-1.5-.67-1.5-1.5S13.67 5 14.5 5s1.5.67 1.5 1.5S15.33 8 14.5 8zm3 4c-.83 0-1.5-.67-1.5-1.5S16.67 9 17.5 9s1.5.67 1.5 1.5-.67 1.5-1.5 1.5z"/></svg>
          </button>
          {colorDropdownAbierto === p.item_id && (
            <div className="color-dropdown">
              {COLORES_DISPONIBLES.map(c => (
                <button
                  key={c.id || 'sin-color'}
                  className="color-option"
                  style={{
                    backgroundColor: c.color,
                    color: c.colorTexto,
                    border: c.id === p.color_marcado_tienda ? '2px solid var(--text-primary)' : '1px solid var(--border-secondary)'
                  }}
                   onClick={() => { cambiarColorProducto(p.item_id, c.id); setColorDropdownAbierto(null); }}
                  title={c.nombre}
                  aria-label={`Marcar producto como ${c.nombre}`}
                >
                  {c.nombre}
                </button>
              ))}
            </div>
          )}
        </div>
        )}
        {['SUPERADMIN', 'ADMIN'].includes(user?.rol) && (
          <button
            onClick={() => abrirModalBan(p)}
            className="btn-tesla outline-subtle-danger icon-only sm"
            title="Agregar a banlist"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"/><line x1="4.93" y1="4.93" x2="19.07" y2="19.07"/></svg>
          </button>
        )}
      </div>
    </>
  );
}
