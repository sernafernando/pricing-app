/**
 * Fichaje is an app of its own whose scope is /fichaje: its login must stay inside, and return to the clock-in
 * screen. Someone who came from Pricing (the user menu, or the home redirect) keeps Pricing's login.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import FichajeMobile from './FichajeMobile';
import Login from './Login';

let token = null;
const login = vi.fn();
const getEstadoFichaje = vi.fn();

vi.mock('../store/authStore', () => ({ useAuthStore: (selector) => selector({ token, login }) }));
vi.mock('../services/api', () => ({
  default: {},
  rrhhAPI: { getEstadoFichaje: (...args) => getEstadoFichaje(...args), ficharMobile: vi.fn() },
}));

function Donde() {
  return <div>{`EN ${useLocation().pathname}`}</div>;
}

function abrir(entrada) {
  return render(
    <MemoryRouter initialEntries={[entrada]}>
      <Routes>
        <Route path="/fichaje" element={<FichajeMobile />} />
        <Route path="*" element={<Donde />} />
      </Routes>
    </MemoryRouter>
  );
}

beforeEach(() => {
  token = null;
  login.mockReset().mockResolvedValue({ success: true });
  getEstadoFichaje.mockReset().mockRejectedValue({ response: { status: 404, data: {} } });
});

describe('Fichaje without a session', () => {
  it('asks for the login inside the Fichaje app', async () => {
    abrir('/fichaje');
    expect(await screen.findByText('EN /fichaje/login')).toBeInTheDocument();
  });

  it('asks for the Pricing login when the user came from Pricing', async () => {
    abrir({ pathname: '/fichaje', state: { desdePricing: true } });
    expect(await screen.findByText('EN /login')).toBeInTheDocument();
  });

  it.each([
    ['/fichaje', 'EN /fichaje/login'],
    [{ pathname: '/fichaje', state: { desdePricing: true } }, 'EN /login'],
  ])('"Volver" on an error goes to the login of the app it was opened from (%j)', async (entrada, destino) => {
    token = 'x';
    abrir(entrada);
    await userEvent.click(await screen.findByRole('button', { name: /Volver/ }));
    expect(await screen.findByText(destino)).toBeInTheDocument();
  });
});

describe('Fichaje with a session', () => {
  it('goes to its own login when the session expires while it is open', async () => {
    token = 'x';
    abrir('/fichaje');
    await screen.findByText('No se puede fichar');
    token = null; // what the API client does on a rejected refresh; the clock renders again every second
    expect(await screen.findByText('EN /fichaje/login', {}, { timeout: 3000 })).toBeInTheDocument();
  });

  it('can retry when the status fails, without leaving the window', async () => {
    token = 'x';
    abrir('/fichaje');
    const reintentar = await screen.findByRole('button', { name: /Reintentar/ });
    getEstadoFichaje.mockResolvedValue({ data: { empleado_nombre: 'Ana Prueba', sugerencia: 'entrada', fichadas_hoy: [] } });
    await userEvent.click(reintentar);
    expect(await screen.findByText('Ana Prueba')).toBeInTheDocument();
    expect(screen.queryByText('No se puede fichar')).toBeNull();
  });
});

describe('the Fichaje login', () => {
  it('returns to the clock-in screen, not to the user home page', async () => {
    render(
      <MemoryRouter initialEntries={['/fichaje/login']}>
        <Routes>
          <Route path="/fichaje/login" element={<Login destino="/fichaje" />} />
          <Route path="*" element={<Donde />} />
        </Routes>
      </MemoryRouter>
    );
    await userEvent.type(screen.getByPlaceholderText('usuario o tu@email.com'), 'ana');
    await userEvent.type(screen.getByPlaceholderText('••••••••'), 'secreto');
    await userEvent.click(screen.getByRole('button', { name: 'Iniciar Sesión' }));
    expect(await screen.findByText('EN /fichaje')).toBeInTheDocument();
  });
});
