/**
 * Mail bulk actions bar (handoffs/mail-acciones-masivas-tarea.md S1-S2): the count of the selection and its actions:
 * mark read / unread, delete (with confirmation, and a second one to delete for good from the Trash), move to a server
 * folder of the one mailbox selected, and link to one customer. Failures are listed per mail. Invented data.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import AccionesMasivas from './AccionesMasivas';
import api from '../../services/api';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));

let onHecho;
beforeEach(() => {
  vi.clearAllMocks();
  onHecho = vi.fn();
  api.post.mockImplementation((url, cuerpo) => Promise.resolve({ data: { ok: cuerpo.ids, fallidos: [] } }));
  api.get.mockImplementation((url) => {
    if (url === '/mail/buzones/1/carpetas')
      return Promise.resolve({
        data: [
          { nombre: 'INBOX', papelera: false, destino: true },
          { nombre: 'INBOX.Archive', papelera: false, destino: true },
          { nombre: 'INBOX.Trash', papelera: true, destino: false },
        ],
      });
    if (url === '/mail/vincular/clientes') return Promise.resolve({ data: [{ id: 100, nombre: 'Cliente Ejemplo SA' }] });
    return Promise.reject(new Error(url));
  });
});

const barra = (props = {}) =>
  render(
    <AccionesMasivas ids={[11, 12, 13]} buzonUnico={1} puedeEscribir puedeVincular onHecho={onHecho} onLimpiar={vi.fn()} {...props} />,
  );

describe('AccionesMasivas', () => {
  it('shows the count and marks the selection read or unread', async () => {
    barra();
    expect(screen.getByText('3 seleccionados')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Marcar leído' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/mail/acciones/leido', { ids: [11, 12, 13], leido: true }));
    await waitFor(() => expect(onHecho).toHaveBeenCalledWith({ ok: [11, 12, 13], fallidos: [] }));
    fireEvent.click(screen.getByRole('button', { name: 'Marcar no leído' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/mail/acciones/leido', { ids: [11, 12, 13], leido: false }));
  });

  it('deletes only after confirming, and lists what failed', async () => {
    api.post.mockResolvedValue({ data: { ok: [11, 13], fallidos: [{ id: 12, error: 'NO move failed' }] } });
    barra();
    fireEvent.click(screen.getByRole('button', { name: 'Borrar' }));
    const dialogo = screen.getByRole('alertdialog');
    expect(dialogo).toHaveTextContent('Papelera');
    expect(dialogo).toHaveTextContent('queda registro');
    expect(api.post).not.toHaveBeenCalled();
    fireEvent.click(within(dialogo).getByRole('button', { name: 'Borrar 3 mails' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/mail/acciones/borrar', { ids: [11, 12, 13] }));
    expect(await screen.findByRole('alert')).toHaveTextContent('1 no se pudo: NO move failed');
  });

  it('mail in the Trash is deleted for good only with a second, explicit confirmation', async () => {
    api.post.mockResolvedValueOnce({
      data: { ok: [], fallidos: [{ id: 11, error: 'Está en la Papelera: se borra para siempre. Confirmalo para borrarlo' }] },
    });
    barra({ ids: [11] });
    fireEvent.click(screen.getByRole('button', { name: 'Borrar' }));
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Borrar 1 mail' }));
    const otra = await screen.findByRole('alertdialog');
    expect(otra).toHaveTextContent('Está en la Papelera: 1 mail se borra para siempre');
    api.post.mockResolvedValueOnce({ data: { ok: [11], fallidos: [] } });
    fireEvent.click(within(otra).getByRole('button', { name: 'Borrar para siempre' }));
    await waitFor(() => expect(api.post).toHaveBeenLastCalledWith('/mail/acciones/borrar', { ids: [11], para_siempre: true }));
  });

  it('a mailbox without a Trash also asks the second confirmation, saying why', async () => {
    api.post.mockResolvedValueOnce({
      data: { ok: [], fallidos: [{ id: 11, error: 'El servidor no tiene Papelera: se borra para siempre. Confirmalo para borrarlo' }] },
    });
    barra({ ids: [11] });
    fireEvent.click(screen.getByRole('button', { name: 'Borrar' }));
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Borrar 1 mail' }));
    const otra = await screen.findByRole('alertdialog', { name: 'Confirmar borrado para siempre' });
    expect(otra).toHaveTextContent('El servidor no tiene Papelera');
    expect(otra).not.toHaveTextContent('ya está en la Papelera');
  });

  it('without permission to write there is no delete nor move', () => {
    barra({ puedeEscribir: false, puedeVincular: false });
    expect(screen.queryByRole('button', { name: 'Borrar' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Mover' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Vincular a cliente' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Marcar leído' })).toBeInTheDocument();
  });

  it('moves to a folder of the one mailbox selected, and the moved mail stays in Pricing', async () => {
    const onQuitados = vi.fn();
    barra({ onQuitados });
    fireEvent.click(screen.getByRole('button', { name: 'Mover' }));
    const destino = await screen.findByLabelText('Carpeta de destino');
    // Every folder but the Trash (Delete goes there): INBOX too (mail-todas-las-carpetas S3).
    expect(screen.getByRole('option', { name: 'INBOX.Archive' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'INBOX' })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'INBOX.Trash' })).not.toBeInTheDocument();
    fireEvent.change(destino, { target: { value: 'INBOX.Archive' } });
    fireEvent.click(screen.getByRole('button', { name: 'Mover 3 mails' }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/mail/acciones/mover', { ids: [11, 12, 13], carpeta: 'INBOX.Archive' }),
    );
    await waitFor(() => expect(onHecho).toHaveBeenCalled());
    expect(onQuitados).not.toHaveBeenCalled(); // it shows in its new folder: the open mail is not closed
  });

  it('moving needs one mailbox', () => {
    barra({ buzonUnico: null });
    expect(screen.getByRole('button', { name: 'Mover' })).toBeDisabled();
  });

  it('links the selection to one customer', async () => {
    barra();
    fireEvent.click(screen.getByRole('button', { name: 'Vincular a cliente' }));
    fireEvent.change(screen.getByLabelText('Buscar cliente'), { target: { value: 'clie' } });
    fireEvent.click(await screen.findByRole('button', { name: 'Cliente Ejemplo SA' }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/mail/acciones/vincular', { ids: [11, 12, 13], cliente_cust_id: 100 }),
    );
  });

  it('clearing the customer search clears the old results', async () => {
    barra();
    fireEvent.click(screen.getByRole('button', { name: 'Vincular a cliente' }));
    fireEvent.change(screen.getByLabelText('Buscar cliente'), { target: { value: 'clie' } });
    await screen.findByRole('button', { name: 'Cliente Ejemplo SA' });
    fireEvent.change(screen.getByLabelText('Buscar cliente'), { target: { value: 'c' } });
    expect(screen.queryByRole('button', { name: 'Cliente Ejemplo SA' })).toBeNull();
  });
});
