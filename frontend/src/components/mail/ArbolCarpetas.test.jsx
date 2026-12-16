/**
 * The folder tree of my mailboxes (handoffs/mail-todas-las-carpetas-tarea.md S2): every folder the server has, nested
 * by its delimiter, with its unread count; the mailbox shows only when there are several. Invented data.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import ArbolCarpetas from './ArbolCarpetas';

const carpeta = (buzon_id, nombre, extra = {}) => ({
  buzon_id,
  nombre,
  delimitador: '.',
  papelera: false,
  enviados: false,
  no_leidos: 0,
  ...extra,
});
const CARPETAS = [
  carpeta(1, 'INBOX', { no_leidos: 3 }),
  carpeta(1, 'INBOX.Sent', { enviados: true }),
  carpeta(1, 'INBOX.spam', { no_leidos: 2 }),
  carpeta(1, 'INBOX.Trash', { papelera: true }),
];
const BUZONES = [
  { id: 1, direccion: 'ventas@example.com' },
  { id: 2, direccion: 'compras@example.com' },
];

describe('ArbolCarpetas', () => {
  it('lists every folder by its own name with its unread count, and picks one', () => {
    const onElegir = vi.fn();
    render(<ArbolCarpetas carpetas={CARPETAS} buzones={BUZONES.slice(0, 1)} activa={null} onElegir={onElegir} />);
    const arbol = screen.getByRole('group', { name: 'Carpetas del servidor' });
    expect(within(arbol).getAllByRole('button').map((b) => b.getAttribute('aria-label'))).toEqual([
      'INBOX',
      'Sent',
      'spam',
      'Trash',
    ]);
    expect(within(screen.getByRole('button', { name: 'spam' })).getByLabelText('2 sin leer')).toHaveTextContent('2');
    expect(screen.queryByText('ventas@example.com')).toBeNull(); // one mailbox: no heading
    fireEvent.click(screen.getByRole('button', { name: 'spam' }));
    expect(onElegir).toHaveBeenCalledWith(CARPETAS[2]);
  });

  it('nests a folder under its parent and marks the open one', () => {
    render(
      <ArbolCarpetas carpetas={CARPETAS} buzones={BUZONES.slice(0, 1)} activa={{ buzon_id: 1, nombre: 'INBOX.spam' }} onElegir={vi.fn()} />,
    );
    expect(screen.getByRole('button', { name: 'spam' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'spam' }).style.getPropertyValue('--nivel')).toBe('1');
    expect(screen.getByRole('button', { name: 'INBOX' }).style.getPropertyValue('--nivel')).toBe('0');
  });

  it('two subfolders with the same last name are told apart by their whole name', () => {
    render(
      <ArbolCarpetas
        carpetas={[carpeta(1, 'INBOX.A.2025'), carpeta(1, 'INBOX.B.2025')]}
        buzones={BUZONES.slice(0, 1)}
        activa={null}
        onElegir={vi.fn()}
      />,
    );
    expect(screen.getByRole('button', { name: 'INBOX.A.2025' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'INBOX.B.2025' })).toBeInTheDocument();
  });

  it('with several mailboxes each one heads its folders', () => {
    render(
      <ArbolCarpetas
        carpetas={[...CARPETAS, carpeta(2, 'INBOX', { no_leidos: 1 })]}
        buzones={BUZONES}
        activa={null}
        onElegir={vi.fn()}
      />,
    );
    expect(screen.getByText('ventas@example.com')).toBeInTheDocument();
    expect(screen.getByText('compras@example.com')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'INBOX' })).toHaveLength(2);
  });
});
