/**
 * ProyectoModal (Odoo projects from Pricing): create a project choosing who sees it, person by person with the shared
 * people picker (no team shortcut), and edit its name, members and stages (rename, add, reorder; never delete).
 * The API goes through `/odoo/tareas` (mocked). Invented names.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import ProyectoModal from './ProyectoModal';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), put: vi.fn() } }));

const PERSONAS = [
  { usuario_id: 5, nombre: 'Ana Gómez' },
  { usuario_id: 9, nombre: 'Carla Méndez' },
  { usuario_id: 12, nombre: 'Diego Ruiz' },
  { usuario_id: 14, nombre: 'Eva Paz' },
];
const DETALLE = {
  id: 7,
  nombre: 'Ventas mayoristas',
  miembros: [
    { usuario_id: 5, nombre: 'Ana Gómez' },
    { usuario_id: null, nombre: 'Contador externo' },
  ],
  etapas: [
    { id: 1, nombre: 'Pendiente', plegada: false },
    { id: 2, nombre: 'En curso', plegada: false },
    { id: 3, nombre: 'Hecho', plegada: true },
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation((url) => {
    if (url === '/odoo/calendario/personas') return Promise.resolve({ data: PERSONAS });
    if (url === '/odoo/tareas/proyectos/7') return Promise.resolve({ data: DETALLE });
    return Promise.reject(new Error(`unexpected GET ${url}`));
  });
});

function abrir(props = {}) {
  const onGuardado = vi.fn();
  const onCerrar = vi.fn();
  render(<ProyectoModal proyectoId={null} onGuardado={onGuardado} onCerrar={onCerrar} {...props} />);
  return { onGuardado, onCerrar };
}

const dialogo = async (titulo) => (await screen.findByRole('heading', { name: titulo })).closest('.modal-tesla');

describe('ProyectoModal: create', () => {
  it('creates with the people chosen one by one (narrowing by name), and answers the new project', async () => {
    const user = userEvent.setup();
    const { onGuardado } = abrir();
    const modal = await dialogo('Nuevo proyecto');
    expect(within(modal).getByText('Solo lo ven las personas que elijas (y quien administra proyectos).')).toBeInTheDocument();
    expect(within(modal).getByText('Vos siempre lo ves.')).toBeInTheDocument();
    expect(within(modal).queryByLabelText('Sumar equipo')).not.toBeInTheDocument();
    expect(within(modal).getByText('Etapas: Pendiente, En curso y Hecho (las podés editar después).')).toBeInTheDocument();
    const creado = { id: 21, nombre: 'Ventas', miembros: [], etapas: [] };
    api.post.mockResolvedValue({ data: creado });

    await user.type(within(modal).getByLabelText('Nombre'), '  Ventas  ');
    await user.click(await within(modal).findByLabelText('Ana Gómez'));
    const personas = within(modal).getByRole('group', { name: 'Personas' });
    await user.type(within(personas).getByPlaceholderText('Buscar persona...'), 'diego');
    expect(within(personas).queryByLabelText('Eva Paz')).not.toBeInTheDocument();
    await user.click(within(personas).getByLabelText('Diego Ruiz'));
    expect(within(personas).getByRole('button', { name: 'Limpiar (2)' })).toBeInTheDocument();
    await user.click(within(personas).getByRole('button', { name: 'Limpiar búsqueda' }));
    expect(within(personas).getByLabelText('Eva Paz')).not.toBeChecked();
    expect(within(personas).getByLabelText('Ana Gómez')).toBeChecked();
    await user.click(within(modal).getByRole('button', { name: 'Crear' }));

    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/odoo/tareas/proyectos', { nombre: 'Ventas', miembros: [5, 12] }),
    );
    expect(api.get).not.toHaveBeenCalledWith('/odoo/tareas/equipos');
    await waitFor(() => expect(onGuardado).toHaveBeenCalledWith(creado));
    expect(within(modal).getByLabelText('Nombre')).toHaveAttribute('maxLength', '120');
  });

  it('a project needs a name', async () => {
    const user = userEvent.setup();
    abrir();
    const modal = await dialogo('Nuevo proyecto');

    await user.click(within(modal).getByRole('button', { name: 'Crear' }));

    expect(within(modal).getByRole('alert')).toHaveTextContent('Poné un nombre al proyecto.');
    expect(api.post).not.toHaveBeenCalled();
  });

  it('a refused create keeps the form open and says why', async () => {
    const user = userEvent.setup();
    const { onGuardado } = abrir();
    const modal = await dialogo('Nuevo proyecto');
    api.post.mockRejectedValue({ response: { status: 403, data: { detail: 'Necesitás el permiso odoo.proyectos.' } } });

    await user.type(within(modal).getByLabelText('Nombre'), 'Ventas');
    await user.click(within(modal).getByRole('button', { name: 'Crear' }));

    expect(await within(modal).findByRole('alert')).toHaveTextContent('Necesitás el permiso odoo.proyectos.');
    expect(onGuardado).not.toHaveBeenCalled();
  });
});

describe('ProyectoModal: edit', () => {
  it('prefills name, members and stages, and shows Odoo-only members apart', async () => {
    abrir({ proyectoId: 7 });
    const modal = await dialogo('Editar proyecto');

    expect(await within(modal).findByDisplayValue('Ventas mayoristas')).toBeInTheDocument();
    expect(await within(modal).findByLabelText('Ana Gómez')).toBeChecked();
    expect(within(modal).getByLabelText('Carla Méndez')).not.toBeChecked();
    expect(within(modal).getByText(/También lo ven en Odoo: Contador externo/)).toBeInTheDocument();
    expect(within(modal).getByLabelText('Etapa 1')).toHaveValue('Pendiente');
    expect(within(modal).getByLabelText('Etapa 2')).toHaveValue('En curso');
    expect(within(modal).getByLabelText('Etapa 3')).toHaveValue('Hecho');
    expect(within(modal).queryByRole('button', { name: /^Quitar/ })).not.toBeInTheDocument();
    expect(within(modal).queryByText(/Etapas: Pendiente, En curso y Hecho/)).not.toBeInTheDocument();
  });

  it('sends only the name when only the name changed, and no stages', async () => {
    const user = userEvent.setup();
    const { onGuardado } = abrir({ proyectoId: 7 });
    const modal = await dialogo('Editar proyecto');
    const nombre = await within(modal).findByDisplayValue('Ventas mayoristas');
    api.patch.mockResolvedValue({ data: { ...DETALLE, nombre: 'Ventas minoristas' } });

    await user.clear(nombre);
    await user.type(nombre, 'Ventas minoristas');
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));

    await waitFor(() => expect(api.patch).toHaveBeenCalledWith('/odoo/tareas/proyectos/7', { nombre: 'Ventas minoristas' }));
    await waitFor(() => expect(onGuardado).toHaveBeenCalled());
    expect(api.put).not.toHaveBeenCalled();
  });

  it('sends only the members when only the members changed', async () => {
    const user = userEvent.setup();
    abrir({ proyectoId: 7 });
    const modal = await dialogo('Editar proyecto');
    api.patch.mockResolvedValue({ data: DETALLE });

    await user.click(await within(modal).findByLabelText('Carla Méndez'));
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));

    await waitFor(() => expect(api.patch).toHaveBeenCalledWith('/odoo/tareas/proyectos/7', { miembros: [5, 9] }));
    expect(api.put).not.toHaveBeenCalled();
  });

  it('renames, adds and reorders stages, sent in the new order with null for the new one', async () => {
    const user = userEvent.setup();
    const { onGuardado } = abrir({ proyectoId: 7 });
    const modal = await dialogo('Editar proyecto');
    const segunda = await within(modal).findByLabelText('Etapa 2');
    api.put.mockResolvedValue({ data: [] });

    await user.clear(segunda);
    await user.type(segunda, 'Haciendo');
    await user.click(within(modal).getByRole('button', { name: 'Subir etapa Haciendo' }));
    await user.click(within(modal).getByRole('button', { name: 'Agregar etapa' }));
    await user.type(within(modal).getByLabelText('Etapa 4'), 'Revisión');
    await user.click(within(modal).getByRole('button', { name: 'Subir etapa Revisión' }));
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));

    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/odoo/tareas/proyectos/7/etapas', {
        etapas: [
          { id: 2, nombre: 'Haciendo' },
          { id: 1, nombre: 'Pendiente' },
          { id: null, nombre: 'Revisión' },
          { id: 3, nombre: 'Hecho' },
        ],
      }),
    );
    expect(api.patch).not.toHaveBeenCalled();
    await waitFor(() => expect(onGuardado).toHaveBeenCalled());
  });

  it('a new stage can be removed before saving; existing ones cannot', async () => {
    const user = userEvent.setup();
    const { onCerrar } = abrir({ proyectoId: 7 });
    const modal = await dialogo('Editar proyecto');
    await within(modal).findByLabelText('Etapa 1');

    await user.click(within(modal).getByRole('button', { name: 'Agregar etapa' }));
    const quitar = within(modal).getAllByRole('button', { name: /^Quitar/ });
    expect(quitar).toHaveLength(1);
    await user.click(quitar[0]);
    expect(within(modal).queryByLabelText('Etapa 4')).not.toBeInTheDocument();
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));

    expect(api.put).not.toHaveBeenCalled();
    expect(api.patch).not.toHaveBeenCalled();
    expect(onCerrar).toHaveBeenCalled(); // nothing changed
  });

  it('first stage cannot go up nor the last one down', async () => {
    abrir({ proyectoId: 7 });
    const modal = await dialogo('Editar proyecto');
    await within(modal).findByLabelText('Etapa 1');

    expect(within(modal).getByRole('button', { name: 'Subir etapa Pendiente' })).toBeDisabled();
    expect(within(modal).getByRole('button', { name: 'Bajar etapa Hecho' })).toBeDisabled();
    expect(within(modal).getByRole('button', { name: 'Bajar etapa Pendiente' })).toBeEnabled();
  });

  it('a stage needs a name', async () => {
    const user = userEvent.setup();
    abrir({ proyectoId: 7 });
    const modal = await dialogo('Editar proyecto');
    await within(modal).findByLabelText('Etapa 1');

    await user.click(within(modal).getByRole('button', { name: 'Agregar etapa' }));
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));

    expect(within(modal).getByRole('alert')).toHaveTextContent('Cada etapa necesita un nombre.');
    expect(api.put).not.toHaveBeenCalled();
  });

  it('a refused stage save keeps the form open and says why', async () => {
    const user = userEvent.setup();
    const { onGuardado } = abrir({ proyectoId: 7 });
    const modal = await dialogo('Editar proyecto');
    api.put.mockRejectedValue({ response: { status: 422, data: { detail: [{ msg: 'Value error, Nombre repetido' }] } } });

    await user.click(await within(modal).findByRole('button', { name: 'Agregar etapa' }));
    await user.type(within(modal).getByLabelText('Etapa 4'), 'Hecho');
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));

    expect(await within(modal).findByRole('alert')).toHaveTextContent('Nombre repetido');
    expect(onGuardado).not.toHaveBeenCalled();
  });

  it('says why the project could not be read, and does not save', async () => {
    api.get.mockImplementation((url) => {
      if (url === '/odoo/tareas/proyectos/7')
        return Promise.reject({ response: { status: 404, data: { detail: 'Ese proyecto no existe o no lo podés ver.' } } });
      if (url === '/odoo/calendario/personas') return Promise.resolve({ data: PERSONAS });
      return Promise.reject(new Error(`unexpected GET ${url}`));
    });
    abrir({ proyectoId: 7 });
    const modal = await dialogo('Editar proyecto');

    expect(await within(modal).findByRole('alert')).toHaveTextContent('Ese proyecto no existe o no lo podés ver.');
    expect(within(modal).getByRole('button', { name: 'Guardar' })).toBeDisabled();
  });
});
