/** The chat of a document (owner 23/12: "podemos agregarle el chat que tiene odoo en cada pedido?"). */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import DocumentMessages from './DocumentMessages';
import api from '../../services/api';
import { MESSAGES, answerChat } from '../../test/documentMessagesFixtures';

let live;
vi.mock('../../hooks/useSSEChannel', () => ({
  useSSEChannel: (channel, callback) => {
    live = { channel, callback };
  },
}));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } }));

const URL_41 = '/document-messages/sales_order/41';
const open = async (props) => {
  const view = render(<DocumentMessages kind="sales_order" documentId={41} {...props} />);
  await screen.findByText('Creó la venta');
  return view;
};
const field = () => screen.getByRole('textbox', { name: 'Mensaje' });
const send = () => userEvent.click(screen.getByRole('button', { name: 'Enviar' }));

beforeEach(() => {
  Object.values(api).forEach((method) => method.mockReset());
  api.get.mockImplementation(answerChat());
});

describe('DocumentMessages', () => {
  it('shows messages and history together, newest first, and says it is internal', async () => {
    await open();
    expect(screen.getByText(/no le llega al cliente ni se manda por mail/)).toBeInTheDocument();
    const rows = within(screen.getByRole('list', { name: /más nuevo al más viejo/ }))
      .getAllByRole('listitem')
      .filter((row) => /\d\d\/12\/2026/.test(row.textContent) && !row.parentElement.closest('li'));
    expect(rows).toHaveLength(6);
    expect(rows[0]).toHaveTextContent(/Operador Demo.*editado.*el cliente pide/);
    expect(rows[1]).toHaveTextContent('Cantidad de Cable de red demo 2 m: 35');
    expect(rows[2]).toHaveTextContent('Mensaje eliminado');
    expect(rows[4]).toHaveTextContent('Pricing ·'); // nobody did it
  });

  it('only an own message can be changed, never the history', async () => {
    await open();
    expect(screen.getAllByRole('button', { name: 'Editar mensaje' })).toHaveLength(1);
    expect(screen.getAllByRole('button', { name: 'Eliminar mensaje' })).toHaveLength(1);
  });

  it('sends the text with who it mentions and its files', async () => {
    await open();
    await userEvent.type(field(), 'Mirá esto @bet');
    expect(await screen.findByRole('option', { name: 'Beto Muñoz' })).toBeInTheDocument();
    await userEvent.keyboard('{Enter}');
    expect(field()).toHaveValue('Mirá esto @Beto Muñoz ');
    const file = new File(['%PDF'], 'remito.pdf', { type: 'application/pdf' });
    await userEvent.upload(screen.getByLabelText('Archivos'), file);
    api.post.mockResolvedValue({ data: { ...MESSAGES[3], id: 16, body: 'Mirá esto', mine: true } });
    await send();

    expect(await screen.findByText('Mirá esto')).toBeInTheDocument();
    const [url, form] = api.post.mock.calls[0];
    expect(url).toBe(URL_41);
    expect([form.get('body'), form.getAll('mentions'), form.getAll('files').map((f) => f.name)]).toEqual([
      'Mirá esto @Beto Muñoz ',
      ['9'],
      ['remito.pdf'],
    ]);
    expect(field()).toHaveValue('');
    expect(screen.queryByText('remito.pdf')).not.toBeInTheDocument();
  });

  it('keeps what was written when it cannot be sent, and says why', async () => {
    api.post.mockRejectedValue({ response: { data: { error: { message: '«remito.pdf» está vacío.' } } } });
    await open();
    await userEvent.type(field(), 'Hola');
    await send();
    expect(await screen.findByText('«remito.pdf» está vacío.')).toBeInTheDocument();
    expect(field()).toHaveValue('Hola');
  });

  it('is not sent without its mention when people cannot be read', async () => {
    api.get.mockImplementation((url) => (url.endsWith('/people') ? Promise.reject(new Error('red')) : answerChat()(url)));
    await open();
    await userEvent.type(field(), 'Hola @Ana Demo');
    await send();
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo enviar el mensaje');
    expect(api.post).not.toHaveBeenCalled();
  });

  it('refuses a file of another kind, or too much at once, before sending it', async () => {
    await open();
    const user = userEvent.setup({ applyAccept: false });
    await user.upload(screen.getByLabelText('Archivos'), new File(['MZ'], 'programa.exe'));
    expect(screen.getByRole('alert')).toHaveTextContent('«programa.exe»: solo se adjuntan PDF');
    const big = new File(['%PDF'], 'grande.pdf');
    Object.defineProperty(big, 'size', { value: 8 * 1024 * 1024 });
    await user.upload(screen.getByLabelText('Archivos'), [big, big]);
    expect(screen.getByRole('alert')).toHaveTextContent('hasta 14 MB en total');
    expect(screen.getByRole('button', { name: 'Enviar' })).toBeDisabled();
  });

  it('edits and deletes the own message', async () => {
    await open();
    await userEvent.click(screen.getByRole('button', { name: 'Editar mensaje' }));
    const editing = screen.getByRole('textbox', { name: 'Editar el mensaje' });
    await userEvent.clear(editing);
    await userEvent.type(editing, 'Sale hoy');
    api.patch.mockResolvedValue({ data: { ...MESSAGES[0], body: 'Sale hoy', mentions: [] } });
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }));
    expect(await screen.findByText('Sale hoy')).toBeInTheDocument();
    expect(api.patch).toHaveBeenCalledWith('/document-messages/15', { body: 'Sale hoy', mentions: [] });

    await userEvent.click(screen.getByRole('button', { name: 'Eliminar mensaje' }));
    expect(api.delete).not.toHaveBeenCalled(); // it asks first
    api.delete.mockResolvedValue({ data: { ...MESSAGES[0], body: '', attachments: [], deleted: true } });
    await userEvent.click(screen.getByRole('button', { name: 'Eliminar' }));
    await waitFor(() => expect(screen.getAllByText('Mensaje eliminado')).toHaveLength(2));
    expect(api.delete).toHaveBeenCalledWith('/document-messages/15');
  });

  it('opening a file while editing does not lose what was typed', async () => {
    await open();
    await userEvent.click(screen.getByRole('button', { name: 'Editar mensaje' }));
    await userEvent.type(screen.getByRole('textbox', { name: 'Editar el mensaje' }), ' Y la factura.');
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => '#archivo', revokeObjectURL: () => {} }));
    await userEvent.click(screen.getByRole('button', { name: /remito-firmado/ }));
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/document-messages/attachments/3', { responseType: 'blob' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Guardar' })).toBeEnabled());
    expect(screen.getByRole('textbox', { name: 'Editar el mensaje' }).value).toMatch(/ Y la factura\.$/);
    vi.unstubAllGlobals();
  });

  it('brings what is new live, for its own document only, and keeps the older ones', async () => {
    api.get.mockImplementation(answerChat({ messages: MESSAGES.slice(0, 3), has_more: true }));
    render(<DocumentMessages kind="sales_order" documentId={41} />);
    await screen.findByText('Corrigió la venta');
    api.get.mockImplementation(answerChat({ messages: MESSAGES.slice(3), has_more: false }));
    await userEvent.click(screen.getByRole('button', { name: 'Ver anteriores' }));
    expect(await screen.findByText('Creó la venta')).toBeInTheDocument();
    expect(api.get).toHaveBeenLastCalledWith(URL_41, { params: { before_id: 13 } });

    // More than a page came at once, and an older one was edited meanwhile.
    const nuevo = { ...MESSAGES[3], id: 17, body: 'Recién llegado' };
    const enMedio = { ...MESSAGES[3], id: 16, body: 'Entre medio' };
    const todos = [nuevo, enMedio, ...MESSAGES.slice(0, 5), { ...MESSAGES[5], body: 'Creó la venta de nuevo' }];
    api.get.mockImplementation((_, { params } = {}) => {
      const resto = todos.filter((m) => !params || m.id < params.before_id);
      return Promise.resolve({ data: { messages: resto.slice(0, 1), has_more: resto.length > 1 } });
    });
    const calls = api.get.mock.calls.length;
    expect(live.channel).toBe('document-messages:changed');
    act(() => live.callback({ data: { document_kind: 'sales_order', document_id: 99 } }));
    expect(api.get).toHaveBeenCalledTimes(calls);
    act(() => live.callback({ data: { document_kind: 'sales_order', document_id: 41 } }));
    expect(await screen.findByText('Recién llegado')).toBeInTheDocument();
    expect(screen.getByText('Entre medio')).toBeInTheDocument();
    expect(screen.getByText('Creó la venta de nuevo')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Ver anteriores' })).not.toBeInTheDocument();
  });

  it.each([
    ['joins what was on the screen', 15, true],
    ['leaves something in between', 17, false],
  ])('shows what is new even when the older ones cannot be read again: it %s', async (_, lastId, keepsOlder) => {
    api.get.mockImplementation(answerChat({ messages: MESSAGES.slice(0, 3), has_more: true }));
    render(<DocumentMessages kind="sales_order" documentId={41} />);
    await screen.findByText('Corrigió la venta');
    const page = [{ ...MESSAGES[3], id: 18, body: 'Recién llegado' }, { ...MESSAGES[0], id: lastId }];
    api.get.mockImplementation((_url, { params } = {}) =>
      params ? Promise.reject(new Error('red')) : Promise.resolve({ data: { messages: page, has_more: true } }),
    );
    act(() => live.callback({ data: { document_kind: 'sales_order', document_id: 41 } }));

    expect(await screen.findByText('Recién llegado')).toBeInTheDocument();
    expect(await screen.findByText(/No se pudieron leer los mensajes/)).toBeInTheDocument();
    expect(Boolean(screen.queryByText('Corrigió la venta'))).toBe(keepsOlder);
    expect(screen.getByRole('button', { name: 'Ver anteriores' })).toBeInTheDocument();
  });

  it('shows what is new without waiting for the older ones', async () => {
    api.get.mockImplementation(answerChat({ messages: MESSAGES.slice(0, 3), has_more: true }));
    render(<DocumentMessages kind="sales_order" documentId={41} />);
    await screen.findByText('Corrigió la venta');
    const page = [{ ...MESSAGES[3], id: 16, body: 'Recién llegado' }, MESSAGES[0]];
    api.get.mockImplementation((_url, { params } = {}) =>
      params ? new Promise(() => {}) : Promise.resolve({ data: { messages: page, has_more: true } }),
    );
    act(() => live.callback({ data: { document_kind: 'sales_order', document_id: 41 } }));

    expect(await screen.findByText('Recién llegado')).toBeInTheDocument();
    expect(screen.getByText('Corrigió la venta')).toBeInTheDocument();
  });

  it('asks again when the document is saved, and says when it cannot read', async () => {
    const view = await open({ version: 'a' });
    const calls = api.get.mock.calls.length;
    api.get.mockRejectedValue(new Error('red'));
    view.rerender(<DocumentMessages kind="sales_order" documentId={41} version="b" />);
    expect(await screen.findByText(/No se pudieron leer los mensajes/)).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledTimes(calls + 1);
    expect(screen.getByText('Creó la venta')).toBeInTheDocument(); // what was read stays
  });
});
