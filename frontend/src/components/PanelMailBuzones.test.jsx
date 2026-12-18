/**
 * Admin → Mail: the owner's mailbox list, create (password write-only), edit (password left blank keeps the stored
 * one), connection test and assignments to users and roles. Invented data.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react';
import PanelMailBuzones from './PanelMailBuzones';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));

const BUZON = {
  id: 7,
  direccion: 'ventas@example.com',
  nombre: 'Ventas',
  imap_host: 'imap.example.com',
  imap_puerto: 993,
  smtp_host: 'smtp.example.com',
  smtp_puerto: 465,
  usuario: 'ventas@example.com',
  carpeta_enviados: null,
  activo: true,
  ultimo_error: null,
  tiene_password: true,
  usuario_ids: [1],
  rol_ids: [],
};

const USUARIOS = [
  { id: 1, nombre: 'Ana Ejemplo', activo: true },
  { id: 2, nombre: 'Beto Ejemplo', activo: true },
];
const ROLES = [{ id: 5, nombre: 'Ventas' }];

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation((url) =>
    Promise.resolve({ data: { '/mail/buzones': [BUZON], '/usuarios': USUARIOS, '/roles': ROLES }[url] }),
  );
});

const campo = (nombre) => screen.getByLabelText(nombre);

describe('PanelMailBuzones', () => {
  it('lists each mailbox with who sees it, never a password', async () => {
    render(<PanelMailBuzones />);
    const fila = await screen.findByRole('row', { name: /ventas@example.com/ });
    expect(within(fila).getByText('Ana Ejemplo')).toBeInTheDocument();
    expect(within(fila).getByText('Contraseña cargada')).toBeInTheDocument();
  });

  it('still lists the mailboxes when the user or role list is forbidden', async () => {
    api.get.mockImplementation((url) =>
      url === '/mail/buzones' ? Promise.resolve({ data: [BUZON] }) : Promise.reject({ response: { status: 403 } }),
    );
    render(<PanelMailBuzones />);
    const fila = await screen.findByRole('row', { name: /ventas@example.com/ });
    expect(within(fila).getByText('#1')).toBeInTheDocument();
  });

  it('is not a sign-in form for the browser: no password field, autofill off, the password still masked', async () => {
    // The owner's Brave hung and closed on typing in this form (14/12): its password manager took the mailbox's
    // address + user + new password for a sign-up. Chromium ignores autocomplete=off on a password input, so there is
    // none: the mailbox password is a text input masked by CSS.
    render(<PanelMailBuzones />);
    fireEvent.click(await screen.findByRole('button', { name: /Nuevo buzón/ }));
    const form = campo('Contraseña').closest('form');
    expect(form).toHaveAttribute('autocomplete', 'off');
    expect(form.querySelector('input[type="password"]')).toBeNull();
    for (const input of form.querySelectorAll('input')) {
      expect(input).toHaveAttribute('autocomplete', 'off');
      expect(input).toHaveAttribute('data-1p-ignore');
      expect(input).toHaveAttribute('data-lpignore', 'true');
      expect(input).toHaveAttribute('data-bwignore');
    }
    expect(campo('Contraseña')).toHaveAttribute('type', 'text');
    expect(campo('Contraseña').className).toMatch(/secreto/);
  });

  it('creates a mailbox with its password', async () => {
    api.post.mockResolvedValue({ data: { ...BUZON, id: 8, direccion: 'compras@example.com' } });
    render(<PanelMailBuzones />);
    fireEvent.click(await screen.findByRole('button', { name: /Nuevo buzón/ }));
    fireEvent.change(campo('Dirección'), { target: { value: 'compras@example.com' } });
    fireEvent.change(campo('Nombre'), { target: { value: 'Compras' } });
    fireEvent.change(campo('Servidor IMAP'), { target: { value: 'imap.example.com' } });
    fireEvent.change(campo('Servidor SMTP'), { target: { value: 'smtp.example.com' } });
    fireEvent.change(campo('Usuario'), { target: { value: 'compras@example.com' } });
    fireEvent.change(campo('Contraseña'), { target: { value: 'clave-inventada' } });
    fireEvent.click(screen.getByRole('button', { name: /Guardar/ }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/mail/buzones', {
        direccion: 'compras@example.com',
        nombre: 'Compras',
        imap_host: 'imap.example.com',
        imap_puerto: 993,
        smtp_host: 'smtp.example.com',
        smtp_puerto: 465,
        usuario: 'compras@example.com',
        password: 'clave-inventada',
      }),
    );
  });

  describe('domains (handoffs/mail-dominios-servidor-tarea.md)', () => {
    const DOMINIO = {
      id: 3,
      dominio: 'example.com',
      imap_host: 'imap.dominio.com',
      imap_puerto: 993,
      smtp_host: 'smtp.dominio.com',
      smtp_puerto: 587,
      usuario_es_direccion: true,
      buzones: 1,
    };
    const conDominios = (dominios) =>
      api.get.mockImplementation((url) =>
        Promise.resolve({
          data: { '/mail/buzones': [BUZON], '/usuarios': USUARIOS, '/roles': ROLES, '/mail/dominios': dominios }[url],
        }),
      );

    it('typing an address of a loaded domain fills its servers, and the user follows the address', async () => {
      conDominios([DOMINIO]);
      render(<PanelMailBuzones />);
      fireEvent.click(await screen.findByRole('button', { name: /Nuevo buzón/ }));
      await waitFor(() => expect(api.get).toHaveBeenCalledWith('/mail/dominios'));
      fireEvent.change(campo('Dirección'), { target: { value: 'compras@Example.com' } });
      expect(campo('Servidor IMAP')).toHaveValue('imap.dominio.com');
      expect(campo('Servidor SMTP')).toHaveValue('smtp.dominio.com');
      expect(campo('Puerto SMTP')).toHaveValue('587');
      expect(campo('Usuario')).toHaveValue('compras@Example.com');
      expect(campo('Dominio')).toHaveValue('3');
      fireEvent.change(campo('Dirección'), { target: { value: 'compras2@Example.com' } });
      expect(campo('Usuario')).toHaveValue('compras2@Example.com');
    });

    it('a user typed by hand stays, and every filled field can still be changed', async () => {
      conDominios([DOMINIO]);
      render(<PanelMailBuzones />);
      fireEvent.click(await screen.findByRole('button', { name: /Nuevo buzón/ }));
      await waitFor(() => expect(api.get).toHaveBeenCalledWith('/mail/dominios'));
      fireEvent.change(campo('Usuario'), { target: { value: 'login-propio' } });
      fireEvent.change(campo('Dirección'), { target: { value: 'compras@example.com' } });
      expect(campo('Usuario')).toHaveValue('login-propio');
      fireEvent.change(campo('Servidor SMTP'), { target: { value: 'otro.smtp.com' } });
      expect(campo('Servidor SMTP')).toHaveValue('otro.smtp.com');
    });

    it('picking the domain fills its servers and completes the address', async () => {
      conDominios([{ ...DOMINIO, usuario_es_direccion: false }]);
      render(<PanelMailBuzones />);
      fireEvent.click(await screen.findByRole('button', { name: /Nuevo buzón/ }));
      fireEvent.change(campo('Dirección'), { target: { value: 'compras' } });
      fireEvent.change(await screen.findByRole('combobox', { name: 'Dominio' }), { target: { value: '3' } });
      expect(campo('Dirección')).toHaveValue('compras@example.com');
      expect(campo('Servidor IMAP')).toHaveValue('imap.dominio.com');
      expect(campo('Usuario')).toHaveValue(''); // the domain's mailboxes log in with another user
    });

    it('a server typed by hand survives the address leaving its domain and coming back', async () => {
      conDominios([DOMINIO]);
      render(<PanelMailBuzones />);
      fireEvent.click(await screen.findByRole('button', { name: /Nuevo buzón/ }));
      await waitFor(() => expect(api.get).toHaveBeenCalledWith('/mail/dominios'));
      fireEvent.change(campo('Dirección'), { target: { value: 'compras@example.com' } });
      fireEvent.change(campo('Servidor SMTP'), { target: { value: 'smtp.propio.com' } });
      fireEvent.change(campo('Dirección'), { target: { value: 'compras@otro.com' } });
      fireEvent.change(campo('Dirección'), { target: { value: 'compras@example.com' } });
      expect(campo('Servidor SMTP')).toHaveValue('smtp.propio.com');
      expect(campo('Servidor IMAP')).toHaveValue('imap.dominio.com'); // the untouched one is still the domain's
    });

    it('a user copied from the address is cleared when the address moves to an unknown domain', async () => {
      conDominios([DOMINIO]);
      render(<PanelMailBuzones />);
      fireEvent.click(await screen.findByRole('button', { name: /Nuevo buzón/ }));
      await waitFor(() => expect(api.get).toHaveBeenCalledWith('/mail/dominios'));
      fireEvent.change(campo('Dirección'), { target: { value: 'compras@example.com' } });
      expect(campo('Usuario')).toHaveValue('compras@example.com');
      fireEvent.change(campo('Dirección'), { target: { value: 'compras@otro.com' } });
      expect(campo('Usuario')).toHaveValue('');
      fireEvent.change(campo('Dirección'), { target: { value: 'ventas@example.com' } });
      expect(campo('Usuario')).toHaveValue('ventas@example.com'); // back on the domain, it follows again
    });

    it('an address of no loaded domain leaves the fields as typed', async () => {
      conDominios([DOMINIO]);
      render(<PanelMailBuzones />);
      fireEvent.click(await screen.findByRole('button', { name: /Nuevo buzón/ }));
      await waitFor(() => expect(api.get).toHaveBeenCalledWith('/mail/dominios'));
      fireEvent.change(campo('Servidor IMAP'), { target: { value: 'imap.propio.com' } });
      fireEvent.change(campo('Dirección'), { target: { value: 'ana@otro.com' } });
      expect(campo('Servidor IMAP')).toHaveValue('imap.propio.com');
      expect(campo('Dominio')).toHaveValue('');
    });
  });

  it('edits without sending a password when it is left blank', async () => {
    api.put.mockResolvedValue({ data: { ...BUZON, nombre: 'Ventas web' } });
    render(<PanelMailBuzones />);
    fireEvent.click(await screen.findByRole('button', { name: 'Editar ventas@example.com' }));
    expect(campo('Contraseña')).toHaveValue('');
    fireEvent.change(campo('Nombre'), { target: { value: 'Ventas web' } });
    fireEvent.click(screen.getByRole('button', { name: /Guardar/ }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/mail/buzones/7', { nombre: 'Ventas web' }));
  });

  it('tests the connection and shows the result', async () => {
    api.post.mockResolvedValue({
      data: { imap_ok: true, smtp_ok: false, carpeta_enviados: 'INBOX.Sent', error: 'SMTP: authentication failed' },
    });
    render(<PanelMailBuzones />);
    fireEvent.click(await screen.findByRole('button', { name: 'Probar ventas@example.com' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/mail/buzones/7/probar'));
    expect(await screen.findByRole('alert')).toHaveTextContent('SMTP: authentication failed');
  });

  it('shows the message the API sends in its error envelope', async () => {
    api.put.mockRejectedValue({
      response: { status: 422, data: { error: { code: 'X', message: 'Si cambiás host, puerto o usuario, volvé a cargar la contraseña' } } },
    });
    render(<PanelMailBuzones />);
    fireEvent.click(await screen.findByRole('button', { name: 'Editar ventas@example.com' }));
    fireEvent.change(campo('Servidor IMAP'), { target: { value: 'imap.otro.example' } });
    fireEvent.click(screen.getByRole('button', { name: /Guardar/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('volvé a cargar la contraseña');
  });

  it('saves who sees the mailbox', async () => {
    api.put.mockResolvedValue({ data: { ...BUZON, usuario_ids: [1, 2], rol_ids: [5] } });
    render(<PanelMailBuzones />);
    fireEvent.click(await screen.findByRole('button', { name: 'Asignar ventas@example.com' }));
    // A side panel that names the mailbox (the old box above the table did not say which one).
    const panel = screen.getByRole('complementary', { name: 'Quién ve ventas@example.com' });
    expect(within(panel).getByLabelText('Ana Ejemplo')).toBeChecked();
    fireEvent.click(screen.getByLabelText('Beto Ejemplo'));
    fireEvent.click(screen.getByLabelText('Rol Ventas'));
    fireEvent.click(screen.getByRole('button', { name: /Guardar asignaciones/ }));
    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/mail/buzones/7/asignaciones', { usuario_ids: [1, 2], rol_ids: [5] }),
    );
    await waitFor(() => expect(screen.queryByRole('complementary')).not.toBeInTheDocument());
    const fila = screen.getByRole('row', { name: /ventas@example.com/ });
    expect(within(fila).getByText('Beto Ejemplo')).toBeInTheDocument();
    expect(within(fila).getByText('Rol Ventas')).toBeInTheDocument();
  });

  it('keeps the actions cell a table cell, with the buttons in a box inside it', async () => {
    // Owner 15/12: the table broke because the actions td itself was display:flex.
    render(<PanelMailBuzones />);
    const editar = await screen.findByRole('button', { name: 'Editar ventas@example.com' });
    const celda = editar.closest('td');
    expect(editar.parentElement).not.toBe(celda);
    expect(celda.children).toHaveLength(1);
  });
});

describe('PanelMailBuzones — Cargar varios (mail bulk mailbox load)', () => {
  it('opens the bulk load and reloads the list once its mailboxes are created', async () => {
    api.post.mockImplementation((url) =>
      Promise.resolve({
        data:
          url === '/mail/buzones/bulk/preview'
            ? { ready: 1, rows: [{ line: 2, address: 'nuevo@example.com', name: 'nuevo', status: 'ready', reason: null }] }
            : { created: 1, rows: [{ line: 2, address: 'nuevo@example.com', name: 'nuevo', status: 'created', reason: null }] },
      }),
    );
    render(<PanelMailBuzones />);
    await screen.findByText('ventas@example.com');
    const listas = api.get.mock.calls.filter(([url]) => url === '/mail/buzones').length;

    fireEvent.click(screen.getByRole('button', { name: /Cargar varios/ }));
    fireEvent.change(screen.getByLabelText(/Pegá las filas/), {
      target: { value: 'Cuenta\tMail\tPW\nnuevo\tnuevo@example.com\tclave\n' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Revisar' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Crear 1 buzón' }));

    await screen.findByText('Creado');
    await waitFor(() =>
      expect(api.get.mock.calls.filter(([url]) => url === '/mail/buzones').length).toBe(listas + 1),
    );
  });
});
