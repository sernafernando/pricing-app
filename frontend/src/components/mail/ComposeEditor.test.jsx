/** S3: the compose/reply editor. Bold, italics, lists and links from a toolbar; the plain text it reports keeps the
 * lines, list markers and link URLs, and the HTML is reported only when there is formatting. */

import { describe, it, expect, vi } from 'vitest';
import { act, render, screen, fireEvent } from '@testing-library/react';
import ComposeEditor from './ComposeEditor';

const VARIABLES = { data: [], valueOf: () => '', typed: {}, saved: {}, ask: false, unread: false, onMissing: vi.fn() };
const renderEditor = (initialText = '') => {
  const onChange = vi.fn();
  render(<ComposeEditor initialText={initialText} variables={VARIABLES} onChange={onChange} />);
  const editor = screen.getByLabelText('Mensaje').editor;
  const lastChange = () => onChange.mock.calls.at(-1)[0];
  return { onChange, editor, lastChange };
};
const herramienta = (nombre) => screen.getByRole('button', { name: nombre });

describe('ComposeEditor', () => {
  it('offers bold, italics, both lists and link in a labelled toolbar, none pressed at first', () => {
    renderEditor();
    const barra = screen.getByRole('toolbar', { name: 'Formato del mensaje' });
    for (const nombre of ['Negrita', 'Cursiva', 'Lista con viñetas', 'Lista numerada', 'Link']) {
      const boton = herramienta(nombre);
      expect(barra).toContainElement(boton);
      expect(boton).toHaveAttribute('aria-pressed', 'false');
    }
    expect(screen.getByLabelText('Mensaje')).toHaveAttribute('role', 'textbox');
  });

  it('loads the initial plain text line by line, as text even when it looks like markup', () => {
    renderEditor('Hola\n\n<b>no es negrita</b>');
    const caja = screen.getByLabelText('Mensaje');
    expect(caja.querySelectorAll('p')).toHaveLength(3);
    expect(caja).toHaveTextContent('<b>no es negrita</b>');
    expect(caja.querySelector('b, strong')).toBeNull();
  });

  it('plain typing reports the same lines and no HTML', () => {
    const { editor, lastChange } = renderEditor('Hola\n\nchau');
    act(() => editor.commands.focus('end'));
    act(() => editor.commands.insertContent(' y gracias'));
    expect(lastChange()).toMatchObject({ text: 'Hola\n\nchau y gracias', html: null });
  });

  it('bold and italics apply to the selection and report HTML with the text unchanged', () => {
    const { editor, lastChange } = renderEditor('Hola mundo');
    act(() => editor.commands.setTextSelection({ from: 1, to: 5 }));
    fireEvent.click(herramienta('Negrita'));
    expect(herramienta('Negrita')).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(herramienta('Cursiva'));
    expect(lastChange().text).toBe('Hola mundo');
    expect(lastChange().html).toMatch(/<strong><em>Hola<\/em><\/strong> mundo|<em><strong>Hola<\/strong><\/em> mundo/);
  });

  it('a bullet list writes "- " lines and a numbered list "1. " lines in the text', () => {
    const { editor, lastChange } = renderEditor('Precios\nuno\ndos');
    act(() => editor.commands.setTextSelection({ from: 10, to: 16 }));
    fireEvent.click(herramienta('Lista con viñetas'));
    expect(lastChange().text).toBe('Precios\n- uno\n- dos');
    expect(lastChange().html).toContain('<ul><li><p>uno</p></li><li><p>dos</p></li></ul>');
    fireEvent.click(herramienta('Lista numerada'));
    expect(lastChange().text).toBe('Precios\n1. uno\n2. dos');
    expect(herramienta('Lista numerada')).toHaveAttribute('aria-pressed', 'true');
  });

  it('a link on the selection keeps its URL readable in the text', () => {
    const { editor, lastChange } = renderEditor('Ver precios');
    act(() => editor.commands.setTextSelection({ from: 5, to: 12 }));
    fireEvent.click(herramienta('Link'));
    const direccion = screen.getByLabelText('Dirección del link');
    fireEvent.change(direccion, { target: { value: 'example.org/precios' } });
    fireEvent.keyDown(direccion, { key: 'Enter' });
    expect(screen.queryByLabelText('Dirección del link')).not.toBeInTheDocument();
    expect(lastChange().html).toContain('<a href="https://example.org/precios">precios</a>');
    expect(lastChange().text).toBe('Ver precios (https://example.org/precios)');
  });

  it('a link without a selection is inserted as its own address, written once in the text', () => {
    const { editor, lastChange } = renderEditor('Web: ');
    act(() => editor.commands.focus('end'));
    fireEvent.click(herramienta('Link'));
    fireEvent.change(screen.getByLabelText('Dirección del link'), { target: { value: 'https://example.org' } });
    fireEvent.click(screen.getByRole('button', { name: 'Aplicar' }));
    expect(lastChange().html).toContain('<a href="https://example.org">https://example.org</a>');
    expect(lastChange().text).toBe('Web: https://example.org');
  });

  it.each(['javascript:void(0)', 'data:text/html,x', 'mailto:ana@example.org', 'ftp://example.org'])(
    'refuses a link that is not http or https (%s), says so and changes nothing',
    (inseguro) => {
      const { editor, onChange } = renderEditor('Hola');
      act(() => editor.commands.setTextSelection({ from: 1, to: 5 }));
      fireEvent.click(herramienta('Link'));
      fireEvent.change(screen.getByLabelText('Dirección del link'), { target: { value: inseguro } });
      fireEvent.click(screen.getByRole('button', { name: 'Aplicar' }));
      expect(screen.getByRole('alert')).toHaveTextContent('El link tiene que empezar con http:// o https://');
      expect(onChange).not.toHaveBeenCalled();
      expect(screen.getByLabelText('Mensaje').querySelector('a')).toBeNull();
    },
  );

  it('Escape closes the link box without changes', () => {
    const { onChange } = renderEditor('Hola');
    fireEvent.click(herramienta('Link'));
    fireEvent.keyDown(screen.getByLabelText('Dirección del link'), { key: 'Escape' });
    expect(screen.queryByLabelText('Dirección del link')).not.toBeInTheDocument();
    expect(onChange).not.toHaveBeenCalled();
  });
});
