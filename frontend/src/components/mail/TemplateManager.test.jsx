/** "Mis plantillas": everybody makes their own; with mail.share_templates, for others by user or by role. */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import TemplateManager from './TemplateManager';
import { mailData } from './knownFields';
import { allData } from '../textVariables/variables';
import api from '../../services/api';

let canShare = false;
let canShareVariables = false;
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => (code === 'mail.share_templates' && canShare) || (code === 'whatsapp.share_quick_replies' && canShareVariables) }),
}));

const MINE = {
  id: 1, name: 'Presupuesto', subject: 'Va', body: 'Hola {nombre}', mine: true, for_me: true, can_edit: true, shared_by: null, user_ids: [], role_ids: [],
};
const RECEIVED = { ...MINE, id: 2, name: 'Bienvenida', mine: false, can_edit: false, shared_by: 'Jefa' };
const SHARED = { ...MINE, id: 3, name: 'Cobranzas', user_ids: [7], role_ids: [4, 5] };

const onChange = vi.fn();
const ADDRESS = { id: 6, name: 'direccion', value: 'Av. Siempreviva 742', mine: true, for_me: true, can_edit: true, shared_by: null, user_ids: [], role_ids: [] };
const system = mailData({ to: 'laura@example.org', myName: 'Ana Vendedora', from: 'ventas@example.com', today: '30/12/2026' });
const vars = { variables: [ADDRESS], system, data: allData(system, [ADDRESS]), valueOf: (d) => d.original, unread: false, reload: vi.fn() };
const show = (templates = [MINE, RECEIVED]) => render(<TemplateManager templates={templates} vars={vars} onChange={onChange} />);
const type = (label, value) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const click = (name) => fireEvent.click(screen.getByRole('button', { name }));

beforeEach(() => {
  vi.clearAllMocks();
  canShare = false;
  canShareVariables = false;
  api.get.mockResolvedValue({
    data: { users: [{ id: 7, name: 'Bruno' }, { id: 8, name: 'Carla' }], roles: [{ id: 4, name: 'Ventas' }, { id: 5, name: 'Depósito' }] },
  });
});

describe('TemplateManager', () => {
  it('creates one', async () => {
    api.post.mockResolvedValue({ data: { ...MINE, id: 9 } });
    show([]);
    expect(screen.getByText(/Todavía no tenés plantillas/)).toBeInTheDocument();
    click('Nueva plantilla');
    type('Nombre', 'Envío');
    type('Asunto (opcional)', 'Pedido {numero}');
    type('Mensaje', 'Hola {nombre}');
    expect(screen.queryByText('Compartir con')).not.toBeInTheDocument();
    click('Guardar plantilla');
    await waitFor(() => expect(onChange).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith('/mail/templates', {
      name: 'Envío', subject: 'Pedido {numero}', body: 'Hola {nombre}', user_ids: [], role_ids: [],
    });
    expect(api.get).not.toHaveBeenCalled(); // who else there is, only for who can share
  });

  it('shows the valid data and puts the touched one where I was writing, the subject or the message', () => {
    show();
    click('Nueva plantilla');
    const help = screen.getByRole('group', { name: 'Datos que se completan solos' });
    expect(within(help).getAllByRole('button', { name: /^Agregar/ }).map((b) => b.querySelector('code').textContent)).toEqual(
      ['{nombre}', '{empresa}', '{mail}', '{mi_nombre}', '{mi_mail}', '{fecha}', '{direccion}'],
    );
    click('Agregar {nombre}');
    expect(screen.getByLabelText('Mensaje')).toHaveValue('{nombre}');
    fireEvent.focus(screen.getByLabelText('Asunto (opcional)'));
    click('Agregar {direccion}');
    expect(screen.getByLabelText('Asunto (opcional)')).toHaveValue('{direccion}');
    expect(screen.getByLabelText('Mensaje')).toHaveValue('{nombre}');
    expect(help).toHaveTextContent('te lo pide al usar la plantilla');
  });

  it('says when a name is almost one of them', () => {
    show();
    click('Nueva plantilla');
    type('Mensaje', 'Hola {Nombres}');
    expect(screen.getByText(/¿Quisiste poner {nombre}\?/)).toBeInTheDocument();
  });

  describe('a private variable of mine in a template I share', () => {
    const asking = { ...SHARED, variables: [ADDRESS], own_variables: [{ id: 6, name: 'direccion', shared: null, to: ['Bruno'], user_ids: [7], role_ids: [4, 5] }] };

    it('asks me, and tells the server for whom I answered', async () => {
      api.put.mockResolvedValue({});
      show([asking]);
      const question = screen.getByRole('group', { name: '¿Compartir {direccion}?' });
      expect(question).toHaveTextContent('«Cobranzas» es para Bruno y usa {direccion}, que es tuya');
      fireEvent.click(within(question).getByRole('button', { name: 'No' }));
      await waitFor(() => expect(onChange).toHaveBeenCalled());
      expect(api.put).toHaveBeenCalledWith('/mail/templates/3/variables/6', { share: false, user_ids: [7], role_ids: [4, 5] });
    });

    it('refused because others receive it now: says so and reads again', async () => {
      api.put.mockRejectedValue({ response: { data: { error: { message: 'Cambió quiénes reciben la plantilla: recargá y contestá de nuevo' } } } });
      show([asking]);
      click('Sí, compartir');
      expect(await screen.findByRole('alert')).toHaveTextContent('Cambió quiénes reciben la plantilla');
      expect(onChange).toHaveBeenCalled();
    });

    it('what I answered can be changed later', async () => {
      api.put.mockResolvedValue({});
      show([{ ...asking, own_variables: [{ ...asking.own_variables[0], shared: true }] }]);
      expect(screen.queryByRole('group', { name: '¿Compartir {direccion}?' })).not.toBeInTheDocument();
      click('Dejar de compartir {direccion} en «Cobranzas»');
      await waitFor(() => expect(api.put).toHaveBeenCalledWith('/mail/templates/3/variables/6', { share: false, user_ids: [7], role_ids: [4, 5] }));
    });
  });

  it('has my variables too, and who they can be shared with only with that permission', async () => {
    canShareVariables = true;
    show();
    fireEvent.click(screen.getByRole('tab', { name: 'Variables' }));
    expect(screen.getByText('Av. Siempreviva 742')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Nueva plantilla' })).not.toBeInTheDocument();
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/text-variables/recipients'));
    expect(api.get).not.toHaveBeenCalledWith('/mail/templates/recipients');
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
