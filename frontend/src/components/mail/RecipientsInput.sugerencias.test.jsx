/** Para / CC / CCO suggest addresses while typing (owner 23/12: "sí, que sugiera direcciones"). */

import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import api from '../../services/api';
import RecipientsInput from './RecipientsInput';
import { recipientsField } from './recipients';

vi.mock('../../services/api', () => ({ default: { get: vi.fn() } }));

const LAURA = { direccion: 'laura@lopez.example.org', nombre: 'Laura Gómez', empresa: 'López Hermanos SA', tipo: 'cliente' };
const PEDRO = { direccion: 'pedro@lopez.example.org', nombre: null, empresa: null, tipo: 'mail' };

function Campo({ inicial = [], yaAgregadas }) {
  const [valor, setValor] = useState(recipientsField(inicial));
  return <RecipientsInput label="Para" value={valor} onChange={setValor} alreadyAdded={yaAgregadas} />;
}
const input = () => screen.getByRole('combobox', { name: 'Para' });
const chips = () => screen.queryAllByRole('listitem').map((li) => li.textContent);
const opciones = () => screen.queryAllByRole('option').map((o) => o.textContent);
const esperar = (ms = 250) => act(() => vi.advanceTimersByTimeAsync(ms));
const escribir = async (value) => {
  act(() => input().focus());
  fireEvent.change(input(), { target: { value } });
  await esperar();
};
const tecla = (key) => fireEvent.keyDown(input(), { key });

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  api.get.mockResolvedValue({ data: [LAURA, PEDRO] });
});
afterEach(() => vi.useRealTimers());

describe('RecipientsInput suggestions', () => {
  it('asks once, after a pause and from two letters on', async () => {
    render(<Campo />);
    await escribir('l');
    expect(api.get).not.toHaveBeenCalled();
    fireEvent.change(input(), { target: { value: 'lo' } });
    await esperar(50);
    await escribir('lope');
    expect(api.get.mock.calls).toEqual([['/mail/sugerencias', { params: { q: 'lope' } }]]);
    expect(opciones()).toEqual(['Laura Gómezlaura@lopez.example.org · López Hermanos SACliente', 'pedro@lopez.example.org']);
    expect(input()).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText('2 sugerencias. Flecha abajo para elegir.')).toBeInTheDocument();
  });

  it.each(['Enter', 'Tab'])('the arrows and %s pick one: it becomes a chip and the field stays ready', async (cierra) => {
    render(<Campo />);
    await escribir('lope');
    tecla('ArrowDown');
    tecla('ArrowDown');
    const elegida = screen.getByRole('option', { selected: true });
    expect(elegida).toHaveTextContent('pedro@');
    expect(input()).toHaveAttribute('aria-activedescendant', elegida.id);
    tecla('ArrowDown'); // back to the first
    expect(tecla(cierra)).toBe(false);
    expect(chips()).toEqual(['laura@lopez.example.org']);
    expect(input()).toHaveValue('');
    expect(input()).toHaveFocus();
    expect(opciones()).toEqual([]);
  });

  it.each([
    ['puts someone else in that place', [PEDRO, LAURA]],
    ['is shorter', []],
  ])('an answer that arrives while choosing and %s does not change the choice', async (_, nuevas) => {
    render(<Campo />);
    await escribir('lo');
    let soltar;
    api.get.mockImplementation(() => new Promise((r) => (soltar = () => r({ data: nuevas }))));
    await escribir('lope'); // the list of "lo" stays while this one comes
    tecla('ArrowDown');
    await act(async () => soltar());
    expect(screen.getByRole('option', { selected: true })).toHaveTextContent('laura@');
    tecla('Enter');
    expect(chips()).toEqual(['laura@lopez.example.org']);
  });

  const conRespuestaPendiente = async (nuevas) => {
    render(<Campo />);
    await escribir('lo');
    let soltar;
    api.get.mockImplementation(() => new Promise((r) => (soltar = () => r({ data: nuevas }))));
    await escribir('lope'); // the list of "lo" stays while this one comes
    return () => act(async () => soltar());
  };

  it.each([
    ['puts someone else in that row', [PEDRO, LAURA]],
    ['is empty', []],
  ])('an answer that arrives during a tap or click and %s does not change the row under it', async (_, nuevas) => {
    const llega = await conRespuestaPendiente(nuevas);
    const fila = screen.getAllByRole('option')[0];
    fireEvent.pointerDown(fila);
    await llega();
    fireEvent.pointerLeave(screen.getByRole('listbox'), { pointerType: 'touch' }); // a lifted finger, before its click
    expect(screen.getAllByRole('option')[0]).toBe(fila);
    fireEvent.click(fila);
    expect(chips()).toEqual(['laura@lopez.example.org']);
  });

  it.each([
    ['the touch turns into a scroll', (lista) => fireEvent.pointerCancel(lista)],
    ['the mouse leaves the list without choosing', (lista) => fireEvent.pointerLeave(lista, { pointerType: 'mouse' })],
  ])('when %s the new answer shows', async (_, soltarPuntero) => {
    const llega = await conRespuestaPendiente([PEDRO]);
    fireEvent.pointerDown(screen.getAllByRole('option')[0]);
    await llega();
    soltarPuntero(screen.getByRole('listbox'));
    expect(opciones()).toEqual(['pedro@lopez.example.org']);
  });

  it('typing again after the arrows shows the new answer, with nothing chosen', async () => {
    render(<Campo />);
    await escribir('lo');
    tecla('ArrowDown');
    api.get.mockResolvedValue({ data: [PEDRO] });
    await escribir('lope');
    expect(opciones()).toEqual(['pedro@lopez.example.org']);
    expect(screen.queryByRole('option', { selected: true })).not.toBeInTheDocument();
  });

  it('a click picks one, never what was typed so far', async () => {
    render(<Campo />);
    await escribir('lope');
    const opcion = screen.getAllByRole('option')[0];
    expect(fireEvent.mouseDown(opcion)).toBe(false); // the field keeps the focus: leaving it would close "lope"
    fireEvent.click(opcion);
    expect(chips()).toEqual(['laura@lopez.example.org']);
  });

  it('nothing is picked without the arrows: Enter keeps what was typed', async () => {
    render(<Campo />);
    await escribir('laura@otra.example.org');
    tecla('Enter');
    expect(chips()).toEqual(['laura@otra.example.org']);
  });

  it('Escape closes the list and nothing else; typing opens it again', async () => {
    const afuera = vi.fn();
    render(
      <div onKeyDown={afuera}>
        <Campo />
      </div>,
    );
    await escribir('lope');
    tecla('Escape');
    expect(opciones()).toEqual([]);
    expect(input()).toHaveValue('lope');
    expect(afuera).not.toHaveBeenCalled();
    await escribir('lopez');
    expect(opciones()).toHaveLength(2);
  });

  it('does not offer an address already in this mail', async () => {
    render(<Campo inicial={['Laura@lopez.example.org']} yaAgregadas={['pedro@lopez.example.org']} />);
    await escribir('lope');
    expect(opciones()).toEqual([]);
    expect(input()).toHaveAttribute('aria-expanded', 'false');
  });

  it('a late answer to what is no longer typed is ignored', async () => {
    let soltar;
    api.get.mockImplementationOnce(() => new Promise((r) => (soltar = () => r({ data: [LAURA] }))));
    render(<Campo />);
    await escribir('laura');
    api.get.mockResolvedValue({ data: [PEDRO] });
    await escribir('pedro');
    await act(async () => soltar());
    expect(opciones()).toEqual(['pedro@lopez.example.org']);
  });

  it('without an answer the field works as always', async () => {
    api.get.mockRejectedValue(new Error('caído'));
    render(<Campo />);
    await escribir('a@example.org');
    expect(opciones()).toEqual([]);
    tecla('Enter');
    expect(chips()).toEqual(['a@example.org']);
  });

  it('leaving the field hides the list', async () => {
    render(<Campo />);
    await escribir('lope');
    fireEvent.blur(input());
    expect(opciones()).toEqual([]);
  });
});
