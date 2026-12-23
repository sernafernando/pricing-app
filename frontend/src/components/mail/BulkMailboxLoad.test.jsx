/**
 * Mail bulk mailbox load (handoffs/mail-buzones-carga-masiva-tarea.md, S1-S5): paste the Sheet's rows or upload a CSV,
 * review which rows will be created and why the others will not, then create them and see each row's outcome.
 * Invented data.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react';
import BulkMailboxLoad from './BulkMailboxLoad';
import api from '../../services/api';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));

const SHEET = 'Cuenta\tMail\tl0071635.ferozo.com\tPW\nventas\tventas@example.com\t\tclave-uno\n';

const PREVIEW = {
  ready: 1,
  rows: [
    { line: 2, address: 'ventas@example.com', name: 'ventas', status: 'ready', reason: null },
    { line: 3, address: 'otro@desconocido.com', name: 'otro', status: 'skipped', reason: 'unknown_domain' },
    { line: 4, address: 'sinclave@example.com', name: 'sinclave', status: 'skipped', reason: 'missing_password' },
  ],
};

const CREATED = {
  created: 1,
  rows: [
    { line: 2, address: 'ventas@example.com', name: 'ventas', status: 'created', reason: null },
    { line: 3, address: 'otro@desconocido.com', name: 'otro', status: 'skipped', reason: 'unknown_domain' },
  ],
};

const row = (address) => screen.getByText(address).closest('tr');

beforeEach(() => {
  vi.resetAllMocks();
});

describe('BulkMailboxLoad', () => {
  it('S1/S3: reviews the pasted rows and flags the ones that will not be created, with the reason', async () => {
    api.post.mockResolvedValueOnce({ data: PREVIEW });
    render(<BulkMailboxLoad onClose={vi.fn()} onCreated={vi.fn()} />);

    fireEvent.change(screen.getByLabelText(/Pegá las filas/), { target: { value: SHEET } });
    fireEvent.click(screen.getByRole('button', { name: 'Revisar' }));

    await screen.findByText('ventas@example.com');
    expect(api.post).toHaveBeenCalledWith('/mail/buzones/bulk/preview', { text: SHEET });
    expect(within(row('ventas@example.com')).getByText('Se crea')).toBeInTheDocument();
    expect(within(row('otro@desconocido.com')).getByText('Dominio no configurado en Mail Dominios')).toBeInTheDocument();
    expect(within(row('sinclave@example.com')).getByText('Falta la contraseña')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Crear 1 buzón' })).toBeEnabled();
  });

  it('S4: creates the valid rows and reports each row created or not created with its reason', async () => {
    const onCreated = vi.fn();
    api.post.mockResolvedValueOnce({ data: PREVIEW }).mockResolvedValueOnce({ data: CREATED });
    render(<BulkMailboxLoad onClose={vi.fn()} onCreated={onCreated} />);

    fireEvent.change(screen.getByLabelText(/Pegá las filas/), { target: { value: SHEET } });
    fireEvent.click(screen.getByRole('button', { name: 'Revisar' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Crear 1 buzón' }));

    await screen.findByText('Creado');
    expect(api.post).toHaveBeenLastCalledWith('/mail/buzones/bulk', { text: SHEET });
    expect(within(row('otro@desconocido.com')).getByText('No creado')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('1 buzón creado, 1 no creado');
    expect(onCreated).toHaveBeenCalledTimes(1);
  });

  it('S1: reads an uploaded CSV as the text to review', async () => {
    render(<BulkMailboxLoad onClose={vi.fn()} onCreated={vi.fn()} />);
    const csv = 'Mail,PW,Cuenta\nventas@example.com,clave-uno,ventas\n';
    const file = new File([csv], 'buzones.csv', { type: 'text/csv' });

    fireEvent.change(screen.getByLabelText('Subir CSV'), { target: { files: [file] } });

    await waitFor(() => expect(screen.getByLabelText(/Pegá las filas/)).toHaveValue(csv));
  });

  it('shows the error of a sheet without the required columns', async () => {
    api.post.mockRejectedValueOnce({ response: { data: { error: { message: 'Falta la columna PW en el encabezado' } } } });
    render(<BulkMailboxLoad onClose={vi.fn()} onCreated={vi.fn()} />);

    fireEvent.change(screen.getByLabelText(/Pegá las filas/), { target: { value: 'Cuenta\tMail\nx\tx@example.com' } });
    fireEvent.click(screen.getByRole('button', { name: 'Revisar' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Falta la columna PW en el encabezado');
  });

  it('labels every column header', async () => {
    api.post.mockResolvedValueOnce({ data: PREVIEW });
    render(<BulkMailboxLoad onClose={vi.fn()} onCreated={vi.fn()} />);
    fireEvent.change(screen.getByLabelText(/Pegá las filas/), { target: { value: SHEET } });
    fireEvent.click(screen.getByRole('button', { name: 'Revisar' }));
    await screen.findByText('ventas@example.com');
    for (const name of ['Fila', 'Dirección', 'Nombre', 'Resultado']) {
      expect(screen.getByRole('columnheader', { name })).toBeInTheDocument();
    }
  });
});
