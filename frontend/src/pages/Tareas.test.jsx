/**
 * Tareas (Odoo tasks kanban, study §8.4): a project's board with its columns (Odoo stages) and cards, created, edited
 * and moved through `/odoo/tareas` (mocked here), plus "Mis tareas" across projects. dnd-kit gestures do not run in
 * jsdom: `DndContext` is mocked to capture the screen's real `onDragEnd`, then called with the ids a drop would give
 * (as in TicketsBoard.test.jsx). Invented names.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import Tareas from './Tareas';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), put: vi.fn() } }));
const permisos = vi.hoisted(() => ({ codigos: new Set() }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => permisos.codigos.has(code) }),
}));
const dnd = vi.hoisted(() => ({ onDragEnd: null }));
vi.mock('@dnd-kit/core', async (importOriginal) => {
  const real = await importOriginal();
  return {
    ...real,
    DndContext: ({ onDragEnd, children }) => {
      dnd.onDragEnd = onDragEnd;
      return children;
    },
  };
});

const PROYECTOS = [
  { id: 7, nombre: 'Ventas mayoristas', mis_abiertas: 2 },
  { id: 8, nombre: 'Depósito', mis_abiertas: 0 },
];
const PERSONAS = [
  { usuario_id: 5, nombre: 'Ana Gómez' },
  { usuario_id: 9, nombre: 'Carla Méndez' },
];
const tarea = (extra) => ({
  proyecto: { id: 7, nombre: 'Ventas mayoristas' },
  asignados: [],
  vence: null,
  vencida: false,
  prioridad: 0,
  estado: '01_in_progress',
  etiquetas: [],
  descripcion: null,
  cust_id: null,
  ref: null,
  ...extra,
});
const LLAMAR = tarea({
  id: 31,
  nombre: 'Llamar a Quiroga',
  etapa_id: 1,
  orden: 1,
  asignados: [{ usuario_id: 5, nombre: 'Ana Gómez' }],
  vence: '2026-12-08T23:59:59-03:00',
  vencida: true,
  prioridad: 1,
  etiquetas: ['Cobranza'],
  descripcion: 'Saldo de noviembre',
  cust_id: 4410,
});
const COTIZAR = tarea({ id: 32, nombre: 'Cotizar notebooks', etapa_id: 1, orden: 2 });
const ENVIAR = tarea({ id: 33, nombre: 'Enviar catálogo', etapa_id: 2, orden: 1 });
const ARCHIVADA = tarea({ id: 34, nombre: 'Pedido viejo', etapa_id: 3, orden: 1, estado: '1_done' });
const ETAPAS = [
  { id: 1, nombre: 'Por hacer', plegada: false },
  { id: 2, nombre: 'En curso', plegada: false },
  { id: 3, nombre: 'Hecho', plegada: true },
];

let tablero;
function respuestas() {
  api.get.mockImplementation((url, config) => {
    if (url === '/odoo/tareas/proyectos') return Promise.resolve({ data: PROYECTOS });
    if (url === '/odoo/calendario/personas') return Promise.resolve({ data: PERSONAS });
    if (url === '/odoo/tareas/mias') return Promise.resolve({ data: [LLAMAR, ENVIAR] });
    if (url === '/odoo/tareas/31') return Promise.resolve({ data: LLAMAR });
    if (url === '/odoo/tareas/50') return Promise.resolve({ data: tarea({ id: 50, nombre: 'Ordenar depósito', etapa_id: 1, orden: 1, proyecto: { id: 8, nombre: 'Depósito' } }) });
    if (url === '/odoo/tareas/99') return Promise.reject({ response: { status: 404, data: { detail: 'Esa tarea no existe o no la podés ver.' } } });
    if (url.startsWith('/odoo/tareas/proyectos/')) {
      const plegadas = config?.params?.plegadas === 1;
      return Promise.resolve({ data: { etapas: ETAPAS, tareas: plegadas ? [...tablero, ARCHIVADA] : tablero } });
    }
    return Promise.reject(new Error(`unexpected GET ${url}`));
  });
}

function renderTareas(ruta = '/tareas') {
  return render(
    <MemoryRouter initialEntries={[ruta]}>
      <Tareas />
    </MemoryRouter>,
  );
}

const columna = (nombre) => screen.getByRole('region', { name: nombre });
const dialogo = async (titulo) => (await screen.findByRole('heading', { name: titulo })).closest('.modal-tesla');
const sinDialogo = () => expect(document.querySelector('.modal-tesla')).toBeNull();
const llamadasTablero = () => api.get.mock.calls.filter(([url]) => url.startsWith('/odoo/tareas/proyectos/'));

beforeEach(() => {
  vi.clearAllMocks();
  dnd.onDragEnd = null;
  tablero = [LLAMAR, COTIZAR, ENVIAR];
  permisos.codigos = new Set(['odoo.calendario_tareas']);
  respuestas();
});

const administra = () => permisos.codigos.add('odoo.proyectos');

describe('Tareas: board', () => {
  it('shows the first project with its columns in order and each card in its column', async () => {
    renderTareas();

    expect(await screen.findByText('Llamar a Quiroga')).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/odoo/tareas/proyectos/7/tablero', { params: {} });
    expect(screen.getByLabelText('Proyecto')).toHaveValue('7');
    const columnas = screen.getAllByRole('region').map((r) => r.getAttribute('aria-label'));
    expect(columnas).toEqual(['Por hacer', 'En curso', 'Hecho']);
    expect(within(columna('Por hacer')).getAllByRole('button', { name: /^Abrir / }).map((b) => b.textContent)).toEqual([
      expect.stringContaining('Llamar a Quiroga'),
      expect.stringContaining('Cotizar notebooks'),
    ]);
    expect(within(columna('En curso')).getByText('Enviar catálogo')).toBeInTheDocument();
    const card = within(columna('Por hacer')).getByRole('button', { name: 'Abrir Llamar a Quiroga' });
    expect(within(card).getByText('Ana Gómez')).toBeInTheDocument();
    expect(within(card).getByText('Cobranza')).toBeInTheDocument();
    expect(within(card).getByLabelText('Prioritaria')).toBeInTheDocument();
    expect(within(card).getByText(/Venció 08\/12/)).toBeInTheDocument();
  });

  it('a folded column loads its tasks only when asked', async () => {
    const user = userEvent.setup();
    renderTareas();
    await screen.findByText('Llamar a Quiroga');
    expect(screen.queryByText('Pedido viejo')).not.toBeInTheDocument();

    await user.click(within(columna('Hecho')).getByRole('button', { name: 'Ver tareas' }));

    expect(await screen.findByText('Pedido viejo')).toBeInTheDocument();
    expect(api.get).toHaveBeenLastCalledWith('/odoo/tareas/proyectos/7/tablero', { params: { plegadas: 1 } });
  });

  it('choosing another project loads its board and keeps it in the address', async () => {
    const user = userEvent.setup();
    renderTareas();
    await screen.findByText('Llamar a Quiroga');

    await user.selectOptions(screen.getByLabelText('Proyecto'), '8');

    await waitFor(() => expect(api.get).toHaveBeenLastCalledWith('/odoo/tareas/proyectos/8/tablero', { params: {} }));
  });

  it('opens the project in the address', async () => {
    renderTareas('/tareas?proyecto=8');
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/odoo/tareas/proyectos/8/tablero', { params: {} }));
    expect(llamadasTablero().every(([url]) => url.endsWith('/8/tablero'))).toBe(true);
  });

  it('dragging a card to another column moves it at once, saves stage and place, then reloads the board', async () => {
    renderTareas();
    await screen.findByText('Llamar a Quiroga');
    let guardar;
    api.post.mockImplementation(() => new Promise((resolve) => (guardar = resolve)));
    const antes = llamadasTablero().length;

    act(() => {
      dnd.onDragEnd({ active: { id: 'tarea-32' }, over: { id: 'etapa-2' } }); // the save stays pending
    });

    expect(within(columna('En curso')).getByText('Cotizar notebooks')).toBeInTheDocument();
    expect(api.post).toHaveBeenCalledWith('/odoo/tareas/32/mover', { etapa_id: 2, despues_de_id: 33 });
    tablero = [LLAMAR, { ...COTIZAR, etapa_id: 2, orden: 2 }, ENVIAR];
    await act(async () => guardar({ data: { ...COTIZAR, etapa_id: 2 } }));
    await waitFor(() => expect(llamadasTablero().length).toBe(antes + 1));
    expect(within(columna('En curso')).getByText('Cotizar notebooks')).toBeInTheDocument();
  });

  it('dropping a card above another one saves the card it follows', async () => {
    renderTareas();
    await screen.findByText('Llamar a Quiroga');
    api.post.mockResolvedValue({ data: ENVIAR });

    await act(async () => dnd.onDragEnd({ active: { id: 'tarea-33' }, over: { id: 'tarea-32' } }));

    expect(api.post).toHaveBeenCalledWith('/odoo/tareas/33/mover', { etapa_id: 1, despues_de_id: 31 });
  });

  it('a drop that changes nothing saves nothing', async () => {
    renderTareas();
    await screen.findByText('Llamar a Quiroga');

    await act(async () => dnd.onDragEnd({ active: { id: 'tarea-32' }, over: { id: 'etapa-1' } }));

    expect(api.post).not.toHaveBeenCalled();
  });

  it('a refused move puts the card back and says why', async () => {
    renderTareas();
    await screen.findByText('Llamar a Quiroga');
    api.post.mockRejectedValue({
      response: { status: 403, data: { error: { code: 'sin_permiso_odoo', message: 'No tenés permiso en Odoo para eso' } } },
    });

    await act(async () => dnd.onDragEnd({ active: { id: 'tarea-32' }, over: { id: 'etapa-2' } }));

    expect(await screen.findByRole('alert')).toHaveTextContent('No tenés permiso en Odoo para eso');
    expect(within(columna('Por hacer')).getByText('Cotizar notebooks')).toBeInTheDocument();
    expect(within(columna('En curso')).queryByText('Cotizar notebooks')).not.toBeInTheDocument();
  });

  it('shows why Odoo could not be read', async () => {
    api.get.mockRejectedValue({ response: { status: 503, data: { detail: 'Odoo no responde. Probá en un rato.' } } });
    renderTareas();

    expect(await screen.findByRole('alert')).toHaveTextContent('Odoo no responde. Probá en un rato.');
  });

  it('with no project, tells who cannot create them to ask to be added, and offers no task nor project', async () => {
    api.get.mockImplementation((url) =>
      url === '/odoo/tareas/proyectos' ? Promise.resolve({ data: [] }) : Promise.reject(new Error(url)),
    );
    renderTareas();

    expect(await screen.findByText('No tenés proyectos: pedile a quien administra proyectos que te sume')).toBeInTheDocument();
    expect(screen.queryByText('No hay proyectos activos en Odoo.')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Nueva tarea' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Nuevo proyecto' })).not.toBeInTheDocument();
  });

  it('with no project, who manages projects is invited to create the first one', async () => {
    administra();
    api.get.mockImplementation((url) =>
      url === '/odoo/tareas/proyectos' ? Promise.resolve({ data: [] }) : Promise.reject(new Error(url)),
    );
    renderTareas();

    expect(await screen.findByText('Todavía no hay proyectos: creá el primero con «Nuevo proyecto».')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Nuevo proyecto' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Nueva tarea' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Editar proyecto' })).not.toBeInTheDocument();
  });
});

describe('Tareas: projects', () => {
  it('without odoo.proyectos there is no button to create or edit projects', async () => {
    renderTareas();
    await screen.findByText('Llamar a Quiroga');

    expect(screen.getByRole('button', { name: 'Nueva tarea' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Nuevo proyecto' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Editar proyecto' })).not.toBeInTheDocument();
  });

  it('with odoo.proyectos both buttons appear, and "Editar proyecto" opens the selected one', async () => {
    administra();
    const user = userEvent.setup();
    renderTareas();
    await screen.findByText('Llamar a Quiroga');
    api.get.mockImplementation((url) => {
      if (url === '/odoo/tareas/proyectos/7')
        return Promise.resolve({ data: { id: 7, nombre: 'Ventas mayoristas', miembros: [], etapas: ETAPAS } });
      if (url === '/odoo/calendario/personas') return Promise.resolve({ data: PERSONAS });
      return Promise.reject(new Error(`unexpected GET ${url}`));
    });

    expect(screen.getByRole('button', { name: 'Nuevo proyecto' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Editar proyecto' }));

    const modal = await dialogo('Editar proyecto');
    expect(await within(modal).findByDisplayValue('Ventas mayoristas')).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/odoo/tareas/proyectos/7');
  });

  it('creating the first project reloads the list and opens its board', async () => {
    administra();
    const user = userEvent.setup();
    let lista = [];
    api.get.mockImplementation((url) => {
      if (url === '/odoo/tareas/proyectos') return Promise.resolve({ data: lista });
      if (url === '/odoo/calendario/personas') return Promise.resolve({ data: PERSONAS });
      if (url === '/odoo/tareas/proyectos/21/tablero') return Promise.resolve({ data: { etapas: ETAPAS, tareas: [] } });
      return Promise.reject(new Error(`unexpected GET ${url}`));
    });
    renderTareas();
    await user.click(await screen.findByRole('button', { name: 'Nuevo proyecto' }));
    const modal = await dialogo('Nuevo proyecto');
    api.post.mockImplementation(() => {
      lista = [{ id: 21, nombre: 'Compras', mis_abiertas: 0 }];
      return Promise.resolve({ data: { id: 21, nombre: 'Compras', miembros: [], etapas: [] } });
    });

    await user.type(within(modal).getByLabelText('Nombre'), 'Compras');
    await user.click(within(modal).getByRole('button', { name: 'Crear' }));

    await waitFor(sinDialogo);
    expect(api.post).toHaveBeenCalledWith('/odoo/tareas/proyectos', { nombre: 'Compras', miembros: [] });
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/odoo/tareas/proyectos/21/tablero', { params: {} }));
    expect(screen.getByLabelText('Proyecto')).toHaveValue('21');
  });
});

describe('Tareas: create and edit', () => {
  it('a column’s "+" creates a task in that column with its assignees, deadline and priority', async () => {
    const user = userEvent.setup();
    renderTareas();
    await screen.findByText('Llamar a Quiroga');
    api.post.mockResolvedValue({ data: tarea({ id: 40, nombre: 'Revisar stock', etapa_id: 2, orden: 2 }) });

    await user.click(within(columna('En curso')).getByRole('button', { name: 'Nueva tarea en En curso' }));
    const modal = await dialogo('Nueva tarea');
    await user.type(within(modal).getByLabelText('Nombre'), 'Revisar stock');
    const asignados = await within(modal).findByRole('group', { name: 'Personas asignadas' });
    await user.type(within(asignados).getByPlaceholderText('Buscar persona...'), 'carla');
    await user.click(await within(asignados).findByLabelText('Carla Méndez'));
    await user.type(within(modal).getByLabelText('Vence'), '2026-12-11');
    await user.click(within(modal).getByLabelText('Prioritaria'));
    await user.type(within(modal).getByLabelText('Descripción'), 'Contar notebooks');
    await user.click(within(modal).getByRole('button', { name: 'Crear' }));

    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/odoo/tareas', {
        proyecto_id: 7,
        nombre: 'Revisar stock',
        etapa_id: 2,
        asignados: [9],
        vence: '2026-12-11T23:59:59-03:00',
        prioridad: 1,
        descripcion: 'Contar notebooks',
      }),
    );
    await waitFor(sinDialogo);
    expect(llamadasTablero().length).toBe(2); // reloaded after creating
  });

  it('the signed-in user can take a task, and sees himself ticked on a task of his', async () => {
    // The global authStore mock (src/test/setup.js) signs in { id: 1, nombre: 'Test User' }; the people route leaves
    // the signed-in user out, so the modal adds him.
    tablero = [...tablero, tarea({ id: 35, nombre: 'Mía', etapa_id: 1, orden: 3, asignados: [{ usuario_id: 1, nombre: null }] })];
    const user = userEvent.setup();
    renderTareas();
    await user.click(await screen.findByRole('button', { name: 'Abrir Mía' }));
    let modal = await dialogo('Editar tarea');
    expect(await within(modal).findByLabelText('Test User')).toBeChecked();
    await user.click(within(modal).getByRole('button', { name: 'Cancelar' }));
    await waitFor(sinDialogo);

    api.post.mockResolvedValue({ data: tarea({ id: 41, nombre: 'Llamar', etapa_id: 1, orden: 4 }) });
    await user.click(screen.getByRole('button', { name: 'Nueva tarea' }));
    modal = await dialogo('Nueva tarea');
    await user.type(within(modal).getByLabelText('Nombre'), 'Llamar');
    await user.click(await within(modal).findByLabelText('Test User'));
    await user.click(within(modal).getByRole('button', { name: 'Crear' }));

    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/odoo/tareas', expect.objectContaining({ asignados: [1] })));
  });

  it('a task needs a name', async () => {
    const user = userEvent.setup();
    renderTareas();
    await screen.findByText('Llamar a Quiroga');

    await user.click(screen.getByRole('button', { name: 'Nueva tarea' }));
    const modal = await dialogo('Nueva tarea');
    await user.click(within(modal).getByRole('button', { name: 'Crear' }));

    expect(within(modal).getByRole('alert')).toHaveTextContent('Poné un nombre a la tarea.');
    expect(api.post).not.toHaveBeenCalled();
  });

  it('editing a task sends only what changed, and can clear the deadline', async () => {
    const user = userEvent.setup();
    renderTareas();
    await user.click(await screen.findByRole('button', { name: 'Abrir Llamar a Quiroga' }));
    const modal = await dialogo('Editar tarea');
    expect(within(modal).getByLabelText('Nombre')).toHaveValue('Llamar a Quiroga');
    expect(within(modal).getByLabelText('Vence')).toHaveValue('2026-12-08');
    expect(await within(modal).findByLabelText('Ana Gómez')).toBeChecked();
    expect(within(modal).getByLabelText('Cliente (cust_id)')).toHaveValue(4410);
    api.patch.mockResolvedValue({ data: { ...LLAMAR, nombre: 'Llamar a Quiroga (urgente)', vence: null } });

    await user.type(within(modal).getByLabelText('Nombre'), ' (urgente)');
    await user.clear(within(modal).getByLabelText('Vence'));
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));

    await waitFor(() =>
      expect(api.patch).toHaveBeenCalledWith('/odoo/tareas/31', { nombre: 'Llamar a Quiroga (urgente)', vence: null }),
    );
  });

  it('a refused save keeps the form open and says why', async () => {
    const user = userEvent.setup();
    renderTareas();
    await user.click(await screen.findByRole('button', { name: 'Abrir Cotizar notebooks' }));
    const modal = await dialogo('Editar tarea');
    api.patch.mockRejectedValue({ response: { status: 422, data: { detail: 'Ese usuario no tiene Odoo' } } });

    await user.click(await within(modal).findByLabelText('Carla Méndez'));
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));

    expect(await within(modal).findByRole('alert')).toHaveTextContent('Ese usuario no tiene Odoo');
    expect(api.patch).toHaveBeenCalledWith('/odoo/tareas/32', { asignados: [9] });
  });
});

describe('Tareas: Mis tareas', () => {
  it('lists my open tasks across projects, overdue ones marked, and opens one to edit', async () => {
    const user = userEvent.setup();
    renderTareas('/tareas?vista=mias');

    const fila = (await screen.findByText('Llamar a Quiroga')).closest('tr');
    expect(api.get).toHaveBeenCalledWith('/odoo/tareas/mias', { params: {} });
    expect(llamadasTablero()).toEqual([]);
    expect(within(fila).getByText('Ventas mayoristas')).toBeInTheDocument();
    expect(within(fila).getByText('Vencida')).toBeInTheDocument();
    expect(screen.getByText('Enviar catálogo').closest('tr')).not.toHaveTextContent('Vencida');

    await user.click(within(fila).getByRole('button', { name: 'Abrir Llamar a Quiroga' }));
    expect(await dialogo('Editar tarea')).not.toBeNull();
  });

  it('switching to "Mis tareas" and back', async () => {
    const user = userEvent.setup();
    renderTareas();
    await screen.findByText('Llamar a Quiroga');

    await user.click(screen.getByRole('tab', { name: 'Mis tareas' }));
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/odoo/tareas/mias', { params: {} }));
    await user.click(screen.getByRole('tab', { name: 'Tablero' }));
    expect(await screen.findByRole('region', { name: 'Por hacer' })).toBeInTheDocument();
  });
});

describe('Tareas: opening one task from a link (?tarea=, the bell)', () => {
  it('opens the task over its own project’s board', async () => {
    renderTareas('/tareas?tarea=31');

    const modal = await dialogo('Editar tarea');
    expect(within(modal).getByLabelText('Nombre')).toHaveValue('Llamar a Quiroga');
    expect(api.get).toHaveBeenCalledWith('/odoo/tareas/31');
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/odoo/tareas/proyectos/7/tablero', { params: {} }));
  });

  it('switches to the task’s project, never loading another board first', async () => {
    renderTareas('/tareas?tarea=50');

    expect(within(await dialogo('Editar tarea')).getByLabelText('Nombre')).toHaveValue('Ordenar depósito');
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/odoo/tareas/proyectos/8/tablero', { params: {} }));
    expect(llamadasTablero().every(([url]) => url.endsWith('/8/tablero'))).toBe(true);
  });

  it('says why a task cannot be opened, and still shows the board', async () => {
    renderTareas('/tareas?tarea=99');

    expect(await screen.findByRole('alert')).toHaveTextContent('Esa tarea no existe o no la podés ver.');
    expect(await screen.findByText('Llamar a Quiroga')).toBeInTheDocument();
    sinDialogo();
  });
});

