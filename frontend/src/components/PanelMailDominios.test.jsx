/**
 * Admin → Mail → Dominios (handoffs/mail-dominios-servidor-tarea.md): each domain's IMAP and SMTP servers, loaded
 * once, with "La dirección y el usuario son iguales". Security goes with the port. Direction A: a title with a
 * count line, and create and edit in the side panel. Invented data.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react';
import PanelMailDominios from './PanelMailDominios';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));

const DOMINIO = {
  id: 3,
  dominio: 'example.com',
  imap_host: 'imap.example.com',
  imap_puerto: 993,
  smtp_host: 'smtp.example.com',
  smtp_puerto: 587,
  usuario_es_direccion: true,
  buzones: 2,
};

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockResolvedValue({ data: [DOMINIO] });
});

describe('PanelMailDominios', () => {
  it('lists each domain with its servers, the security of each port and its mailboxes', async () => {
    render(<PanelMailDominios />);
    const fila = (await screen.findByText('example.com')).closest('tr');
    expect(fila).toHaveTextContent('2 buzones');
    expect(fila).toHaveTextContent('imap.example.com');
    expect(fila).toHaveTextContent('993 · SSL/TLS');
    expect(fila).toHaveTextContent('587 · STARTTLS');
    expect(fila).toHaveTextContent('Igual a la dirección');
    expect(screen.getByText('1 dominio · 2 buzones')).toBeInTheDocument();
  });

  it('creates a domain in the side panel, the SMTP security choosing the port', async () => {
    api.post.mockResolvedValue({ data: { ...DOMINIO, id: 4, dominio: 'otra.com.ar', buzones: 0 } });
    render(<PanelMailDominios />);
    fireEvent.click(await screen.findByRole('button', { name: /Nuevo dominio/ }));
    const panel = screen.getByRole('complementary', { name: 'Nuevo dominio' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    fireEvent.change(within(panel).getByLabelText('Dominio'), { target: { value: 'otra.com.ar' } });
    fireEvent.change(within(panel).getByLabelText('Servidor IMAP'), { target: { value: 'imap.otra.com.ar' } });
    fireEvent.change(within(panel).getByLabelText('Servidor SMTP'), { target: { value: 'smtp.otra.com.ar' } });
    fireEvent.change(within(panel).getByLabelText('Seguridad SMTP'), { target: { value: '587' } });
    fireEvent.click(within(panel).getByLabelText('La dirección y el usuario son iguales'));
    fireEvent.click(within(panel).getByRole('button', { name: /Guardar dominio/ }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/mail/dominios', {
        dominio: 'otra.com.ar',
        imap_host: 'imap.otra.com.ar',
        imap_puerto: 993,
        smtp_host: 'smtp.otra.com.ar',
        smtp_puerto: 587,
        usuario_es_direccion: true,
      }),
    );
    expect(await screen.findByText('otra.com.ar')).toBeInTheDocument();
    expect(screen.queryByRole('complementary')).not.toBeInTheDocument();
  });

  it('edits a domain and says the mailboxes already loaded keep their servers', async () => {
    api.put.mockResolvedValue({ data: { ...DOMINIO, smtp_host: 'mail.example.com' } });
    render(<PanelMailDominios />);
    const fila = (await screen.findByText('example.com')).closest('tr');
    fireEvent.click(within(fila).getByRole('button', { name: 'Editar example.com' }));
    const panel = screen.getByRole('complementary', { name: 'Dominio example.com' });
    expect(panel).toHaveTextContent('Los 2 buzones ya cargados no cambian');
    fireEvent.change(within(panel).getByLabelText('Servidor SMTP'), { target: { value: 'mail.example.com' } });
    fireEvent.click(within(panel).getByRole('button', { name: /Guardar dominio/ }));
    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/mail/dominios/3', expect.objectContaining({ smtp_host: 'mail.example.com' })),
    );
  });

  it('deletes a domain only after confirming it', async () => {
    api.delete.mockResolvedValue({});
    render(<PanelMailDominios />);
    const fila = (await screen.findByText('example.com')).closest('tr');
    fireEvent.click(within(fila).getByRole('button', { name: 'Editar example.com' }));
    const panel = screen.getByRole('complementary', { name: 'Dominio example.com' });
    fireEvent.click(within(panel).getByRole('button', { name: 'Borrar dominio' }));
    expect(api.delete).not.toHaveBeenCalled();
    fireEvent.click(within(panel).getByRole('button', { name: 'Sí, borrar' }));
    await waitFor(() => expect(api.delete).toHaveBeenCalledWith('/mail/dominios/3'));
    await waitFor(() => expect(screen.queryByText('example.com')).not.toBeInTheDocument());
  });

  it('shows the API\'s message when the domain already exists', async () => {
    api.post.mockRejectedValue({ response: { status: 409, data: { error: { message: 'Ya hay un dominio example.com' } } } });
    render(<PanelMailDominios />);
    fireEvent.click(await screen.findByRole('button', { name: /Nuevo dominio/ }));
    const panel = screen.getByRole('complementary', { name: 'Nuevo dominio' });
    fireEvent.change(within(panel).getByLabelText('Dominio'), { target: { value: 'example.com' } });
    fireEvent.change(within(panel).getByLabelText('Servidor IMAP'), { target: { value: 'i' } });
    fireEvent.change(within(panel).getByLabelText('Servidor SMTP'), { target: { value: 's' } });
    fireEvent.click(within(panel).getByRole('button', { name: /Guardar dominio/ }));
    expect(await within(panel).findByRole('alert')).toHaveTextContent('Ya hay un dominio example.com');
  });
});
