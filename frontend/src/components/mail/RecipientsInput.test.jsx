/** Para / CC / CCO: every address is its own chip (owner 23/12: "separados como entidades como hace gmail"). */

import { useState } from 'react';
import { describe, it, expect } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import RecipientsInput from './RecipientsInput';
import { recipientsField } from './recipients';

function Campo({ inicial = [] }) {
  const [valor, setValor] = useState(recipientsField(inicial));
  return <RecipientsInput label="Para" value={valor} onChange={setValor} />;
}
const input = () => screen.getByLabelText('Para');
const chips = () => screen.queryAllByRole('listitem').map((li) => li.textContent);
const escribir = (value) => fireEvent.change(input(), { target: { value } });
const pegar = (texto) => fireEvent.paste(input(), { clipboardData: { getData: () => texto } });

describe('RecipientsInput', () => {
  it.each([' ', ',', ';'])('typing %j after an address closes it into a chip', (separador) => {
    render(<Campo />);
    escribir('a@example.org');
    expect(chips()).toEqual([]);
    escribir(`a@example.org${separador}`);
    expect(chips()).toEqual(['a@example.org']);
    expect(input()).toHaveValue('');
  });

  it('Enter and leaving the field (Tab, a click elsewhere) close it too', () => {
    render(<Campo />);
    escribir('a@example.org');
    expect(fireEvent.keyDown(input(), { key: 'Enter' })).toBe(false); // never submits the form
    escribir('b@example.org');
    expect(fireEvent.keyDown(input(), { key: 'Tab' })).toBe(true); // the focus moves on
    fireEvent.blur(input());
    expect(chips()).toEqual(['a@example.org', 'b@example.org']);
  });

  it('pasting several addresses, with or without names, makes several chips', () => {
    render(<Campo />);
    pegar('Ana Gómez <ana@example.org>, b@example.org\nc@example.org');
    expect(chips()).toEqual(['ana@example.org', 'b@example.org', 'c@example.org']);
  });

  it('a paste where the name hides another address keeps both, and the usual Outlook name is not repeated', () => {
    render(<Campo />);
    pegar('a@example.org Beto <b@example.org>, "c@example.org" <c@example.org>');
    expect(chips()).toEqual(['a@example.org', 'b@example.org', 'c@example.org']);
  });

  it('pasting one plain address leaves it to the input, still editable', () => {
    render(<Campo />);
    expect(pegar('a@example.org')).toBe(true);
    expect(chips()).toEqual([]);
  });

  it('the same address is not added twice', () => {
    render(<Campo inicial={['a@example.org']} />);
    escribir('A@example.org,');
    expect(chips()).toEqual(['a@example.org']);
  });

  it('marks an invalid address, also for screen readers', () => {
    render(<Campo inicial={['a@example.org']} />);
    escribir('juan@,');
    expect(screen.getByRole('button', { name: 'juan@, dirección no válida' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'a@example.org' })).toBeInTheDocument();
    expect(input()).toHaveAttribute('aria-invalid', 'true');
  });

  it('the x removes a chip; Backspace in the empty input removes the last one, never while there is text', () => {
    render(<Campo inicial={['a@example.org', 'b@example.org', 'c@example.org']} />);
    fireEvent.click(screen.getByRole('button', { name: 'Quitar a@example.org' }));
    expect(chips()).toEqual(['b@example.org', 'c@example.org']);
    expect(input()).toHaveFocus();
    escribir('x');
    fireEvent.keyDown(input(), { key: 'Backspace' });
    expect(chips()).toHaveLength(2);
    escribir('');
    fireEvent.keyDown(input(), { key: 'Backspace' });
    expect(chips()).toEqual(['b@example.org']);
  });

  it('double click edits a chip in its place; Escape leaves it as it was', () => {
    render(<Campo inicial={['a@example.org', 'mal@', 'c@example.org']} />);
    fireEvent.doubleClick(screen.getByRole('button', { name: /^mal@/ }));
    const edicion = screen.getByLabelText('Editar mal@');
    expect(edicion).toHaveFocus();
    fireEvent.change(edicion, { target: { value: 'bien@example.org' } });
    fireEvent.keyDown(edicion, { key: 'Enter' });
    expect(chips()).toEqual(['a@example.org', 'bien@example.org', 'c@example.org']);
    expect(input()).toHaveFocus(); // the keyboard goes on from the field
    fireEvent.doubleClick(screen.getByRole('button', { name: 'a@example.org' }));
    fireEvent.change(screen.getByLabelText('Editar a@example.org'), { target: { value: 'otra' } });
    fireEvent.keyDown(screen.getByLabelText('Editar a@example.org'), { key: 'Escape' });
    expect(chips()[0]).toBe('a@example.org');
    expect(input()).toHaveFocus();
  });

  it('from the keyboard: Enter on a chip edits it, Delete removes it; one mouse click does nothing', () => {
    render(<Campo inicial={['a@example.org', 'b@example.org']} />);
    const chip = screen.getByRole('button', { name: 'a@example.org' });
    fireEvent.click(chip, { detail: 1 });
    expect(screen.queryByLabelText('Editar a@example.org')).not.toBeInTheDocument();
    fireEvent.click(chip, { detail: 0 }); // what Enter, Space and a screen reader send
    fireEvent.blur(screen.getByLabelText('Editar a@example.org'));
    expect(chips()).toEqual(['a@example.org', 'b@example.org']);
    fireEvent.keyDown(screen.getByRole('button', { name: 'a@example.org' }), { key: 'Delete' });
    expect(chips()).toEqual(['b@example.org']);
  });
});
