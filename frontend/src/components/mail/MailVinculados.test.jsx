/** The "Mails" section of the fichas: only with mail.ver, the linked mail of my mailboxes, each opening in CRM → Mail. */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import MailVinculados from './MailVinculados';
import api from '../../services/api';

vi.mock('../../services/api', () => ({ default: { get: vi.fn() } }));
const perms = vi.hoisted(() => ({ granted: [] }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => perms.granted.includes(code) }),
}));

const ficha = (filtro) => render(<MailVinculados filtro={filtro} />, { wrapper: MemoryRouter });

beforeEach(() => {
  vi.clearAllMocks();
  perms.granted = ['mail.ver'];
  api.get.mockResolvedValue({
    data: { total: 1, mensajes: [{ id: 5, entrante: true, asunto: 'Pedido', contraparte: 'a@cliente.example', fecha: null }] },
  });
});

describe('MailVinculados', () => {
  it('lists the customer mail linking to the inbox', async () => {
    ficha({ cliente_cust_id: 100 });
    const link = await screen.findByRole('link', { name: /Pedido/ });
    expect(link).toHaveAttribute('href', '/mail?mensaje=5');
    expect(api.get).toHaveBeenCalledWith('/mail/mensajes', { params: { cliente_cust_id: 100, limit: 20 } });
  });

  it('asks for a supplier with its own filter', async () => {
    ficha({ proveedor_id: 7 });
    await waitFor(() =>
      expect(api.get).toHaveBeenCalledWith('/mail/mensajes', { params: { proveedor_id: 7, limit: 20 } }),
    );
  });

  it('shows nothing and asks nothing without mail.ver', () => {
    perms.granted = [];
    ficha({ cliente_cust_id: 100 });
    expect(screen.queryByRole('region', { name: 'Mails' })).not.toBeInTheDocument();
    expect(api.get).not.toHaveBeenCalled();
  });
});
