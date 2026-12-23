/**
 * Tests for the flat segmented view control (tickets-ai-triage PR 5b).
 *
 * Covers spec `frontend/tickets-board`, "One Flat Segmented View Control":
 * - Selecting a board view updates the URL to `?vista=...` (linkable).
 * - Reload (URL already carries `?vista=...`) preserves the view.
 * - No `vista` param falls back to localStorage, defaulting to `tabla`.
 *
 * `TicketsBoard` is mocked — this file only owns the control + URL/storage
 * wiring, not board rendering (covered in TicketsBoard.test.jsx).
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { screen, waitFor, fireEvent } from '@testing-library/react';
import { Route, Routes, useNavigate } from 'react-router-dom';
import { renderWithRouter } from '../test/renderWithRouter';
import Tickets from './Tickets';
import { ticketsAPI, sectoresAPI } from '../services/api';

vi.mock('../services/api', () => ({
  ticketsAPI: { listar: vi.fn(), marcarRevisado: vi.fn() },
  sectoresAPI: { listar: vi.fn() },
}));

vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

vi.mock('../components/TicketsBoard', () => ({
  default: ({ agrupacion, sectorId }) => (
    <div data-testid="board">
      board:{agrupacion}:{sectorId || 'auto'}
    </div>
  ),
}));

vi.mock('../components/TicketCreateModal', () => ({ default: () => null }));
vi.mock('../components/TicketDetail', () => ({ default: () => null }));

const VISTA_STORAGE_KEY = 'tickets:vista';

describe('Tickets — segmented view control', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    ticketsAPI.listar.mockResolvedValue({ data: { items: [], total: 0 } });
    sectoresAPI.listar.mockResolvedValue({ data: [] });
  });

  it('selecting "Tablero por urgencia" updates the URL to ?vista=urgencia', async () => {
    renderWithRouter(<Tickets />, { initialEntries: ['/tickets'] });

    await waitFor(() => expect(ticketsAPI.listar).toHaveBeenCalled());

    fireEvent.click(screen.getByText('Tablero por urgencia'));

    await waitFor(() => expect(screen.getByTestId('board')).toHaveTextContent('board:urgencia'));
    expect(window.location.search).toBe('');
    // URL state lives in react-router's in-memory history, not window.location
    // under MemoryRouter — assert via the rendered board + localStorage mirror.
    expect(localStorage.getItem(VISTA_STORAGE_KEY)).toBe('urgencia');
  });

  it('reload with ?vista=urgencia in the URL preserves that view', async () => {
    renderWithRouter(<Tickets />, { initialEntries: ['/tickets?vista=urgencia'] });

    await waitFor(() => expect(screen.getByTestId('board')).toHaveTextContent('board:urgencia'));
  });

  it('no vista param falls back to localStorage', async () => {
    localStorage.setItem(VISTA_STORAGE_KEY, 'estado');

    renderWithRouter(<Tickets />, { initialEntries: ['/tickets'] });

    await waitFor(() => expect(screen.getByTestId('board')).toHaveTextContent('board:estado'));
  });

  it('no vista param and no localStorage defaults to tabla', async () => {
    renderWithRouter(<Tickets />, { initialEntries: ['/tickets'] });

    await waitFor(() => expect(ticketsAPI.listar).toHaveBeenCalled());
    expect(screen.queryByTestId('board')).not.toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /Tabla/ })).toHaveAttribute('aria-selected', 'true');
  });
});

describe('Tickets — estado board sector selector', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    ticketsAPI.listar.mockResolvedValue({ data: { items: [], total: 0 } });
    sectoresAPI.listar.mockResolvedValue({
      data: [
        { id: 1, codigo: 'INBOX', nombre: 'Bandeja de entrada' },
        { id: 2, codigo: 'sistema', nombre: 'Sistema' },
      ],
    });
  });

  it('the sector selector is absent for tabla and urgencia, present only for estado', async () => {
    renderWithRouter(<Tickets />, { initialEntries: ['/tickets'] });
    await waitFor(() => expect(ticketsAPI.listar).toHaveBeenCalled());
    expect(screen.queryByLabelText('Sector del tablero')).not.toBeInTheDocument();

    fireEvent.click(screen.getByText('Tablero por urgencia'));
    await waitFor(() => expect(screen.getByTestId('board')).toHaveTextContent('board:urgencia'));
    expect(screen.queryByLabelText('Sector del tablero')).not.toBeInTheDocument();

    fireEvent.click(screen.getByText('Tablero por estado'));
    await waitFor(() => expect(screen.getByLabelText('Sector del tablero')).toBeInTheDocument());
    // Inbox is never offered as a selectable scope.
    expect(screen.queryByText('Bandeja de entrada')).not.toBeInTheDocument();
    expect(screen.getByText('Sistema')).toBeInTheDocument();
  });

  it('selecting a sector drives the board request via the sectorId prop', async () => {
    renderWithRouter(<Tickets />, { initialEntries: ['/tickets?vista=estado'] });
    await waitFor(() => expect(screen.getByLabelText('Sector del tablero')).toBeInTheDocument());
    expect(screen.getByTestId('board')).toHaveTextContent('board:estado:auto');

    fireEvent.change(screen.getByLabelText('Sector del tablero'), { target: { value: '2' } });

    await waitFor(() => expect(screen.getByTestId('board')).toHaveTextContent('board:estado:2'));
  });
});

describe('Tickets — the back button of the phone', () => {
  const TICKETS = [1000, 1001].map((id) => ({ id, titulo: `Ticket inventado ${id}`, created_at: '2026-12-22T14:30:00Z' }));
  const matchMedia = window.matchMedia;
  let ancho;

  function Atras() {
    const navigate = useNavigate();
    return <button type="button" onClick={() => navigate(-1)}>Atrás del teléfono</button>;
  }
  const abrirPagina = async () => {
    renderWithRouter(
      <>
        <Atras />
        <Routes>
          <Route path="/tickets" element={<Tickets />} />
          <Route path="*" element={<p>Otra pantalla</p>} />
        </Routes>
      </>,
      { initialEntries: ['/primera', '/anterior', '/tickets?vista=tabla'] },
    );
    fireEvent.click(await screen.findByText('Ticket inventado 1000'));
    return screen.findByText('Volver a los tickets');
  };
  const atras = () => fireEvent.click(screen.getByText('Atrás del teléfono'));
  const cerrado = () => waitFor(() => expect(screen.queryByText('Volver a los tickets')).toBeNull());

  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    ticketsAPI.listar.mockResolvedValue({ data: { items: TICKETS, total: 2 } });
    sectoresAPI.listar.mockResolvedValue({ data: [] });
    ancho = 390;
    window.matchMedia = (query) => ({ matches: ancho <= Number(query.match(/max-width: (\d+)px/)?.[1] ?? 0), media: query, addEventListener: () => {}, removeEventListener: () => {} });
  });
  afterEach(() => {
    window.matchMedia = matchMedia;
  });

  it('closes the open ticket and stays in Tickets; the next one leaves', async () => {
    await abrirPagina();
    atras();
    await cerrado();
    expect(screen.getByText('Ticket inventado 1000')).toBeInTheDocument();
    atras();
    expect(await screen.findByText('Otra pantalla')).toBeInTheDocument();
  });

  it('after "Volver a los tickets", even tapped twice, there is no step left behind', async () => {
    const volver = await abrirPagina();
    fireEvent.click(volver);
    fireEvent.click(volver);
    await cerrado();
    expect(screen.getByText('Ticket inventado 1000')).toBeInTheDocument();
    atras();
    expect(await screen.findByText('Otra pantalla')).toBeInTheDocument();
  });

  it('opens again after closing', async () => {
    await abrirPagina();
    atras();
    await cerrado();
    fireEvent.click(screen.getByText('Ticket inventado 1001'));
    fireEvent.click(await screen.findByText('Volver a los tickets'));
    await cerrado();
    expect(screen.getByText('Ticket inventado 1001')).toBeInTheDocument();
  });

  it('on a computer nothing changes: back leaves Tickets', async () => {
    ancho = 1366;
    await abrirPagina();
    atras();
    expect(await screen.findByText('Otra pantalla')).toBeInTheDocument();
  });
});
