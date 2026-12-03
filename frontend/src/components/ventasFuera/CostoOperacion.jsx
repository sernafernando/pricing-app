import { Pencil } from 'lucide-react';

/** Code of the permission that types, replaces or removes a manual sale cost of ventas por fuera (audited). */
export const PERMISO_EDITAR_COSTO = 'ventas_fuera.editar_costo';

/**
 * The unit cost cell of a Métricas por fuera operation: a button that opens the inline edit with
 * `ventas_fuera.editar_costo`, plain text without it (the backend refuses the edit with 403 anyway).
 */
export function CostoUnitarioCelda({ puedeEditar, className, onEditar, children }) {
  if (!puedeEditar) return <span>{children}</span>;
  return (
    <button type="button" className={className} onClick={onEditar} aria-label="Editar costo unitario" title="Click para editar">
      {children}
    </button>
  );
}

/** The row action that opens ModalEditarCosto; nothing without `ventas_fuera.editar_costo`. */
export function EditarCostoBoton({ puedeEditar, sinCosto, className, onEditar }) {
  if (!puedeEditar) return null;
  const label = sinCosto ? 'Agregar costo' : 'Editar costo';
  return (
    <button type="button" onClick={onEditar} className={className} aria-label={label} title={label}>
      {sinCosto ? '+$' : <Pencil size={14} aria-hidden="true" />}
    </button>
  );
}
