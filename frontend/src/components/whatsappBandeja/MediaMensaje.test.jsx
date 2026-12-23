/**
 * A message's media in the WhatsApp inbox (WAHA bandeja B3b, owner L-owner-0412-1): photo thumbnails that open a
 * viewer (zoom, download, new tab), video/audio played on demand, documents opened or downloaded, and the
 * "no longer on WhatsApp" card. Files come as blobs from `GET /whatsapp/mensajes/{id}/media`.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import MediaMensaje from './MediaMensaje';

vi.mock('../../services/api', () => ({ default: { get: vi.fn() } }));

const m = (extra) => ({ id: 7, tipo: 'image', texto: null, media_tipo: 'image/jpeg', media_bytes: 412000, tiene_media: true, ...extra });

beforeEach(() => {
  api.get.mockReset();
  api.get.mockResolvedValue({ data: new Blob(['x']), headers: { 'content-disposition': 'inline; filename="whatsapp-7.jpg"' } });
  let n = 0;
  globalThis.URL.createObjectURL = vi.fn(() => `blob:archivo-${(n += 1)}`);
  globalThis.URL.revokeObjectURL = vi.fn();
  vi.spyOn(window, 'open').mockImplementation(() => null);
});

describe('MediaMensaje', () => {
  it('shows a photo thumbnail that opens the viewer with zoom, download and new tab', async () => {
    const user = userEvent.setup();
    render(<MediaMensaje m={m()} />);
    const boton = screen.getByRole('button', { name: 'Ver imagen' });
    // The thumbnail is decorative (alt=""): the button carries the name.
    await waitFor(() => expect(boton.querySelector('img')).toHaveAttribute('src', 'blob:archivo-1'));
    expect(api.get).toHaveBeenCalledWith('/whatsapp/mensajes/7/media', { params: { miniatura: true }, responseType: 'blob' });
    await user.click(boton);
    const visor = screen.getByRole('dialog', { name: 'Imagen' });
    expect(api.get).toHaveBeenLastCalledWith('/whatsapp/mensajes/7/media', { params: undefined, responseType: 'blob' });
    expect(await within(visor).findByRole('img', { name: 'Imagen del chat' })).toHaveAttribute('src', 'blob:archivo-2');
    expect(within(visor).getByRole('link', { name: 'Descargar' })).toHaveAttribute('download', 'whatsapp-7.jpg');
    const nueva = within(visor).getByRole('link', { name: 'Abrir en otra pestaña' });
    expect(nueva).toHaveAttribute('target', '_blank');
    expect(nueva).toHaveAttribute('rel', 'noopener noreferrer');
    await user.click(within(visor).getByRole('button', { name: 'Ver en tamaño real' }));
    expect(within(visor).getByRole('button', { name: 'Ajustar a la pantalla' })).toBeInTheDocument();
    await user.click(within(visor).getByRole('button', { name: 'Cerrar imagen' }));
    expect(boton).toHaveFocus();
    await user.click(boton);
    const otra = screen.getByRole('dialog', { name: 'Imagen' });
    await within(otra).findByRole('link', { name: 'Descargar' });
    within(otra).getByRole('button', { name: 'Cerrar imagen' }).focus();
    await user.tab();
    expect(within(otra).getByRole('button', { name: 'Ver en tamaño real' })).toHaveFocus(); // Tab stays in the viewer
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(boton).toHaveFocus();
  });

  it('says when WhatsApp no longer has the file', async () => {
    api.get.mockRejectedValue({ response: { status: 410, data: new Blob() } });
    render(<MediaMensaje m={m()} />);
    expect(await screen.findByText('Ya no disponible en WhatsApp')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Ver imagen' })).not.toBeInTheDocument();
  });

  it('brings an audio only when asked and plays it in place', async () => {
    const user = userEvent.setup();
    render(<MediaMensaje m={m({ tipo: 'ptt', media_tipo: 'audio/ogg; codecs=opus', media_bytes: 30000 })} />);
    expect(api.get).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Reproducir' }));
    expect(await screen.findByLabelText('Audio del chat')).toHaveAttribute('src', 'blob:archivo-1');
  });

  it('opens a PDF in a new tab and downloads any document', async () => {
    const user = userEvent.setup();
    render(<MediaMensaje m={m({ tipo: 'document', media_tipo: 'application/pdf', media_bytes: 188416 })} />);
    expect(screen.getByText('184 KB')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Abrir' }));
    await waitFor(() => expect(window.open).toHaveBeenCalledWith('blob:archivo-1', '_blank', 'noopener,noreferrer'));
    expect(api.get).toHaveBeenCalledTimes(1);
  });

  it('only downloads a type the browser could run', () => {
    render(<MediaMensaje m={m({ tipo: 'document', media_tipo: 'text/html' })} />);
    expect(screen.queryByRole('button', { name: 'Abrir' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Descargar' })).toBeInTheDocument();
  });

  it('offers the download when an image has no thumbnail', async () => {
    api.get.mockRejectedValueOnce({ response: { status: 404, data: new Blob() } });
    render(<MediaMensaje m={m({ media_tipo: 'image/heic' })} />);
    expect(await screen.findByRole('button', { name: 'Descargar' })).toBeInTheDocument();
  });
});
