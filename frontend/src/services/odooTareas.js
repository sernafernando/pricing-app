import api from './api';

const TAREAS = '/odoo/tareas';

/**
 * Odoo tasks through Pricing's proxy (study §8.4): every call runs in Odoo with the logged-in person's own key, so
 * Odoo's rights decide what is seen and allowed. Errors come as `{detail}` (403, 404, 422, 503).
 */
export const odooTareasAPI = {
  /** Active projects: `[{id, nombre, mis_abiertas}]`. */
  proyectos: async () => (await api.get(`${TAREAS}/proyectos`)).data,

  /** A project's board `{etapas: [{id, nombre, plegada}], tareas}`; folded columns' tasks only with `plegadas`. */
  tablero: async (proyectoId, { plegadas = false } = {}) =>
    (await api.get(`${TAREAS}/proyectos/${proyectoId}/tablero`, { params: plegadas ? { plegadas: 1 } : {} })).data,

  /** My open tasks across projects, by deadline; `custId` narrows to one customer. */
  mias: async ({ custId } = {}) => (await api.get(`${TAREAS}/mias`, { params: custId ? { cust_id: custId } : {} })).data,

  /**
   * One task (`TareaOut`), to open it from a link (`/tareas?tarea=`, the bell). Endpoint proposed by menu for P8,
   * pending odoo's confirmation.
   */
  tarea: async (id) => (await api.get(`${TAREAS}/${id}`)).data,

  /** Pricing teams, as a shortcut to pick project members (needs odoo.proyectos): `[{id, nombre, usuario_ids}]`. */
  equipos: async () => (await api.get(`${TAREAS}/equipos`)).data,

  /** One project to edit (needs odoo.proyectos): `{id, nombre, miembros: [{usuario_id, nombre}], etapas}`. */
  proyecto: async (id) => (await api.get(`${TAREAS}/proyectos/${id}`)).data,

  /** A new project `{nombre, miembros: [usuario_id]}` (needs odoo.proyectos); answers the project. */
  crearProyecto: async (proyecto) => (await api.post(`${TAREAS}/proyectos`, proyecto)).data,

  /** Writes only the fields given (`{nombre?, miembros?}`); answers the project. */
  editarProyecto: async (id, cambios) => (await api.patch(`${TAREAS}/proyectos/${id}`, cambios)).data,

  /** A project's stages in their new order, `[{id | null, nombre}]` (null = a new stage); answers the stages. */
  guardarEtapas: async (id, etapas) => (await api.put(`${TAREAS}/proyectos/${id}/etapas`, { etapas })).data,

  /** Pricing users with an Odoo twin, to assign: `[{usuario_id, nombre}]`. */
  personas: async () => (await api.get('/odoo/personas')).data,

  /** A new task (`TareaCrear`); answers the task. */
  crear: async (tarea) => (await api.post(TAREAS, tarea)).data,

  /** Writes only the fields given (`TareaEditar`); answers the task. */
  editar: async (id, cambios) => (await api.patch(`${TAREAS}/${id}`, cambios)).data,

  /** Moves a task to `etapaId`, right after the card `despuesDeId` (null = first in the column). */
  mover: async (id, { etapaId, despuesDeId }) =>
    (await api.post(`${TAREAS}/${id}/mover`, { etapa_id: etapaId, despues_de_id: despuesDeId })).data,
};
