import { useEffect, useState } from 'react';
import { costoSiOverrideAPI } from '../../services/api';

/** Data and formats of the costo SI override (costo-si-override), shared by the ficha's read-only data and its block. */

/** Today as `YYYY-MM-DD` in the user's day (never UTC: it would be tomorrow at night). */
export function hoy() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

/** `2026-11-01` -> `01/11/2026` (or `01/11` without the year), read as text so no timezone moves the day. */
export function fecha(iso, conAnio = true) {
  if (!iso) return '—';
  const [anio, mes, dia] = iso.slice(0, 10).split('-');
  return conAnio ? `${dia}/${mes}/${anio}` : `${dia}/${mes}`;
}

const modo = (seActualiza) => (seActualiza ? 'se actualiza solo' : 'fijo');

/**
 * The product's costo SI override data (`GET /productos/{item_id}/costo-si-override`): `datos` is null while loading,
 * `error` is set when the read failed. `recargar` reads it again.
 */
export function useCostoSiOverride(itemId) {
  const [estado, setEstado] = useState({ datos: null, error: false });
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let vigente = true;
    costoSiOverrideAPI
      .leer(itemId)
      .then(({ data }) => vigente && setEstado({ datos: data, error: false }))
      .catch(() => vigente && setEstado((prev) => ({ ...prev, error: true })));
    return () => {
      vigente = false;
    };
  }, [itemId, version]);

  return { ...estado, recargar: () => setVersion((v) => v + 1) };
}

/** The badge of the override in force, e.g. "Override desde 01/11 · fijo · Gabe"; null without one. */
export function badgeOverride(datos) {
  const vigente = datos?.overrides?.find((o) => o.id === datos.vigente_id && !o.anulado);
  if (!vigente) return null;
  return ['Override desde ' + fecha(vigente.fecha_desde, false), modo(vigente.se_actualiza), vigente.usuario?.nombre]
    .filter(Boolean)
    .join(' · ');
}

