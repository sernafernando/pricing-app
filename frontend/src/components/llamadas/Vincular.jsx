import api, { rrhhAPI } from '../../services/api';
import Buscador from './Buscador';

const buscarClientes = async (q) => {
  const { data } = await api.get('/crm/llamadas/clientes', { params: { q } });
  return data.map((c) => ({ id: c.cust_id, nombre: c.nombre || `Cliente ${c.cust_id}`, detalle: `#${c.cust_id}` }));
};

/** The number of a call becomes a phone of the customer picked (the contacts of its card), and so do all its calls. */
export function VincularCliente({ numero, onVinculado }) {
  return (
    <Buscador
      texto="Vincular a un cliente"
      titulo={`Vincular ${numero}`}
      nota="El número se suma a los teléfonos del cliente que elijas y todas sus llamadas quedan a su nombre."
      etiqueta="Nombre del cliente"
      buscar={buscarClientes}
      vincular={(cliente) => api.post(`/clientes/${cliente.id}/contactos`, { tipo: 'telefono', valor: numero })}
      onVinculado={onVinculado}
    />
  );
}

const buscarEmpleados = async (q) => {
  const { data } = await rrhhAPI.listarEmpleados({ search: q, estado: 'activo', page_size: 20 });
  return data.items.map((e) => ({ id: e.id, nombre: `${e.nombre} ${e.apellido}`, detalle: `Legajo ${e.legajo}` }));
};

/** The interno joins the ones the legajo already has; its vendedor and WhatsApp lines are sent back as they were. */
const sumarInterno = async (empleadoId, cuentaId) => {
  const { data } = await rrhhAPI.obtenerUnificacion(empleadoId);
  const internos = data.internos.map((i) => i.cuenta_id);
  return rrhhAPI.guardarUnificacion(empleadoId, {
    sm_id: data.usuario_id ? (data.sm_id ?? null) : null,
    phone_ids: data.usuario_id ? data.whatsapp.map((linea) => linea.phone_id) : [],
    anura_cuenta_ids: internos.includes(cuentaId) ? internos : [...internos, cuentaId],
    mover: false,
  });
};

export function VincularInterno({ cuentaId, nombre, onVinculado }) {
  return (
    <Buscador
      texto="Vincular a una persona"
      titulo={`Vincular el interno ${nombre}`}
      nota="El interno se suma al legajo de la persona que elijas y sus llamadas pasan a mostrar su nombre."
      etiqueta="Nombre de la persona"
      buscar={buscarEmpleados}
      vincular={(empleado) => sumarInterno(empleado.id, cuentaId)}
      onVinculado={onVinculado}
    />
  );
}
