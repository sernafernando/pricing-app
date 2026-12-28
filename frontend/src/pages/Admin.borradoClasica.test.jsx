/** Admin opened from "Ver borrados": the Borrado Clásica tab on that product's deletions. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import Admin from './Admin';
import api from '../services/api';

vi.mock('../components/clasicaAutoDelete/ClasicaAutoDeletePanel', () => ({
  default: ({ initialSearch }) => <div data-testid="borrados">{`[${initialSearch}]`}</div>,
}));

beforeEach(() => {
  api.get.mockResolvedValue({ data: { compra: 1000, venta: 1010, fecha: '2026-12-28' } });
});
afterEach(() => window.history.replaceState(null, '', '/'));

describe('Admin, link to the deleted Clásica prices', () => {
  it('opens the tab with the search of the link', async () => {
    window.history.replaceState(null, '', '/admin?tab=borrado-clasica&buscar=COD%201%2F2');
    render(<Admin />);
    expect(await screen.findByTestId('borrados')).toHaveTextContent('[COD 1/2]');
  });

  it.each(['/admin', '/admin?tab=otra'])('starts on General at %s', async (url) => {
    window.history.replaceState(null, '', url);
    render(<Admin />);
    expect(await screen.findByText('Limpieza Masiva de Precios')).toBeInTheDocument();
    expect(screen.queryByTestId('borrados')).not.toBeInTheDocument();
  });
});
