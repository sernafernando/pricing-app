/** What arrived while the live stream was down (a deploy) shows up as soon as it opens again, with no new event. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

vi.mock('../services/api', () => ({
  default: { get: vi.fn() },
  ticketsAPI: { badgeCount: vi.fn() },
}));
const abiertos = new Set();
const sse = {
  isDegraded: () => false,
  subscribe: () => () => {},
  subscribeOpen: (fn) => {
    abiertos.add(fn);
    return () => abiertos.delete(fn);
  },
};
vi.mock('../contexts/SSEContext', () => ({ SSEProvider: ({ children }) => children, useSSE: () => sse }));
vi.mock('./Sidebar', () => ({ default: () => null }));
vi.mock('./TopBar', () => ({ default: () => null }));

import api, { ticketsAPI } from '../services/api';
import AppLayout from './AppLayout';
import NotificationBell from './NotificationBell';
import TicketBadge from './TicketBadge';

const pedidos = (url) => api.get.mock.calls.filter(([u]) => u === url).length;

beforeEach(() => {
  vi.clearAllMocks();
  abiertos.clear();
  api.get.mockResolvedValue({ data: [] });
  ticketsAPI.badgeCount.mockResolvedValue({ data: {} });
});

describe('the stream opens again', () => {
  it.each([
    ['the bell', NotificationBell, () => pedidos('/notificaciones/stats')],
    ['the banners of alerts', AppLayout, () => pedidos('/alertas/activas')],
    ['the banners of purchases', AppLayout, () => pedidos('/notificaciones')],
    ['the count of tickets', TicketBadge, () => ticketsAPI.badgeCount.mock.calls.length],
  ])('%s asks for what it missed', async (_, Componente, veces) => {
    render(<MemoryRouter><Componente /></MemoryRouter>);
    await waitFor(() => expect(veces()).toBeGreaterThan(0));
    await act(async () => {});
    const antes = veces();
    await act(async () => abiertos.forEach((fn) => fn()));
    expect(veces()).toBe(antes + 1);
  });
});
