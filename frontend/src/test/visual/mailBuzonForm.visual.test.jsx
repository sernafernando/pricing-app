/**
 * Admin → Mail, "Nuevo buzón": typing in every field must stay cheap. The owner's Brave hung and closed as soon as he
 * started typing in the new-mailbox form (prod, 14/12). Real Chromium, real Admin page, invented data.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { Profiler } from 'react';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import api from '../../services/api';
import Admin from '../../pages/Admin';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, tieneAlgunPermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

vi.mock('../../services/api', async (importOriginal) => ({
  ...(await importOriginal()),
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));

const TEXTO = 'ventas@example.com';

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation((url) => Promise.resolve({ data: url === '/tipo-cambio/actual' ? null : [] }));
});

describe('Admin → Mail, new mailbox form', () => {
  it('typing in every field renders once per keystroke and calls no endpoint', async () => {
    let commits = 0;
    await render(
      <MemoryRouter>
        <Profiler id="admin" onRender={() => (commits += 1)}>
          <Admin />
        </Profiler>
      </MemoryRouter>,
    );
    await userEvent.click(page.getByRole('button', { name: /^Mail$/ }));
    await userEvent.click(page.getByRole('button', { name: /Nuevo buzón/ }));
    const llamadas = api.get.mock.calls.length + api.post.mock.calls.length;

    const campos = ['Dirección', 'Nombre', 'Servidor IMAP', 'Servidor SMTP', 'Usuario', 'Contraseña'];
    for (const campo of campos) {
      const antes = commits;
      const inicio = performance.now();
      await userEvent.type(page.getByLabelText(campo), TEXTO);
      const ms = performance.now() - inicio;
      // One commit per keystroke (plus a little slack for focus), never a loop.
      expect(commits - antes, campo).toBeLessThanOrEqual(TEXTO.length + 2);
      expect(ms, campo).toBeLessThan(5000);
      await expect.element(page.getByLabelText(campo)).toHaveValue(TEXTO);
    }
    expect(api.get.mock.calls.length + api.post.mock.calls.length).toBe(llamadas);
    // No password input for the browser's password manager, yet the typed password is never readable on screen.
    const clave = page.getByLabelText('Contraseña').element();
    expect(clave.closest('form').querySelector('input[type="password"]')).toBeNull();
    expect(getComputedStyle(clave).webkitTextSecurity).toBe('disc');
  });
});
