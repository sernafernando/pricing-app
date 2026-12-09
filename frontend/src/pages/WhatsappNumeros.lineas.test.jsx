/**
 * Números para vincular → Líneas (whatsapp-familiar-plan F4, `whatsapp.config`): each WhatsApp line with its owner,
 * state and familiar count; a new line starts inactive; the familiar numbers are pre-loaded before activating, and
 * activating with none asks first; the admin sees the loaded numbers only by their last 4 digits, and only the line's
 * owner removes one. Mocked API (F3 contract proposed to vpfdiseno); invented numbers and names.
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

  it('changing the owner saves it', async () => {
    api.patch.mockResolvedValueOnce({ data: linea({ owner: { usuario_id: 7, nombre: 'Carla Méndez' } }) });
    const user = await abrirLineas();
    const agus = await tarjeta('Agus');
    await user.selectOptions(await within(agus).findByRole('combobox', { name: 'Dueño de la línea' }), '7');
    await waitFor(() => expect(api.patch).toHaveBeenCalledWith('/whatsapp/lineas/4', { owner_usuario_id: 7 }));
    expect(await screen.findByRole('status')).toHaveTextContent('Dueño de Agus: Carla Méndez');
  });

  it('pre-loads familiar numbers, one per line, and reports only counts', async () => {
    api.post.mockResolvedValueOnce({ data: { agregados: 2, ya_estaban: 0, invalidos: 1 } });
    const user = await abrirLineas();
    const agus = await tarjeta('Agus');
    await user.type(within(agus).getByRole('textbox', { name: 'Cargar familiares de Agus' }), '11 5555-0101{enter}+54 9 11 5555-0102{enter}{enter}abc');
    await user.click(within(agus).getByRole('button', { name: 'Cargar familiares' }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/whatsapp/lineas/4/familiares', { numeros: ['11 5555-0101', '+54 9 11 5555-0102', 'abc'] }),
    );
    expect(await screen.findByRole('status')).toHaveTextContent('Familiares de Agus: 2 agregados, 0 ya estaban, 1 inválido');
    expect(within(agus).getByRole('textbox', { name: 'Cargar familiares de Agus' })).toHaveValue('');
  });

  it('the admin sees the loaded numbers by their last 4 digits only, and cannot remove them', async () => {
    const user = await abrirLineas();
    const agus = await tarjeta('Agus');
    await user.click(within(agus).getByRole('button', { name: 'Ver familiares (3)' }));
    const lista = await within(agus).findByRole('list', { name: 'Familiares de Agus' });
    expect(within(lista).getAllByRole('listitem')).toHaveLength(3);
    expect(within(lista).getByText('•••• 0101')).toBeInTheDocument();
    expect(within(lista).getAllByText(/Agustina Ríos/)).toHaveLength(2);
    expect(within(lista).queryByRole('button', { name: /Quitar/ })).not.toBeInTheDocument();
    expect(lista).not.toHaveTextContent('5555');
  });

  it('the line owner sees full numbers and removes one', async () => {
    familiares = { total: 1, items: [{ id: 31, numero: '5491155550101', ultimos4: '0101', cargado_por: { nombre: 'Agustina Ríos' }, creado_en: '2026-12-09T12:00:00Z' }] };
    api.delete.mockResolvedValueOnce({ status: 204 });
    const user = await abrirLineas();
    const agus = await tarjeta('Agus');
    await user.click(within(agus).getByRole('button', { name: 'Ver familiares (3)' }));
    const lista = await within(agus).findByRole('list', { name: 'Familiares de Agus' });
    expect(within(lista).getByText('+5491155550101')).toBeInTheDocument();
    await user.click(within(lista).getByRole('button', { name: 'Quitar +5491155550101' }));
    await waitFor(() => expect(api.delete).toHaveBeenCalledWith('/whatsapp/lineas/4/familiares/31'));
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
});
