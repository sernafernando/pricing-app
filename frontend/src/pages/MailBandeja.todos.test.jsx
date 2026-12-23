/**
 * CRM → Mail, "Todos" at the top of the folders shows every mailbox again (owner 23/12: "si estoy en todos los buzones
 * y apreto el inbox de uno cuando vuelvo a la parte de arriba donde dice todos se queda en ese buzón").
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import MailBandeja from './MailBandeja';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));

const DIRECCIONES = { 1: 'ventas@example.com', 2: 'compras@example.com' };
const NO_LEIDOS = { 1: 2, 2: 5 };

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation(async (url) => {
    if (url === '/mail/mis-buzones') return { data: [1, 2].map((id) => ({ id, direccion: DIRECCIONES[id], nombre: `B${id}` })) };
    if (url === '/mail/carpetas')
      return {
        data: [1, 2].flatMap((buzon_id) =>
          ['INBOX', 'INBOX.Archivo'].map((nombre) => ({
            buzon_id,
            nombre,
            delimitador: '.',
            papelera: false,
            enviados: false,
            no_leidos: nombre === 'INBOX' ? NO_LEIDOS[buzon_id] : 0,
          })),
        ),
      };
    return { data: { total: 0, no_leidos: 0, mensajes: [] } };
  });
});

const nav = () => within(screen.getByRole('navigation', { name: 'Carpetas' }));
const arbol = async (buzon, nombre) => {
  const grupo = (await screen.findByText(DIRECCIONES[buzon], { selector: 'p' })).parentElement;
  return within(grupo).getByRole('button', { name: nombre });
};
const pide = (params) =>
  waitFor(() => {
    const listas = api.get.mock.calls.filter(([url]) => url === '/mail/mensajes');
    expect(listas.at(-1)[1].params).toEqual({ ...params, offset: 0, limit: 50 });
  });
const abrir = () =>
  render(
    <MemoryRouter initialEntries={['/mail']}>
      <MailBandeja />
    </MemoryRouter>,
  );

describe('"Todos" after a mailbox folder', () => {
  it.each([
    ['its inbox', [[1, 'INBOX']]],
    ['another folder', [[1, 'Archivo']]],
    ['one mailbox and then the other', [[1, 'INBOX'], [2, 'INBOX']]],
  ])('shows every mailbox again after %s', async (_, pasos) => {
    abrir();
    for (const [buzon, nombre] of pasos) {
      fireEvent.click(await arbol(buzon, nombre));
      await pide({ buzon_id: buzon, carpeta_servidor: nombre === 'INBOX' ? 'INBOX' : 'INBOX.Archivo' });
      expect(screen.getByLabelText('Buzón')).toHaveValue(String(buzon));
    }
    fireEvent.click(nav().getByRole('button', { name: 'Todos' }));
    await pide({});
    expect(screen.getByLabelText('Buzón')).toHaveValue('');
    expect(nav().getByRole('button', { name: 'Todos' })).toHaveAttribute('aria-pressed', 'true');
    for (const [buzon, nombre] of pasos) expect(await arbol(buzon, nombre)).toHaveAttribute('aria-pressed', 'false');
    expect(within(nav().getByRole('button', { name: 'Recibidos' })).getByLabelText('7 sin leer')).toBeInTheDocument();
  });

  it('keeps the search and the other filters', async () => {
    abrir();
    fireEvent.click(await arbol(1, 'INBOX'));
    fireEvent.change(screen.getByLabelText('Buscar'), { target: { value: 'stock' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sin vincular' }));
    fireEvent.click(nav().getByRole('button', { name: 'Todos' }));
    await pide({ q: 'stock', vinculo: 'sin_vincular' });
  });

  it('Recibidos and Enviados stay in the chosen mailbox, and its count is that mailbox’s', async () => {
    abrir();
    fireEvent.click(await arbol(1, 'INBOX'));
    fireEvent.click(nav().getByRole('button', { name: 'Recibidos' }));
    await pide({ buzon_id: 1, carpeta: 'recibidos' });
    expect(within(nav().getByRole('button', { name: 'Recibidos' })).getByLabelText('2 sin leer')).toBeInTheDocument();
  });
});
