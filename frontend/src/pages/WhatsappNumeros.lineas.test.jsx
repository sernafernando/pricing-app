/**
 * Números para vincular → Líneas (whatsapp-familiar-plan F4, `whatsapp.config`): each WhatsApp line with its owner,
 * state and familiar count; a new line starts inactive; the familiar numbers are pre-loaded before activating, and
 * activating with none asks first; the admin sees the loaded numbers only by their last 4 digits, and removes one by id;
 * the line's owner removes his own. Changing the owner and pre-loading ask first; a mark the new owner inherited is hidden from everyone
 * until he adopts or releases it. Mocked API: the F3 contract of feat/whatsapp-familiares-lineas @1a363b2d7 (not
 * #2568, which only flags chats); invented numbers and names.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../services/api';
import WhatsappNumeros from './WhatsappNumeros';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() } }));
const perms = vi.hoisted(() => ({ granted: [] }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => perms.granted.includes(code) }),
}));
// The logged-in user: the line's owner (5) sees whole numbers and acts on them; anyone else sees them masked.
const auth = vi.hoisted(() => ({ id: 1 }));
vi.mock('../store/authStore', () => ({ useAuthStore: (selector) => selector({ user: { id: auth.id } }) }));

const DUENOS = [
  { usuario_id: 5, nombre: 'Agustina Ríos' },
  { usuario_id: 7, nombre: 'Carla Méndez' },
];
const linea = (extra) => ({
  phone_id: 4,
  session: 'agus',
  label: 'Agus',
  activa: false,
  owner: { usuario_id: 5, nombre: 'Agustina Ríos' },
  familiares: 3,
  ...extra,
});
const LINEAS = [linea(), linea({ phone_id: 1, session: 'default', label: 'Ventas general', activa: true, owner: null, familiares: 0 })];
const ENMASCARADOS = {
  total: 3,
  items: [
    { id: 31, numero: null, ultimos4: '0101', cargado_por: { nombre: 'Agustina Ríos' }, creado_en: '2026-12-09T12:00:00Z' },
    { id: 32, numero: null, ultimos4: '0102', cargado_por: { nombre: 'Agustina Ríos' }, creado_en: '2026-12-09T12:00:00Z' },
    { id: 33, numero: null, ultimos4: '0103', cargado_por: null, creado_en: '2026-12-09T12:00:00Z' },
  ],
};
const falla = (status, data) => Object.assign(new Error(String(status)), { response: { status, data } });

let lineas;
let familiares;
beforeEach(() => {
  perms.granted = ['whatsapp.vincular', 'whatsapp.config'];
  auth.id = 1;
  for (const fn of [api.get, api.post, api.put, api.patch, api.delete]) fn.mockReset();
  lineas = LINEAS;
  familiares = ENMASCARADOS;
  api.get.mockImplementation((url) => {
    if (url === '/whatsapp/numeros-para-vincular') return Promise.resolve({ data: { items: [], total: 0, conteos: {} } });
    if (url === '/whatsapp/internos') return Promise.resolve({ data: [] });
    if (url === '/whatsapp/lineas') return Promise.resolve({ data: lineas });
    if (url === '/whatsapp/lineas/duenios-posibles') return Promise.resolve({ data: DUENOS });
    if (url === '/whatsapp/lineas/4/familiares') return Promise.resolve({ data: familiares });
    return Promise.reject(new Error(url));
  });
});

async function abrirLineas() {
  const user = userEvent.setup();
  render(<WhatsappNumeros />);
  await user.click(await screen.findByRole('tab', { name: /Líneas/ }));
  return user;
}
const tarjeta = async (nombre) => (await screen.findByRole('region', { name: `Línea ${nombre}` }));
const dialogo = async (titulo) => (await screen.findByRole('heading', { name: titulo })).closest('.modal-tesla');

describe('WhatsappNumeros — Líneas', () => {
  it('without whatsapp.config there is no Líneas tab', async () => {
    perms.granted = ['whatsapp.vincular'];
    render(<WhatsappNumeros />);
    await screen.findByRole('tab', { name: /Pendientes/ });
    expect(screen.queryByRole('tab', { name: /Líneas/ })).not.toBeInTheDocument();
  });

  it('lists each line with its state, owner and familiar count', async () => {
    await abrirLineas();
    const agus = await tarjeta('Agus');
    expect(within(agus).getByText('Inactiva')).toBeInTheDocument();
    expect(await within(agus).findByRole('combobox', { name: 'Dueño de la línea' })).toHaveValue('5');
    expect(within(agus).getByText('3 familiares cargados')).toBeInTheDocument();
    const general = await tarjeta('Ventas general');
    expect(within(general).getByText('Activa')).toBeInTheDocument();
    expect(within(general).getByRole('combobox', { name: 'Dueño de la línea' })).toHaveValue('');
    expect(within(general).getByText(/Sin dueño: los familiares no los ve nadie/)).toBeInTheDocument();
  });

  it('renames a line: trimmed, saved with the PATCH, and a clash says why', async () => {
    // Owner request 2026-12-11: the display name is edited here; Estado and the Bandeja read it from the line.
    api.patch.mockResolvedValueOnce({ data: linea({ label: 'Ventas Agus' }) });
    const user = await abrirLineas();
    const agus = await tarjeta('Agus');
    const nombre = within(agus).getByRole('textbox', { name: 'Nombre de la línea' });
    const guardarNombre = within(agus).getByRole('button', { name: 'Guardar nombre' });
    expect(nombre).toHaveValue('Agus');
    expect(guardarNombre).toBeDisabled();
    await user.clear(nombre);
    await user.type(nombre, '   ');
    expect(guardarNombre).toBeDisabled();
    await user.clear(nombre);
    await user.type(nombre, '  Ventas Agus ');
    await user.click(guardarNombre);
    await waitFor(() => expect(api.patch).toHaveBeenCalledWith('/whatsapp/lineas/4', { label: 'Ventas Agus' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Nombre de la línea: Ventas Agus');

    api.patch.mockRejectedValueOnce(falla(409, { codigo: 'nombre_existente', detail: 'Ya hay una línea con ese nombre' }));
    await user.clear(nombre);
    await user.type(nombre, 'Ventas general');
    await user.click(guardarNombre);
    expect(await screen.findByRole('alert')).toHaveTextContent('Ya hay una línea con ese nombre');
  });

  it('changing the owner asks first and says the familiar chats stay hidden until the new owner reviews them', async () => {
    api.patch.mockResolvedValueOnce({ data: linea({ owner: { usuario_id: 7, nombre: 'Carla Méndez' } }) });
    const user = await abrirLineas();
    const agus = await tarjeta('Agus');
    const select = await within(agus).findByRole('combobox', { name: 'Dueño de la línea' });
    await user.selectOptions(select, '7');
    const modal = await dialogo('Cambiar el dueño de Agus');
    expect(within(modal).getByText(/Los 3 familiares de Agus quedan ocultos para todos, también para Carla Méndez/)).toBeInTheDocument();
    expect(api.patch).not.toHaveBeenCalled();
    await user.click(within(modal).getByRole('button', { name: 'Cambiar dueño' }));
    await waitFor(() => expect(api.patch).toHaveBeenCalledWith('/whatsapp/lineas/4', { owner_usuario_id: 7 }));
    expect(await screen.findByRole('status')).toHaveTextContent('Dueño de Agus: Carla Méndez');
  });

  it('cancelling the owner change keeps the owner', async () => {
    const user = await abrirLineas();
    const agus = await tarjeta('Agus');
    const select = await within(agus).findByRole('combobox', { name: 'Dueño de la línea' });
    await user.selectOptions(select, '7');
    await user.click(within(await dialogo('Cambiar el dueño de Agus')).getByRole('button', { name: 'Cancelar' }));
    expect(select).toHaveValue('5');
    expect(api.patch).not.toHaveBeenCalled();
  });

  it('appointing yourself warns that someone else must appoint you to review the inherited ones', async () => {
    auth.id = 7;
    const user = await abrirLineas();
    await user.selectOptions(await within(await tarjeta('Agus')).findByRole('combobox', { name: 'Dueño de la línea' }), '7');
    expect(within(await dialogo('Cambiar el dueño de Agus')).getByText(/Si te asignás la línea vos, no vas a poder revisar los heredados/)).toBeInTheDocument();
  });

  it('pre-loading asks first and reports every count, the linked ones included', async () => {
    api.post.mockResolvedValueOnce({
      data: {
        agregados: 1,
        ya_estaban: 1,
        invalidos: 1,
        internos: 1,
        vinculados: 1,
        rechazados: [
          { ultimos4: 'abc', motivo: 'invalido' },
          { ultimos4: '0104', motivo: 'interno' },
          { ultimos4: '0105', motivo: 'vinculado' },
        ],
      },
    });
    const user = await abrirLineas();
    const agus = await tarjeta('Agus');
    await user.type(
      within(agus).getByRole('textbox', { name: 'Cargar familiares de Agus' }),
      '11 5555-0101{enter}+54 9 11 5555-0102{enter}{enter}abc{enter}11 5555-0104',
    );
    await user.click(within(agus).getByRole('button', { name: 'Cargar familiares' }));
    const modal = await dialogo('Cargar familiares de Agus');
    expect(within(modal).getByText(/Vas a cargar 4 números/)).toBeInTheDocument();
    expect(within(modal).getByText(/Solo el dueño de la línea o quien configura WhatsApp puede quitarlos/)).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
    await user.click(within(modal).getByRole('button', { name: 'Cargar' }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/whatsapp/lineas/4/familiares', {
        numeros: ['11 5555-0101', '+54 9 11 5555-0102', 'abc', '11 5555-0104'],
      }),
    );
    const aviso = await screen.findByRole('status');
    expect(aviso).toHaveTextContent('Familiares de Agus: 1 agregado, 1 ya estaba, 3 no se cargaron');
    // Owner report 2026-12-11: two company numbers were skipped with only a count; each rejected number says why.
    const rechazados = within(aviso).getByRole('list', { name: 'Números que no se cargaron' });
    expect(within(rechazados).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      '•••• abc: no es un número de teléfono',
      '•••• 0104: es un número interno, no puede ser familiar',
      '•••• 0105: su chat está vinculado a un cliente (desvinculalo primero y volvé a cargarlo)',
    ]);
    expect(within(agus).getByRole('textbox', { name: 'Cargar familiares de Agus' })).toHaveValue('');
  });

  it('deactivating a line asks first', async () => {
    lineas = [linea({ activa: true })];
    api.patch.mockResolvedValueOnce({ data: linea({ activa: false }) });
    const user = await abrirLineas();
    await user.click(within(await tarjeta('Agus')).getByRole('button', { name: 'Desactivar' }));
    const modal = await dialogo('Desactivar Agus');
    expect(api.patch).not.toHaveBeenCalled();
    await user.click(within(modal).getByRole('button', { name: 'Desactivar' }));
    await waitFor(() => expect(api.patch).toHaveBeenCalledWith('/whatsapp/lineas/4', { activa: false }));
  });

  it('an inherited mark says so; its owner adopts or releases it', async () => {
    auth.id = 5;
    familiares = {
      total: 2,
      items: [
        { id: 31, numero: null, ultimos4: '0101', cargado_por: null, creado_en: '2026-12-09T12:00:00Z', heredado: true },
        { id: 32, numero: null, ultimos4: '0102', cargado_por: null, creado_en: '2026-12-09T12:00:00Z', heredado: true },
      ],
    };
    api.post.mockResolvedValueOnce({ data: { familiar: true } });
    api.delete.mockResolvedValueOnce({ status: 204 });
    const user = await abrirLineas();
    const agus = await tarjeta('Agus');
    await user.click(within(agus).getByRole('button', { name: 'Ver familiares (3)' }));
    const lista = await within(agus).findByRole('list', { name: 'Familiares de Agus' });
    expect(within(lista).getAllByText(/Heredado: oculto para todos/)).toHaveLength(2);
    await user.click(within(lista).getByRole('button', { name: 'Adoptar •••• 0101' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/whatsapp/lineas/4/familiares/31/adoptar', {}));
    await user.click(within(lista).getByRole('button', { name: 'Liberar •••• 0102' }));
    // Releasing re-exposes the chat: it asks first, like the chat panel.
    const modal = await dialogo('Liberar •••• 0102');
    expect(within(modal).getByText(/vuelve a ser un chat común/)).toBeInTheDocument();
    expect(api.delete).not.toHaveBeenCalled();
    await user.click(within(modal).getByRole('button', { name: 'Liberar' }));
    await waitFor(() => expect(api.delete).toHaveBeenCalledWith('/whatsapp/lineas/4/familiares/32'));
  });

  it('a self-appointed owner is told why he cannot review the inherited ones', async () => {
    auth.id = 5;
    familiares = { total: 1, items: [{ id: 31, numero: null, ultimos4: '0101', cargado_por: null, creado_en: '2026-12-09T12:00:00Z', heredado: true }] };
    api.post.mockRejectedValueOnce(
      falla(409, { codigo: 'duenio_autoasignado', detail: 'Te asignaste la línea vos: otra persona con whatsapp.config tiene que asignártela.' }),
    );
    const user = await abrirLineas();
    const agus = await tarjeta('Agus');
    await user.click(within(agus).getByRole('button', { name: 'Ver familiares (3)' }));
    await user.click(within(await within(agus).findByRole('list', { name: 'Familiares de Agus' })).getByRole('button', { name: 'Adoptar •••• 0101' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Te asignaste la línea vos');
  });

  it('the admin sees an inherited mark as such and may only remove it', async () => {
    familiares = { total: 1, items: [{ id: 31, numero: null, ultimos4: '0101', cargado_por: null, creado_en: '2026-12-09T12:00:00Z', heredado: true }] };
    const user = await abrirLineas();
    const agus = await tarjeta('Agus');
    await user.click(within(agus).getByRole('button', { name: 'Ver familiares (3)' }));
    const lista = await within(agus).findByRole('list', { name: 'Familiares de Agus' });
    expect(within(lista).getByText(/Heredado: oculto para todos/)).toBeInTheDocument();
    expect(within(lista).getAllByRole('button').map((b) => b.getAttribute('aria-label'))).toEqual(['Quitar •••• 0101']);
  });

  it('the admin sees the loaded numbers by their last 4 digits only, and removes one by id after asking', async () => {
    const user = await abrirLineas();
    const agus = await tarjeta('Agus');
    await user.click(within(agus).getByRole('button', { name: 'Ver familiares (3)' }));
    const lista = await within(agus).findByRole('list', { name: 'Familiares de Agus' });
    expect(within(lista).getAllByRole('listitem')).toHaveLength(3);
    expect(within(lista).getByText('•••• 0101')).toBeInTheDocument();
    expect(within(lista).getAllByText(/Agustina Ríos/)).toHaveLength(2);
    expect(lista).not.toHaveTextContent('5555');
    // Owner decision 2026-12-11 (a): whatsapp.config also removes them (the owner may not reach this tab).
    api.delete.mockResolvedValueOnce({ status: 204 });
    await user.click(within(lista).getByRole('button', { name: 'Quitar •••• 0101' }));
    const modal = await dialogo('Quitar •••• 0101');
    expect(within(modal).getByText(/El chat de ese número deja de estar oculto/)).toBeInTheDocument();
    expect(api.delete).not.toHaveBeenCalled();
    await user.click(within(modal).getByRole('button', { name: 'Quitar' }));
    await waitFor(() => expect(api.delete).toHaveBeenCalledWith(`/whatsapp/lineas/4/familiares/${familiares.items[0].id}`));
  });

  it('the line owner sees full numbers and removes one', async () => {
    auth.id = 5;
    familiares = { total: 1, items: [{ id: 31, numero: '5491155550101', ultimos4: '0101', cargado_por: { nombre: 'Agustina Ríos' }, creado_en: '2026-12-09T12:00:00Z' }] };
    api.delete.mockResolvedValueOnce({ status: 204 });
    const user = await abrirLineas();
    const agus = await tarjeta('Agus');
    await user.click(within(agus).getByRole('button', { name: 'Ver familiares (3)' }));
    const lista = await within(agus).findByRole('list', { name: 'Familiares de Agus' });
    expect(within(lista).getByText('+5491155550101')).toBeInTheDocument();
    await user.click(within(lista).getByRole('button', { name: 'Quitar +5491155550101' }));
    const modal = await dialogo('Quitar +5491155550101');
    expect(within(modal).getByText(/administradores y quien te cubra por vacaciones/)).toBeInTheDocument();
    expect(api.delete).not.toHaveBeenCalled();
    await user.click(within(modal).getByRole('button', { name: 'Quitar' }));
    await waitFor(() => expect(api.delete).toHaveBeenCalledWith('/whatsapp/lineas/4/familiares/31'));
  });

  it('cancelling Quitar keeps the familiar number', async () => {
    familiares = { total: 1, items: [{ id: 31, numero: '5491155550101', ultimos4: '0101', cargado_por: null, creado_en: '2026-12-09T12:00:00Z' }] };
    const user = await abrirLineas();
    const agus = await tarjeta('Agus');
    await user.click(within(agus).getByRole('button', { name: 'Ver familiares (3)' }));
    const lista = await within(agus).findByRole('list', { name: 'Familiares de Agus' });
    await user.click(within(lista).getByRole('button', { name: 'Quitar +5491155550101' }));
    await user.click(within(await dialogo('Quitar +5491155550101')).getByRole('button', { name: 'Cancelar' }));
    await waitFor(() => expect(screen.queryByRole('heading', { name: 'Quitar +5491155550101' })).not.toBeInTheDocument());
    expect(api.delete).not.toHaveBeenCalled();
  });

  it('a failed list read says why', async () => {
    api.get.mockImplementation((url) => {
      if (url === '/whatsapp/numeros-para-vincular') return Promise.resolve({ data: { items: [], total: 0, conteos: {} } });
      if (url === '/whatsapp/internos') return Promise.resolve({ data: [] });
      if (url === '/whatsapp/lineas') return Promise.resolve({ data: lineas });
      if (url === '/whatsapp/lineas/duenios-posibles') return Promise.reject(falla(503, { detail: 'Usuarios no disponibles' }));
      if (url === '/whatsapp/lineas/4/familiares') return Promise.reject(falla(403, { detail: 'Solo el dueño o configuración' }));
      return Promise.reject(new Error(url));
    });
    const user = await abrirLineas();
    expect(await screen.findByText('No se pudieron leer los posibles dueños: Usuarios no disponibles')).toBeInTheDocument();
    const agus = await tarjeta('Agus');
    await user.click(within(agus).getByRole('button', { name: 'Ver familiares (3)' }));
    expect(await within(agus).findByText('Solo el dueño o configuración')).toBeInTheDocument();
  });

  it('a failed lines read says why', async () => {
    lineas = undefined;
    api.get.mockImplementation((url) => {
      if (url === '/whatsapp/numeros-para-vincular') return Promise.resolve({ data: { items: [], total: 0, conteos: {} } });
      if (url === '/whatsapp/internos') return Promise.resolve({ data: [] });
      if (url === '/whatsapp/lineas') return Promise.reject(falla(500, { detail: 'Base no disponible' }));
      if (url === '/whatsapp/lineas/duenios-posibles') return Promise.resolve({ data: DUENOS });
      return Promise.reject(new Error(url));
    });
    await abrirLineas();
    expect(await screen.findByText('Base no disponible')).toBeInTheDocument();
  });

  it('activating a line with no familiar numbers asks first', async () => {
    lineas = [linea({ familiares: 0 })];
    api.patch
      .mockRejectedValueOnce(falla(409, { codigo: 'sin_familiares', detail: 'La línea no tiene familiares cargados.' }))
      .mockResolvedValueOnce({ data: linea({ familiares: 0, activa: true }) });
    const user = await abrirLineas();
    const agus = await tarjeta('Agus');
    await user.click(within(agus).getByRole('button', { name: 'Activar' }));
    const modal = await dialogo('Activar sin familiares');
    expect(within(modal).getByText(/La línea no tiene familiares cargados\./)).toBeInTheDocument();
    await user.click(within(modal).getByRole('button', { name: 'Activar igual' }));
    await waitFor(() => expect(api.patch).toHaveBeenLastCalledWith('/whatsapp/lineas/4', { activa: true, confirmar_sin_familiares: true }));
    expect(await screen.findByRole('status')).toHaveTextContent('Agus activada');
  });

  it('a new line is created inactive with its owner', async () => {
    api.post.mockResolvedValueOnce({ status: 201, data: linea({ phone_id: 9, session: 'beto', label: 'Beto', owner: { usuario_id: 7, nombre: 'Carla Méndez' }, familiares: 0 }) });
    const user = await abrirLineas();
    await user.click(await screen.findByRole('button', { name: 'Nueva línea' }));
    const modal = await dialogo('Nueva línea');
    await user.type(within(modal).getByLabelText('Sesión de WAHA'), 'beto');
    await user.type(within(modal).getByLabelText('Nombre'), 'Beto');
    await user.selectOptions(within(modal).getByLabelText('Dueño'), '7');
    expect(within(modal).getByText(/Se crea inactiva/)).toBeInTheDocument();
    await user.click(within(modal).getByRole('button', { name: 'Crear' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/whatsapp/lineas', { session: 'beto', label: 'Beto', owner_usuario_id: 7 }));
    expect(await screen.findByRole('status')).toHaveTextContent('Línea Beto creada (inactiva)');
  });

  it('a new line is created with its number, and a loaded one cannot be emptied', async () => {
    lineas = [linea({ numero: '5491100000860' })];
    api.post.mockResolvedValueOnce({ status: 201, data: linea({ phone_id: 9, label: 'Beto' }) });
    const user = await abrirLineas();
    await user.clear(await screen.findByLabelText('Número de la línea'));
    expect(screen.getByRole('button', { name: 'Guardar número' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Nueva línea' }));
    const modal = await dialogo('Nueva línea');
    await user.type(within(modal).getByLabelText('Sesión de WAHA'), 'beto');
    await user.type(within(modal).getByLabelText('Nombre'), 'Beto');
    await user.type(within(modal).getByLabelText(/^Número/), '11 0000-0907');
    await user.click(within(modal).getByRole('button', { name: 'Crear' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/whatsapp/lineas', expect.objectContaining({ numero: '11 0000-0907' })));
  });

  it("loads the line's own number, the only phone that may be linked to it", async () => {
    lineas = [linea({ numero: null })];
    api.patch.mockResolvedValue({ data: {} });
    const user = await abrirLineas();
    const campo = await screen.findByLabelText('Número de la línea');
    const boton = screen.getByRole('button', { name: 'Guardar número' });
    expect(boton).toBeDisabled();
    expect(screen.getByText(/sin el número no se puede vincular el celular/)).toBeInTheDocument();
    await user.type(campo, '11 0000-0860');
    await user.click(boton);
    expect(api.patch).toHaveBeenCalledWith('/whatsapp/lineas/4', { numero: '11 0000-0860' });
  });
});
