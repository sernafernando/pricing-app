/**
 * The Tareas API module calls exactly the proxy endpoints of study §8.4 (odoo's P4) and `/odoo/personas`.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import api from './api';
import { odooTareasAPI } from './odooTareas';

vi.mock('./api', () => ({ default: { get: vi.fn(), post: vi.fn(), patch: vi.fn() } }));

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockResolvedValue({ data: ['ok'] });
  api.post.mockResolvedValue({ data: { id: 1 } });
  api.patch.mockResolvedValue({ data: { id: 1 } });
});

describe('odooTareasAPI', () => {
  it('reads projects, a board (folded columns only when asked), my tasks and the people', async () => {
    expect(await odooTareasAPI.proyectos()).toEqual(['ok']);
    expect(api.get).toHaveBeenLastCalledWith('/odoo/tareas/proyectos');

    await odooTareasAPI.tablero(7);
    expect(api.get).toHaveBeenLastCalledWith('/odoo/tareas/proyectos/7/tablero', { params: {} });
    await odooTareasAPI.tablero(7, { plegadas: true });
    expect(api.get).toHaveBeenLastCalledWith('/odoo/tareas/proyectos/7/tablero', { params: { plegadas: 1 } });

    await odooTareasAPI.mias();
    expect(api.get).toHaveBeenLastCalledWith('/odoo/tareas/mias', { params: {} });
    await odooTareasAPI.mias({ custId: 4410 });
    expect(api.get).toHaveBeenLastCalledWith('/odoo/tareas/mias', { params: { cust_id: 4410 } });

    await odooTareasAPI.tarea(31);
    expect(api.get).toHaveBeenLastCalledWith('/odoo/tareas/31');

    await odooTareasAPI.personas();
    expect(api.get).toHaveBeenLastCalledWith('/odoo/personas');
  });

  it('creates, edits and moves a task', async () => {
    expect(await odooTareasAPI.crear({ proyecto_id: 7, nombre: 'Llamar' })).toEqual({ id: 1 });
    expect(api.post).toHaveBeenLastCalledWith('/odoo/tareas', { proyecto_id: 7, nombre: 'Llamar' });

    await odooTareasAPI.editar(3, { nombre: 'Llamar a Juan' });
    expect(api.patch).toHaveBeenLastCalledWith('/odoo/tareas/3', { nombre: 'Llamar a Juan' });

    await odooTareasAPI.mover(3, { etapaId: 2, despuesDeId: null });
    expect(api.post).toHaveBeenLastCalledWith('/odoo/tareas/3/mover', { etapa_id: 2, despues_de_id: null });
  });
});
