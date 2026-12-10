import api from '../../services/api';

/**
 * The vendedor (`sm_id`) → legajo map, from #2555's GET /rrhh/unificacion/opciones (each vendedor with the legajo
 * that holds it). Read once per page load and shared by every name on screen; a failed read is not kept, so the next
 * screen asks again. Resolves to a Map of sm_id → {empleado_id, legajo, nombre}.
 */
let pedido = null;

export function leerLegajos() {
  if (!pedido) {
    pedido = api
      .get('/rrhh/unificacion/opciones')
      .then(({ data }) => new Map(data.vendedores.filter((v) => v.legajo).map((v) => [v.sm_id, v.legajo])))
      .catch((err) => {
        pedido = null;
        throw err;
      });
  }
  return pedido;
}

/** Forget the map (tests, or after the links change). */
export function olvidarLegajos() {
  pedido = null;
}
