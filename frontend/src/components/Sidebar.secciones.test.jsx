/**
 * Menu grouping (owner: "no existe el menú CRM, lo metiste todo dentro de operaciones, se hizo un choclo tremendo"):
 * the sales screens live in CRM, the calendar in Organización, WhatsApp's status in Gestión, and Operaciones keeps the
 * warehouse and logistics. Only the grouping changes: same routes, same permissions, and a section with nothing the
 * user may open is not shown.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import Sidebar from './Sidebar';
import { reiniciarMenuPersonal } from '../store/menuPersonalStore';

const mockApi = vi.hoisted(() => ({ get: vi.fn(), guardar: vi.fn(), restablecer: vi.fn() }));
vi.mock('../services/api', () => ({
  marcasPmAPI: { misTitularidades: () => Promise.resolve({ data: { total: 0 } }) },
  menuPersonalAPI: mockApi,
}));

const permisos = vi.hoisted(() => ({ todos: true, lista: new Set() }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    tienePermiso: (codigo) => permisos.todos || permisos.lista.has(codigo),
    tieneAlgunPermiso: (codigos) => permisos.todos || codigos.some((codigo) => permisos.lista.has(codigo)),
  }),
}));

/** Section title -> the labels of its links, in order, with every section open. */
async function menu() {
  const user = userEvent.setup();
  renderWithRouter(<Sidebar />, { initialEntries: ['/'] });
  await waitFor(() => expect(mockApi.get).toHaveBeenCalled());
  await user.click(screen.getByRole('button', { name: 'Expandir todos' }));
  const secciones = {};
  for (const header of screen.getAllByRole('button', { expanded: true })) {
    const titulo = header.textContent.trim();
    const items = header.parentElement.querySelectorAll('a');
    secciones[titulo] = [...items].map((a) => a.textContent.replace(/Nuevo$/, '').trim());
  }
  return secciones;
}

beforeEach(() => {
  vi.clearAllMocks();
  reiniciarMenuPersonal();
  localStorage.clear();
  permisos.todos = true;
  permisos.lista = new Set();
  mockApi.get.mockResolvedValue({ data: { ocultos: [], inicio: null } });
});

describe('Sidebar sections', () => {
  it('Inicio is the first section and holds Mis pendientes; Consultas no longer does', async () => {
    const secciones = await menu();
    expect(Object.keys(secciones)[0]).toBe('Inicio');
    expect(secciones.Inicio).toEqual(['Mis pendientes']);
    expect(secciones.Consultas).not.toContain('Mis pendientes');
  });

  it('CRM holds the sales screens, right after Operaciones', async () => {
    const secciones = await menu();
    expect(secciones.CRM).toEqual(['Mi día', 'Clientes', 'Venta por fuera', 'WhatsApp', 'Mail', 'Llamadas', 'Actividad del equipo', 'Oportunidades', 'Métricas del pipeline', 'Etapas del pipeline', 'Números para vincular']);
    const titulos = Object.keys(secciones);
    expect(titulos.indexOf('CRM')).toBe(titulos.indexOf('Operaciones') + 1);
  });

  it('Organización holds the calendar; Estado de WhatsApp closes Gestión', async () => {
    const secciones = await menu();
    expect(secciones['Organización']).toEqual(['Calendario', 'Tareas']);
    expect(secciones['Gestión'].at(-1)).toBe('Estado de WhatsApp');
  });

  it('Operaciones keeps the warehouse and logistics screens only', async () => {
    const secciones = await menu();
    expect(secciones.Operaciones).toEqual([
      'Preparación',
      'Producción',
      'Prearmado',
      'Seriar productos',
      'Configuración',
      'Reescribir ^LH',
      'Gestión Full',
    ]);
  });

  it('a user with none of the CRM permissions does not see CRM, and still sees the calendar', async () => {
    permisos.todos = false;
    permisos.lista = new Set(['ordenes.ver_preparacion', 'calendario.ver']);
    const secciones = await menu();
    expect(secciones.CRM).toBeUndefined();
    expect(secciones['Organización']).toEqual(['Calendario']);
    expect(secciones.Operaciones).toEqual(['Preparación']);
  });
});
