/**
 * The top bar's calendar icon (owner: "hay que hacer un ícono de calendario que anuncie ahí los eventos nuevos y
 * cuantos eventos tenés para el día"): today's own events as a count, a mark for invitations received since the
 * panel was last opened, a panel with both lists and a link to the Calendario page. Hidden without
 * odoo.calendario_tareas; when Odoo fails it shows no badge and no error.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
let permitido = true;
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => permitido }) }));

import api from '../services/api';
import CalendarBadge from './CalendarBadge';

const VISITA = { id: 7, nombre: 'Visita cliente', inicio: '2026-12-02T13:00:00Z', fin: '2026-12-02T14:00:00Z', todo_el_dia: false };
const COMPRAS = { id: 8, nombre: 'Reunión de compras', inicio: '2026-12-04T13:00:00Z', fin: '2026-12-04T14:00:00Z', todo_el_dia: false };
const RESUMEN = { hoy: 1, nuevos: 1, eventos_hoy: [VISITA], eventos_nuevos: [COMPRAS] };

const renderBadge = () =>
  render(
    <MemoryRouter>
      <CalendarBadge />
    </MemoryRouter>,
  );

describe('CalendarBadge', () => {
  beforeEach(() => {
    permitido = true;
    vi.mocked(api.get).mockReset().mockResolvedValue({ data: RESUMEN });
    vi.mocked(api.post).mockReset().mockResolvedValue({ data: {} });
  });

  it('shows how many events I have today and marks the new invitations', async () => {
    renderBadge();
    const boton = await screen.findByRole('button', { name: '1 evento hoy, 1 invitación nueva' });
    expect(boton).toHaveTextContent('1');
    expect(screen.getByTestId('calendario-nuevos')).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/odoo/calendario/resumen');
  });

  it('opens a panel with today and the new ones, links to each event and to the calendar, and marks them seen', async () => {
    renderBadge();
    fireEvent.click(await screen.findByRole('button', { name: /evento hoy/ }));

    expect(screen.getByText('Hoy')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Visita cliente/ })).toHaveAttribute('href', '/calendario?evento=7');
    expect(screen.getByText('Invitaciones nuevas')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Reunión de compras/ })).toHaveAttribute('href', '/calendario?evento=8');
    expect(screen.getByRole('link', { name: 'Abrir el calendario' })).toHaveAttribute('href', '/calendario');
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/odoo/calendario/resumen/visto'));
    expect(screen.queryByTestId('calendario-nuevos')).not.toBeInTheDocument();
  });

  it('with nothing new, opening it does not mark anything', async () => {
    vi.mocked(api.get).mockResolvedValue({ data: { hoy: 0, nuevos: 0, eventos_hoy: [], eventos_nuevos: [] } });
    renderBadge();
    const boton = await screen.findByRole('button', { name: 'Sin eventos hoy' });
    expect(boton).not.toHaveTextContent('0');
    fireEvent.click(boton);
    expect(screen.getByText('No tenés eventos hoy.')).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('is hidden without the calendar permission and never calls the API', () => {
    permitido = false;
    const { container } = renderBadge();
    expect(container).toBeEmptyDOMElement();
    expect(api.get).not.toHaveBeenCalled();
  });

  it('when Odoo fails it shows the icon with no badge and no error', async () => {
    vi.mocked(api.get).mockRejectedValue({ response: { status: 503, data: { detail: 'Odoo no responde, probá en un rato.' } } });
    renderBadge();
    const boton = await screen.findByRole('button', { name: 'Calendario' });
    expect(boton).not.toHaveTextContent(/\d/);
    expect(screen.queryByTestId('calendario-nuevos')).not.toBeInTheDocument();
    expect(screen.queryByText(/Odoo no responde/)).not.toBeInTheDocument();
  });
});
