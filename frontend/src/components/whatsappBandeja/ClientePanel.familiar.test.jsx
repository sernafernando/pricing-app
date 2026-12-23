/**
 * "Familiar" chats (whatsapp-familiar-plan F4, owner L10): only the owner of the chat's line marks or unmarks it,
 * after confirming what it does; a familiar chat says so and offers no customer link or "interno"; a linked chat must
 * be unlinked first. The backend decides who sees it (#2568 + feat/whatsapp-familiares-lineas @1a363b2d7, which serves /chats/{id}/familiar): the frontend only reads `familiar` and
 * `puede_marcar_familiar`. Invented numbers and names.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import ClientePanel from './ClientePanel';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../../hooks/useDebounce', () => ({ useDebounce: (v) => v }));
const perms = vi.hoisted(() => ({ granted: [] }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => perms.granted.includes(code) }),
}));

const chat = (extra) => ({
  chat_id: 1,
  telefono: '5491155550142',
  nombre: 'Mamá',
  phone_id: 4,
  linea: 'Agus',
  estado: 'pendiente',
  volvio_a_escribir: false,
  ultimo_mensaje: '2026-12-03T13:42:00Z',
  cust_id: null,
  cliente: null,
  vendedor: { sm_id: null, nombre: null, fuente: null },
  ...extra,
});
const detalle = (extra) => ({ chat: chat(), cliente: null, otros_chats: [], familiar: false, puede_marcar_familiar: true, ...extra });
const falla = (status, data) => Object.assign(new Error(String(status)), { response: { status, data } });

function panel(d, extra) {
  const props = { detalle: d, abierto: false, onCerrar: vi.fn(), onCambio: vi.fn(), onElegir: vi.fn(), ahora: new Date('2026-12-03T15:00:00Z'), ...extra };
  render(<ClientePanel {...props} />);
  return props;
}
const dialogo = async (titulo) => (await screen.findByRole('heading', { name: titulo })).closest('.modal-tesla');

beforeEach(() => {
  perms.granted = ['whatsapp.vincular', 'whatsapp.config'];
  for (const m of [api.get, api.post, api.put, api.delete]) m.mockReset();
  api.get.mockResolvedValue({ data: [] });
});

describe('ClientePanel — familiar', () => {
  it('the line owner marks a chat as familiar after confirming', async () => {
    api.post.mockResolvedValueOnce({ data: { familiar: true } });
    const user = userEvent.setup();
    const props = panel(detalle());
    await user.click(screen.getByRole('button', { name: 'Marcar como familiar' }));
    const modal = await dialogo('Marcar como familiar');
    expect(within(modal).getByText(/Solo vos vas a ver este chat/)).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
    await user.click(within(modal).getByRole('button', { name: 'Marcar' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/whatsapp/chats/1/familiar', {}));
    expect(await screen.findByRole('status')).toHaveTextContent('Marcado como familiar: solo vos lo ves.');
    expect(props.onCambio).toHaveBeenCalled();
  });

  it('a familiar chat says so, offers no customer link nor interno, and unmarking asks first', async () => {
    api.delete.mockResolvedValueOnce({ data: { familiar: false } });
    const user = userEvent.setup();
    panel(detalle({ familiar: true }));
    expect(screen.getByText('Familiar: solo lo ves vos.')).toBeInTheDocument();
    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Marcar como interno/ })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Quitar familiar' }));
    const modal = await dialogo('Quitar familiar');
    expect(within(modal).getByText(/Quien lea esta línea va a poder verlo/)).toBeInTheDocument();
    await user.click(within(modal).getByRole('button', { name: 'Quitar' }));
    await waitFor(() => expect(api.delete).toHaveBeenCalledWith('/whatsapp/chats/1/familiar'));
    expect(await screen.findByRole('status')).toHaveTextContent('Ya no es familiar.');
  });

  it('a linked chat must be unlinked first', () => {
    panel(detalle({ chat: chat({ estado: 'vinculado', cust_id: 48213, cliente: 'Electricidad Quiroga SRL' }) }));
    const boton = screen.getByRole('button', { name: 'Marcar como familiar' });
    expect(boton).toBeDisabled();
    expect(boton).toHaveAccessibleDescription('Para marcarlo como familiar, primero desvinculalo del cliente.');
  });

  it('only the line owner sees the mark', () => {
    panel(detalle({ puede_marcar_familiar: false }));
    expect(screen.queryByRole('button', { name: 'Marcar como familiar' })).not.toBeInTheDocument();
  });

  it('a refusal shows the reason and keeps the chat as it was', async () => {
    api.post.mockRejectedValueOnce(falla(409, { codigo: 'chat_vinculado', detail: 'El chat está vinculado a un cliente: desvinculalo primero.' }));
    const user = userEvent.setup();
    const props = panel(detalle());
    await user.click(screen.getByRole('button', { name: 'Marcar como familiar' }));
    await user.click(within(await dialogo('Marcar como familiar')).getByRole('button', { name: 'Marcar' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('El chat está vinculado a un cliente: desvinculalo primero.');
    expect(props.onCambio).not.toHaveBeenCalled();
  });

  it('on the phone sheet, Escape closes the confirmation and leaves the sheet open', async () => {
    // The dialog is a portal inside the sheet: its Escape must not reach the sheet's own key handler.
    const user = userEvent.setup();
    const props = panel(detalle(), { hoja: true, abierto: true });
    await user.click(screen.getByRole('button', { name: 'Marcar como familiar' }));
    await dialogo('Marcar como familiar');
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('heading', { name: 'Marcar como familiar' })).not.toBeInTheDocument());
    expect(props.onCerrar).not.toHaveBeenCalled();
    expect(api.post).not.toHaveBeenCalled();
  });
});
