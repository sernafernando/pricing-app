/** "Mis plantillas": everybody makes their own; with mail.share_templates, for others by user or by role. */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import TemplateManager from './TemplateManager';
import api from '../../services/api';

let canShare = false;
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => code === 'mail.share_templates' && canShare }),
}));

const MINE = {
  id: 1, name: 'Presupuesto', subject: 'Va', body: 'Hola {nombre}', mine: true, for_me: true, can_edit: true, shared_by: null, user_ids: [], role_ids: [],
};
const RECEIVED = { ...MINE, id: 2, name: 'Bienvenida', mine: false, can_edit: false, shared_by: 'Jefa' };
const SHARED = { ...MINE, id: 3, name: 'Cobranzas', user_ids: [7], role_ids: [4, 5] };

const onChange = vi.fn();
const show = (templates = [MINE, RECEIVED]) => render(<TemplateManager templates={templates} onChange={onChange} />);
const type = (label, value) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const click = (name) => fireEvent.click(screen.getByRole('button', { name }));

beforeEach(() => {
  vi.clearAllMocks();
  canShare = false;
  api.get.mockResolvedValue({
    data: { users: [{ id: 7, name: 'Bruno' }, { id: 8, name: 'Carla' }], roles: [{ id: 4, name: 'Ventas' }, { id: 5, name: 'Depósito' }] },
  });
});

describe('TemplateManager', () => {
  it('creates one and shows the fields it finds', async () => {
    api.post.mockResolvedValue({ data: { ...MINE, id: 9 } });
    show([]);
    expect(screen.getByText(/Todavía no tenés plantillas/)).toBeInTheDocument();
    click('Nueva plantilla');
    type('Nombre', 'Envío');
    type('Asunto (opcional)', 'Pedido {numero}');
    type('Mensaje', 'Hola {nombre}');
    const found = screen.getByRole('list', { name: 'Campos de la plantilla' });
    expect(within(found).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['numero', 'nombreauto']);
    expect(screen.queryByText('Compartir con')).not.toBeInTheDocument();
    click('Guardar plantilla');
    await waitFor(() => expect(onChange).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith('/mail/templates', {
      name: 'Envío', subject: 'Pedido {numero}', body: 'Hola {nombre}', user_ids: [], role_ids: [],
    });
    expect(api.get).not.toHaveBeenCalled(); // who else there is, only for who can share
  });

  it('finds fields with accents, ñ and spaces', () => {
    show();
    click('Nueva plantilla');
    type('Mensaje', 'Hola {año} {nombre y apellido}');
    const found = screen.getByRole('list', { name: 'Campos de la plantilla' });
    expect(within(found).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['año', 'nombre y apellido']);
  });

  it('a received one is read only', () => {
    show();
    expect(screen.getByText('Compartida por Jefa')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Editar Bienvenida' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Borrar Bienvenida' })).not.toBeInTheDocument();
  });

  it('edits, and shows why the server refused', async () => {
    api.put.mockRejectedValueOnce({ response: { data: { error: { message: 'Plantilla no encontrada' } } } });
    show();
    click('Editar Presupuesto');
    type('Nombre', 'Otra');
    click('Guardar plantilla');
    expect(await screen.findByRole('alert')).toHaveTextContent('Plantilla no encontrada');
    expect(screen.getByLabelText('Nombre')).toHaveValue('Otra');
    expect(onChange).not.toHaveBeenCalled();
    expect(api.put).toHaveBeenCalledWith('/mail/templates/1', expect.objectContaining({ name: 'Otra', body: 'Hola {nombre}' }));
  });

  it('deletes only after confirming', async () => {
    api.delete.mockResolvedValue({});
    show();
    click('Borrar Presupuesto');
    expect(api.delete).not.toHaveBeenCalled();
    click('Sí, borrar');
    await waitFor(() => expect(onChange).toHaveBeenCalled());
    expect(api.delete).toHaveBeenCalledWith('/mail/templates/1');
  });

  it('with the permission shares by user and by role', async () => {
    canShare = true;
    api.put.mockResolvedValue({ data: SHARED });
    show([SHARED]);
    expect(await screen.findByText('Para: Bruno, rol Depósito, rol Ventas')).toBeInTheDocument();
    click('Editar Cobranzas');
    expect(screen.getByLabelText('Bruno')).toBeChecked();
    fireEvent.click(screen.getByLabelText('Bruno'));
    type('Buscar usuario o rol', 'car');
    expect(screen.queryByLabelText('Rol Ventas')).not.toBeInTheDocument();
    expect(fireEvent.keyDown(screen.getByLabelText('Buscar usuario o rol'), { key: 'Enter' })).toBe(false); // it would save
    fireEvent.click(screen.getByLabelText('Carla'));
    click('Guardar plantilla');
    await waitFor(() => expect(onChange).toHaveBeenCalled());
    expect(api.put).toHaveBeenCalledWith('/mail/templates/3', expect.objectContaining({ user_ids: [8], role_ids: [4, 5] }));
  });

  it('without the list of people, saving keeps who it is shared with', async () => {
    canShare = true;
    api.get.mockRejectedValue(new Error('caído'));
    show([SHARED]);
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo cargar con quién compartir');
    expect(screen.getByText('Para: 3 usuarios o roles')).toBeInTheDocument();
    click('Editar Cobranzas');
    type('Nombre', 'Otra');
    api.put.mockResolvedValue({ data: SHARED });
    click('Guardar plantilla');
    await waitFor(() => expect(api.put).toHaveBeenCalled());
    expect(api.put.mock.calls[0][1]).toMatchObject({ user_ids: [7], role_ids: [4, 5] }); // as they were
  });
});
