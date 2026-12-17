/** Admin → Mail → Firmas (mail.administrar): every user's and every mailbox's signature, each editable (S2, S4). */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import PanelMailFirmas from './PanelMailFirmas';
import api from '../services/api';
import estilos from './PanelMailBuzones.module.css';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));

const FIRMA = {
  logo_url: null,
  contenido: '<p>Ana</p>',
  cargo: null,
  telefono: null,
  html: '<table></table>',
  guardada: true,
};
const LISTADO = {
  usuarios: [
    { usuario_id: 5, nombre: 'Ana Pérez', email: 'ana@example.com', firma: FIRMA },
    { usuario_id: 6, nombre: 'Beto Gómez', email: null, firma: null },
  ],
  buzones: [{ buzon_id: 2, direccion: 'ventas@example.com', nombre: 'Ventas', general: true, firma: null }],
};

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation((url) => Promise.resolve({ data: url === '/mail/firmas' ? LISTADO : FIRMA }));
  api.put.mockResolvedValue({ data: FIRMA });
});

describe('PanelMailFirmas', () => {
  it('lists every user and mailbox with whether its signature is saved', async () => {
    render(<PanelMailFirmas />);
    const usuarios = await screen.findByRole('table', { name: 'Firmas por persona' });
    expect(within(usuarios).getByText('Ana Pérez').closest('tr')).toHaveTextContent('Guardada');
    expect(within(usuarios).getByText('Beto Gómez').closest('tr')).toHaveTextContent('Plantilla');
    const casillas = screen.getByRole('table', { name: 'Firmas de casillas' });
    expect(within(casillas).getByText('ventas@example.com').closest('tr')).toHaveTextContent('General');
  });

  it('edits a user\'s signature through the admin URL', async () => {
    render(<PanelMailFirmas />);
    const fila = (await screen.findByText('Ana Pérez')).closest('tr');
    fireEvent.click(within(fila).getByRole('button', { name: 'Editar firma de Ana Pérez' }));
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/mail/firmas/usuarios/5'));
    // Direction A (handoffs/mail-estetica-y-enviados-tarea.md L-pick): edits open in the side panel, not a modal.
    const panel = await screen.findByRole('complementary', { name: 'Firma de Ana Pérez' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(fila).toHaveClass(estilos.filaActiva);
    fireEvent.click(await within(panel).findByRole('button', { name: 'Guardar firma' }));
    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/mail/firmas/usuarios/5', expect.objectContaining({ contenido: '<p>Ana</p>' })),
    );
    fireEvent.click(within(panel).getByRole('button', { name: 'Cerrar' }));
    expect(screen.queryByRole('complementary', { name: 'Firma de Ana Pérez' })).not.toBeInTheDocument();
  });

  it('heads each group like the mailboxes above: a title and a count line', async () => {
    render(<PanelMailFirmas />);
    await screen.findByRole('table', { name: 'Firmas por persona' });
    expect(screen.getByText('2 personas · 1 con firma guardada')).toBeInTheDocument();
    expect(screen.getByText('1 casilla · 1 general')).toBeInTheDocument();
  });

  it('edits a mailbox\'s signature through the admin URL', async () => {
    render(<PanelMailFirmas />);
    const fila = (await screen.findByText('ventas@example.com')).closest('tr');
    fireEvent.click(within(fila).getByRole('button', { name: 'Editar firma de ventas@example.com' }));
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/mail/firmas/buzones/2'));
  });
});
