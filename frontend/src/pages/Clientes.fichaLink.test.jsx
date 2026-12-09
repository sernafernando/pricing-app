/**
 * Clientes deep link (metricas-fuera-ranking-clientes L2: "que todo tenga que ver con todo"): the Métricas por fuera
 * Clientes ranking links a customer to its ficha here, `/clientes?cliente=<cust_id>`, which opens that customer's
 * detail (company 1) on arrival. Invented customer.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import api from '../services/api';
import Clientes from './Clientes';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));

const FICHA = { comp_id: 1, cust_id: 100, cust_name: 'FERRETERIA EJEMPLO SRL' };

function Ubicacion() {
  const { search } = useLocation();
  return <output aria-label="ubicacion">{search}</output>;
}

function abrir(url) {
  render(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route
          path="/clientes"
          element={
            <>
              <Clientes />
              <Ubicacion />
            </>
          }
        />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  api.get.mockReset();
  api.get.mockImplementation((url) => {
    if (url === '/clientes/100?comp_id=1') return Promise.resolve({ data: FICHA });
    if (url.startsWith('/clientes?')) return Promise.resolve({ data: { clientes: [], total: 0, total_pages: 0 } });
    return Promise.resolve({ data: [] });
  });
});

describe('Clientes ficha link', () => {
  it("opens the named customer's ficha and drops the link from the address", async () => {
    abrir('/clientes?cliente=100');
    expect(await screen.findByRole('heading', { name: 'Cliente #100' })).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/clientes/100?comp_id=1');
    // Closing it and reloading does not open it again.
    expect(screen.getByLabelText('ubicacion')).not.toHaveTextContent('cliente=');
  });

  it('a link that is no customer code opens nothing', async () => {
    abrir('/clientes?cliente=abc');
    await screen.findByLabelText('ubicacion');
    expect(api.get).not.toHaveBeenCalledWith(expect.stringMatching(/^\/clientes\/\w+\?comp_id/));
    expect(screen.queryByRole('heading', { name: /Cliente #/ })).toBeNull();
  });
});
