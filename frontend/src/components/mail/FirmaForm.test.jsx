/** Mail signatures: the form loads a signature, refills it from the template with the given data (S9, the phone is
 * optional, S8) and saves it to the same URL. */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import FirmaForm from './FirmaForm';
import api from '../../services/api';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));

const LOGO = 'https://example.com/logo.png';
const GUARDADA = {
  logo_url: LOGO,
  contenido: '<p><strong>Ana</strong></p>',
  cargo: 'Ventas',
  telefono: null,
  html: '<table></table>',
  guardada: true,
};

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockResolvedValue({ data: GUARDADA });
  api.put.mockResolvedValue({ data: GUARDADA });
});

const formulario = (props = {}) =>
  render(<FirmaForm url="/mail/firmas/mia" datos={{ nombre: 'Ana', email: 'ana@example.com' }} {...props} />);

describe('FirmaForm', () => {
  it('loads the signature and saves it back to the same URL', async () => {
    const onGuardada = vi.fn();
    formulario({ onGuardada });
    expect(await screen.findByLabelText('Cargo')).toHaveValue('Ventas');
    expect(api.get).toHaveBeenCalledWith('/mail/firmas/mia');
    expect(screen.getByLabelText('Logo (https)')).toHaveValue(LOGO);
    expect(screen.getByAltText('Logo de la firma')).toHaveAttribute('src', LOGO);
    fireEvent.change(screen.getByLabelText('Teléfono (opcional)'), { target: { value: '+54 11 1234' } });
    fireEvent.click(screen.getByRole('button', { name: 'Guardar firma' }));
    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/mail/firmas/mia', {
        logo_url: LOGO,
        contenido: '<p><strong>Ana</strong></p>',
        cargo: 'Ventas',
        telefono: '+54 11 1234',
      }),
    );
    expect(await screen.findByRole('status')).toHaveTextContent('Firma guardada');
    expect(onGuardada).toHaveBeenCalled();
  });

  it('refills the text from the template with the name, mail, title and phone', async () => {
    api.post.mockResolvedValue({ data: { logo_url: LOGO, contenido: '<p><strong>Ana</strong></p><p>Compras</p>' } });
    formulario();
    fireEvent.change(await screen.findByLabelText('Cargo'), { target: { value: 'Compras' } });
    fireEvent.click(screen.getByRole('button', { name: /Rellenar con los datos/ }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/mail/firmas/plantilla', {
        nombre: 'Ana',
        email: 'ana@example.com',
        cargo: 'Compras',
        telefono: '',
      }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Guardar firma' }));
    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith(
        '/mail/firmas/mia',
        expect.objectContaining({ contenido: '<p><strong>Ana</strong></p><p>Compras</p>', cargo: 'Compras' }),
      ),
    );
  });

  it('refuses a logo that is not https before asking the server', async () => {
    formulario();
    fireEvent.change(await screen.findByLabelText('Logo (https)'), { target: { value: 'http://example.com/a.png' } });
    fireEvent.click(screen.getByRole('button', { name: 'Guardar firma' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('El logo tiene que ser una dirección https');
    expect(api.put).not.toHaveBeenCalled();
  });

  it('an empty logo saves a signature without one', async () => {
    formulario();
    fireEvent.change(await screen.findByLabelText('Logo (https)'), { target: { value: '' } });
    expect(screen.queryByAltText('Logo de la firma')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Guardar firma' }));
    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/mail/firmas/mia', expect.objectContaining({ logo_url: null })),
    );
  });
  it('a failed "Rellenar con los datos" says so, not that the signature was not saved', async () => {
    api.post.mockRejectedValue(new Error('network'));
    render(<FirmaForm url="/mail/firmas/mia" datos={{ nombre: 'Ana', email: 'ana@example.com' }} onGuardada={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: /Rellenar con los datos/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo armar la firma con los datos');
  });
});
