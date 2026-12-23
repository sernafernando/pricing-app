/**
 * The open chat's folder and flags under the conversation header (owner L6-L7): where the chat sits for me, "Mover a…"
 * my folders or back to the inbox, and its flags, put or taken off from "Etiquetas"; a flag chip filters the list.
 * API mocked per handoffs/whatsapp-carpetas-plan.md §Frontend contract. Invented names.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import OrganizarChat from './OrganizarChat';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), put: vi.fn(), delete: vi.fn() } }));

const URGENTE = { id: 1, nombre: 'Urgente', color: 'rojo', global: true };
const COTIZAR = { id: 2, nombre: 'Para cotizar', color: 'amarillo', global: true };
const MAYORISTA = { id: 9, nombre: 'Mayorista', color: 'verde', global: false };
const ETIQUETAS = [COTIZAR, URGENTE, MAYORISTA];
const CARPETAS = [
  { id: 10, nombre: 'Clientes grandes', orden: 1 },
  { id: 20, nombre: 'Licitaciones', orden: 2 },
];

let onCambio;
let onEtiqueta;
let onOrganizar;

function montar(props = {}) {
  return render(
    <OrganizarChat
      chatId={5}
      carpetas={CARPETAS}
      etiquetas={ETIQUETAS}
      onCambio={onCambio}
      onEtiqueta={onEtiqueta}
      onOrganizar={onOrganizar}
      {...props}
    />,
  );
}

beforeEach(() => {
  onCambio = vi.fn();
  onEtiqueta = vi.fn();
  onOrganizar = vi.fn();
  api.get.mockReset();
  api.put.mockReset();
  api.delete.mockReset();
  api.get.mockResolvedValue({ data: { carpeta_id: 10, etiquetas: [URGENTE] } });
});

describe('OrganizarChat after the manager changes the flags', () => {
  it('reads the chat again when a flag is renamed or deleted, so its chips follow', async () => {
    const { rerender } = montar();
    await screen.findByRole('button', { name: 'Urgente' });
    api.get.mockResolvedValue({ data: { carpeta_id: 10, etiquetas: [{ ...URGENTE, nombre: 'Muy urgente' }] } });

    rerender(
      <OrganizarChat
        chatId={5}
        carpetas={CARPETAS}
        etiquetas={[COTIZAR, { ...URGENTE, nombre: 'Muy urgente' }, MAYORISTA]}
        onCambio={onCambio}
        onEtiqueta={onEtiqueta}
        onOrganizar={onOrganizar}
      />,
    );

    expect(await screen.findByRole('button', { name: 'Muy urgente' })).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledTimes(2);
  });

  it('does not read it again when the flags are the same', async () => {
    const { rerender } = montar();
    await screen.findByRole('button', { name: 'Urgente' });

    rerender(
      <OrganizarChat
        chatId={5}
        carpetas={CARPETAS}
        etiquetas={ETIQUETAS.map((e) => ({ ...e }))}
        onCambio={onCambio}
        onEtiqueta={onEtiqueta}
        onOrganizar={onOrganizar}
      />,
    );

    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(1));
  });
});

describe('OrganizarChat', () => {
  it("shows the chat's folder for me and its flags", async () => {
    montar();
    const grupo = await screen.findByRole('group', { name: 'Carpeta y etiquetas del chat' });
    expect(api.get).toHaveBeenCalledWith('/whatsapp/chats/5/organizacion');
    expect(within(grupo).getByRole('button', { name: 'Mover a… (ahora en Clientes grandes)' })).toBeInTheDocument();
    expect(within(grupo).getByRole('button', { name: 'Urgente' })).toBeInTheDocument();
  });

  it('says the inbox when the chat is in none of my folders', async () => {
    api.get.mockResolvedValue({ data: { carpeta_id: null, etiquetas: [] } });
    montar();
    expect(await screen.findByRole('button', { name: 'Mover a… (ahora en Bandeja de entrada)' })).toBeInTheDocument();
    expect(screen.getByText('Sin etiquetas')).toBeInTheDocument();
  });

  it('moves the chat to another folder or back to the inbox, and refreshes the list', async () => {
    api.put.mockResolvedValueOnce({ data: { carpeta_id: 20, etiquetas: [URGENTE] } });
    api.put.mockResolvedValueOnce({ data: { carpeta_id: null, etiquetas: [URGENTE] } });
    const user = userEvent.setup();
    montar();
    await user.click(await screen.findByRole('button', { name: /Mover a…/ }));
    const menu = screen.getByRole('menu', { name: 'Mover a' });
    expect(within(menu).getAllByRole('menuitemradio').map((i) => [i.textContent, i.getAttribute('aria-checked')])).toEqual([
      ['Bandeja de entrada', 'false'],
      ['Clientes grandes', 'true'],
      ['Licitaciones', 'false'],
    ]);

    await user.click(within(menu).getByRole('menuitemradio', { name: 'Licitaciones' }));
    expect(api.put).toHaveBeenCalledWith('/whatsapp/chats/5/carpeta', { carpeta_id: 20 });
    expect(await screen.findByRole('button', { name: 'Mover a… (ahora en Licitaciones)' })).toBeInTheDocument();
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(onCambio).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole('button', { name: /Mover a…/ }));
    await user.click(screen.getByRole('menuitemradio', { name: 'Bandeja de entrada' }));
    expect(api.put).toHaveBeenLastCalledWith('/whatsapp/chats/5/carpeta', { carpeta_id: null });
    expect(await screen.findByRole('button', { name: 'Mover a… (ahora en Bandeja de entrada)' })).toBeInTheDocument();
  });

  it('points to the manager when I have no folders yet', async () => {
    const user = userEvent.setup();
    montar({ carpetas: [] });
    await user.click(await screen.findByRole('button', { name: /Mover a…/ }));
    await user.click(screen.getByRole('button', { name: 'Crear una carpeta' }));
    expect(onOrganizar).toHaveBeenCalled();
  });

  it('puts and takes off flags, global ones too, and refreshes the list', async () => {
    api.put.mockResolvedValue({ data: { carpeta_id: 10, etiquetas: [URGENTE, MAYORISTA] } });
    api.delete.mockResolvedValue({ status: 204, data: '' });
    const user = userEvent.setup();
    montar();
    await user.click(await screen.findByRole('button', { name: 'Etiquetas' }));
    const menu = screen.getByRole('menu', { name: 'Etiquetas del chat' });
    expect(within(menu).getAllByRole('menuitemcheckbox').map((i) => [i.textContent, i.getAttribute('aria-checked')])).toEqual([
      ['Para cotizarGlobal', 'false'],
      ['UrgenteGlobal', 'true'],
      ['Mayorista', 'false'],
    ]);

    await user.click(within(menu).getByRole('menuitemcheckbox', { name: /Mayorista/ }));
    expect(api.put).toHaveBeenCalledWith('/whatsapp/chats/5/etiquetas/9');
    await waitFor(() => expect(within(menu).getByRole('menuitemcheckbox', { name: /Mayorista/ })).toHaveAttribute('aria-checked', 'true'));

    await user.click(within(menu).getByRole('menuitemcheckbox', { name: /Urgente/ }));
    expect(api.delete).toHaveBeenCalledWith('/whatsapp/chats/5/etiquetas/1');
    await waitFor(() => expect(within(menu).getByRole('menuitemcheckbox', { name: /Urgente/ })).toHaveAttribute('aria-checked', 'false'));
    // The menu stays open to tick several flags in a row.
    expect(screen.getByRole('menu', { name: 'Etiquetas del chat' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Urgente' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Mayorista' })).toBeInTheDocument();
    expect(onCambio).toHaveBeenCalledTimes(2);
  });

  it("uses the DELETE's answer when the API sends one", async () => {
    api.delete.mockResolvedValue({ status: 200, data: { carpeta_id: 10, etiquetas: [MAYORISTA] } });
    const user = userEvent.setup();
    montar();
    await user.click(await screen.findByRole('button', { name: 'Etiquetas' }));
    await user.click(screen.getByRole('menuitemcheckbox', { name: /Urgente/ }));
    await waitFor(() => expect(screen.getByRole('menuitemcheckbox', { name: /Mayorista/ })).toHaveAttribute('aria-checked', 'true'));
  });

  it("filters the list by a flag from the chat's chip", async () => {
    const user = userEvent.setup();
    montar();
    await user.click(await screen.findByRole('button', { name: 'Urgente' }));
    expect(onEtiqueta).toHaveBeenCalledWith(1);
  });

  it("shows the API's reason when a change is refused, and keeps what was there", async () => {
    api.put.mockRejectedValue({ response: { status: 404, data: { detail: 'Carpeta no encontrada' } } });
    const user = userEvent.setup();
    montar();
    await user.click(await screen.findByRole('button', { name: /Mover a…/ }));
    await user.click(screen.getByRole('menuitemradio', { name: 'Licitaciones' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Carpeta no encontrada');
    expect(screen.getByRole('button', { name: 'Mover a… (ahora en Clientes grandes)' })).toBeInTheDocument();
    expect(onCambio).not.toHaveBeenCalled();
  });

  it('shows nothing when the chat cannot be organized (API missing or refusing)', async () => {
    api.get.mockRejectedValue({ response: { status: 404 } });
    const { container } = montar();
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });
});
