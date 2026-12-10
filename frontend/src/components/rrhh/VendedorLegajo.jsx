import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { usePermisos } from '../../contexts/PermisosContext';
import { leerLegajos } from './legajosPorVendedor';

/**
 * A vendedor's name that opens their legajo ("que todo tenga que ver con todo"): a link to
 * /rrhh/empleados?empleado=<id> when the vendedor (`smId`) hangs from a legajo (Empleados → Vínculos). Only with
 * rrhh.gestionar, which that ficha needs; otherwise, without a legajo, or if the map cannot be read, plain text.
 */
export default function VendedorLegajo({ smId, children }) {
  const { tienePermiso } = usePermisos();
  const puede = tienePermiso('rrhh.gestionar') && smId != null;
  const [legajo, setLegajo] = useState(null);

  useEffect(() => {
    if (!puede) return undefined;
    let vigente = true;
    leerLegajos()
      .then((mapa) => vigente && setLegajo(mapa.get(smId) ?? null))
      .catch(() => {});
    return () => {
      vigente = false;
    };
  }, [puede, smId]);

  if (!puede || !legajo) return children;
  return (
    <Link to={`/rrhh/empleados?empleado=${legajo.empleado_id}`} title={`Ver legajo ${legajo.legajo} ${legajo.nombre}`}>
      {children}
    </Link>
  );
}
