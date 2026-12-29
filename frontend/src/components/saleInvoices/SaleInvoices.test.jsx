/** The Factura box: each state says what is happening and offers only what can be done, and nothing is asked twice. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import SaleInvoices from './SaleInvoices';
import InvoiceBadge from './InvoiceBadge';
import api from '../../services/api';
import { INVOICES, LIST_INVOICE } from '../../test/saleInvoicesFixtures';

let permissions;
let live;
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => permissions.includes(code) }),
}));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
vi.mock('../../hooks/useSSEChannel', () => ({
  useSSEChannel: (_channel, callback) => {
    live = callback;
  },
}));

const URL = '/ventas-fuera-pedidos/41';
const failure = (status, message) =>
  Object.assign(new Error(message), status ? { response: { status, data: { error: { message } } } } : {});
const answers = (data) => api.get.mockResolvedValue({ data });
const button = (name) => screen.queryByRole('button', { name });
const reads = () => api.get.mock.calls.length;

function show(props = {}) {
  const onChange = vi.fn();
  const ui = (more) => (
    <MemoryRouter>
      <SaleInvoices saleId={41} version="v1" editable unsaved={false} onChange={onChange} {...props} {...more} />
    </MemoryRouter>
  );
  const { rerender } = render(ui());
  return { onChange, change: (more) => rerender(ui(more)) };
}

beforeEach(() => {
  vi.clearAllMocks();
  permissions = ['ventas_fuera.enter_orders', 'ventas_fuera.issue_invoices', 'clientes.ver'];
});
afterEach(() => vi.useRealTimers());

describe('a draft', () => {
  it('shows what will be invoiced, asks once and sends the version and the total that were seen', async () => {
    const user = userEvent.setup();
    answers(INVOICES.ready);
    api.post.mockResolvedValue({ data: INVOICES.sending });
    const { onChange } = show();
    expect(await screen.findByText('Comercio Demo SA')).toBeVisible();
    expect(screen.getByText('CUIT 30000000007')).toBeVisible();
    expect(screen.getByText('Responsable Inscripto')).toBeVisible();
    expect(screen.getByText('$ 1.469,82')).toBeVisible();

    await user.click(button('Facturar (prueba)'));
    expect(screen.getByText('Es una prueba: no tiene validez fiscal.')).toBeVisible();
    expect(api.post).not.toHaveBeenCalled();
    await user.click(screen.getAllByRole('button', { name: 'Facturar (prueba)' }).at(-1));
    expect(await screen.findByText(/Pidiendo el CAE a ARCA/)).toBeVisible();
    expect(api.post.mock.calls).toEqual([[`${URL}/facturar`, { actualizado_el: 'v1', total: '1469.82' }]]);
    expect(button(/Facturar/)).toBeNull();
    expect(onChange).toHaveBeenCalledTimes(1); // it is not a draft any more
  });

  it('with changes that are not saved, or read before the last save, nothing is invoiced', async () => {
    answers(INVOICES.ready);
    const { change } = show({ unsaved: true });
    expect(await screen.findByText('Guardá los cambios antes de facturar.')).toBeVisible();
    expect(button('Facturar (prueba)')).toBeDisabled();
    expect(screen.queryByText('$ 1.469,82')).toBeNull(); // the total of before the changes

    let arrives;
    api.get.mockReturnValue(new Promise((resolve) => (arrives = resolve)));
    change({ unsaved: false, version: 'v2' });
    expect(button('Facturar (prueba)')).toBeDisabled();
    await act(async () => arrives({ data: INVOICES.ready }));
    expect(button('Facturar (prueba)')).toBeEnabled();
  });

  it('says each reason, with a link to the customer', async () => {
    answers(INVOICES.blocked);
    show();
    expect(await screen.findByText(/no tiene condición de IVA/)).toBeVisible();
    expect(screen.getByText(/Mouse inalámbrico demo todavía no está en Odoo/)).toBeVisible();
    expect(screen.getAllByRole('link')).toHaveLength(1);
    expect(screen.getByRole('link', { name: 'Ver el cliente' })).toHaveAttribute('href', '/clientes?cliente=501');
    expect(button('Facturar (prueba)')).toBeDisabled();
  });

  it('who may not invoice sees it and has no button', async () => {
    permissions = [];
    answers(INVOICES.ready);
    show();
    expect(await screen.findByText('Para facturar, pedile permiso a un administrador.')).toBeVisible();
    expect(screen.queryAllByRole('button')).toHaveLength(0);
  });

  it.each([409, 422])('a refusal of the server (%i) is said, and what there is now is read', async (status) => {
    const user = userEvent.setup();
    answers(INVOICES.ready);
    api.post.mockRejectedValue(failure(status, 'Alguien cambió la venta.'));
    const { onChange } = show();
    await user.click(await screen.findByRole('button', { name: 'Facturar (prueba)' }));
    await user.click(screen.getAllByRole('button', { name: 'Facturar (prueba)' }).at(-1));
    expect(await screen.findByRole('alert')).toHaveTextContent('Alguien cambió la venta.');
    expect(screen.queryByText('Es una prueba: no tiene validez fiscal.')).toBeNull();
    expect(reads()).toBe(2);
    expect(onChange).toHaveBeenCalledTimes(status === 409 ? 1 : 0);
  });

  it.each([undefined, 502, 504])('an answer that is lost (%s) is not a failure when the invoice is there', async (status) => {
    const user = userEvent.setup();
    api.get.mockResolvedValueOnce({ data: INVOICES.ready }).mockResolvedValue({ data: INVOICES.sending });
    api.post.mockRejectedValue(failure(status, 'Bad gateway'));
    show();
    await user.click(await screen.findByRole('button', { name: 'Facturar (prueba)' }));
    await user.click(screen.getAllByRole('button', { name: 'Facturar (prueba)' }).at(-1));
    expect(await screen.findByText(/Pidiendo el CAE a ARCA/)).toBeVisible();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('the window to confirm closes when somebody else invoices it, and does not come back', async () => {
    const user = userEvent.setup();
    answers(INVOICES.ready);
    show();
    await user.click(await screen.findByRole('button', { name: 'Facturar (prueba)' }));
    answers({ ...INVOICES.sending, receptor: null });
    await act(async () => live({ data: { document_kind: 'sales_order', document_id: 41 } }));
    expect(await screen.findByText(/Pidiendo el CAE/)).toBeVisible();
    expect(screen.queryByText('Es una prueba: no tiene validez fiscal.')).toBeNull();
    expect(button(/Facturar/)).toBeNull();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('when it was invoiced meanwhile, the sale is read again', async () => {
    answers(INVOICES.issued);
    const { onChange } = show();
    await screen.findByText('Factura A 00001-00000007');
    expect(onChange).toHaveBeenCalledTimes(1);
  });
});

describe('a document on its way', () => {
  it('is asked every 3 seconds until it is issued', async () => {
    vi.useFakeTimers();
    answers(INVOICES.sending);
    const { onChange } = show({ editable: false });
    await act(() => vi.advanceTimersByTimeAsync(0));
    await act(() => vi.advanceTimersByTimeAsync(3_000));
    await act(() => vi.advanceTimersByTimeAsync(3_000));
    expect(reads()).toBe(3);
    expect(onChange).not.toHaveBeenCalled();
    answers(INVOICES.issued);
    await act(() => vi.advanceTimersByTimeAsync(3_000));
    expect(screen.getByText('Factura A 00001-00000007')).toBeInTheDocument();
    expect(onChange).toHaveBeenCalledTimes(1);
    await act(() => vi.advanceTimersByTimeAsync(120_000));
    expect(reads()).toBe(4);
  });

  it('a reading that fails does not stop it nor take away what is known', async () => {
    vi.useFakeTimers();
    answers(INVOICES.sending);
    show({ editable: false });
    await act(() => vi.advanceTimersByTimeAsync(0));
    api.get.mockRejectedValue(failure());
    await act(() => vi.advanceTimersByTimeAsync(3_000));
    expect(screen.getByText(/Pidiendo el CAE/)).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('No se pudo leer la factura.');
    answers(INVOICES.issued);
    await act(() => vi.advanceTimersByTimeAsync(3_000));
    expect(screen.getByText('Factura A 00001-00000007')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it.each([
    ['noAnswer', 'Lo seguimos preguntando.'],
    ['needsPerson', 'Ya le avisamos a un administrador para que lo revise.'],
  ])('%s: it may have been issued, and there is nothing to press', async (state, text) => {
    vi.useFakeTimers();
    answers(INVOICES[state]);
    show({ editable: false });
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByText(/Todavía no sabemos si se emitió/)).toHaveTextContent(text);
    expect(screen.getByText('No la factures en otro lado.')).toBeInTheDocument();
    expect(screen.queryAllByRole('button')).toHaveLength(0);
    await act(() => vi.advanceTimersByTimeAsync(29_000));
    expect(reads()).toBe(1); // ARCA is asked after minutes
    await act(() => vi.advanceTimersByTimeAsync(1_000));
    expect(reads()).toBe(2);
  });

  it("somebody else's step arrives by itself, and another sale's does not", async () => {
    answers(INVOICES.ready);
    show();
    await screen.findByText('Comercio Demo SA');
    act(() => live({ data: { document_kind: 'sales_order', document_id: 99 } }));
    expect(reads()).toBe(1);
    answers(INVOICES.sending);
    await act(async () => live({ data: { document_kind: 'sales_order', document_id: 41 } }));
    expect(await screen.findByText(/Pidiendo el CAE/)).toBeVisible();
  });
});

describe('one that waits for a person', () => {
  const NOTE = 'No está en ARCA: la busqué por importe y fecha.';
  const documentUrl = `${URL}/documentos/71`;
  const openWindow = async (user) => {
    await user.click(await screen.findByRole('button', { name: 'Cerrar sin factura' }));
    await user.type(screen.getByRole('textbox', { name: 'Qué encontraste' }), NOTE);
  };
  const sendButton = () => screen.getAllByRole('button', { name: 'Cerrar sin factura' }).at(-1); // the window's
  const confirm = (user) => user.click(sendButton());
  const note = () => screen.queryByRole('textbox', { name: 'Qué encontraste' });

  it('is asked again now, and says so while there is nothing new', async () => {
    const user = userEvent.setup();
    answers(INVOICES.toSolve);
    api.post.mockResolvedValue({ data: INVOICES.toSolve });
    show({ editable: false });
    await user.click(await screen.findByRole('button', { name: 'Preguntar de nuevo' }));
    expect(api.post.mock.calls).toEqual([[`${documentUrl}/preguntar`, undefined]]);
    expect(await screen.findByText(/Le preguntamos de nuevo a Odoo/)).toBeVisible();

    answers(INVOICES.issued);
    await act(async () => live({ data: { document_kind: 'sales_order', document_id: 41 } }));
    expect(await screen.findByText('Factura A 00001-00000007')).toBeVisible();
    expect(screen.queryByText(/Le preguntamos de nuevo a Odoo/)).toBeNull();
    expect(screen.queryByText(/ya la tenía emitida/)).toBeNull(); // nobody was closing it
  });

  it('who invoices and does not manage Odoo can take it over, and not close it', async () => {
    answers(INVOICES.toTakeOver);
    show({ editable: false });
    expect(await screen.findByRole('button', { name: 'Preguntar de nuevo' })).toBeEnabled();
    expect(screen.getByText(/Si tocás Preguntar de nuevo, sigue a tu nombre/)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Cerrar sin factura' })).toBeNull();
  });

  it('when it could not be asked, it says so and not that it was', async () => {
    const user = userEvent.setup();
    answers(INVOICES.toSolve);
    api.post.mockRejectedValue(failure(undefined, 'Network Error'));
    show({ editable: false });
    await user.click(await screen.findByRole('button', { name: 'Preguntar de nuevo' }));
    expect(await screen.findByRole('alert')).toBeVisible();
    expect(screen.queryByText(/Le preguntamos de nuevo a Odoo/)).toBeNull();
    expect(button('Preguntar de nuevo')).toBeEnabled();
  });

  it('one that turned out to be issued says who looked at it', async () => {
    const [document] = INVOICES.issued.documentos;
    answers({ ...INVOICES.issued, documentos: [{ ...document, nota: NOTE, resuelto_por: null }] });
    show({ editable: false });
    expect(await screen.findByText(`La revisó un administrador: ${NOTE}`)).toBeVisible();
  });

  it('is closed with what was found, and the sale can be invoiced again', async () => {
    const user = userEvent.setup();
    answers(INVOICES.toSolve);
    api.post.mockResolvedValue({ data: INVOICES.closed });
    const { onChange } = show({ editable: false });
    await user.click(await screen.findByRole('button', { name: 'Cerrar sin factura' }));
    expect(screen.getByText(/Cerrala solo si ya comprobaste en ARCA que no se emitió/)).toBeVisible();
    expect(screen.getByText(/Se cierra también en Odoo.*no la cierra: avisale a Sistemas/)).toBeVisible();
    await user.type(screen.getByRole('textbox', { name: 'Qué encontraste' }), 'no ');
    expect(sendButton()).toBeDisabled();
    await user.clear(screen.getByRole('textbox', { name: 'Qué encontraste' }));
    expect(screen.getByRole('textbox', { name: 'Qué encontraste' })).toHaveAttribute('maxLength', '400');
    await user.type(screen.getByRole('textbox', { name: 'Qué encontraste' }), ` ${NOTE} `);
    await confirm(user);
    expect(api.post.mock.calls).toEqual([[`${documentUrl}/cerrar`, { nota: NOTE }]]);
    expect(await screen.findByText('Cerrada sin emitir')).toBeVisible();
    expect(note()).toBeNull();
    expect(screen.getByText(/La cerró Admin Demo/)).toHaveTextContent(NOTE);
    expect(button('Facturar (prueba)')).toBeEnabled();
    expect(onChange).toHaveBeenCalledTimes(1);
  });

  it('if Odoo had it issued, it says that it was not closed', async () => {
    const user = userEvent.setup();
    answers(INVOICES.toSolve);
    api.post.mockResolvedValue({ data: INVOICES.issued });
    show({ editable: false });
    await openWindow(user);
    await confirm(user);
    expect(await screen.findByText(/Odoo ya la tenía emitida/)).toBeVisible();
    expect(screen.getByText('Factura A 00001-00000007')).toBeVisible();
    expect(note()).toBeNull();
  });

  it('if Odoo does not answer, nothing is closed and what was typed stays', async () => {
    const user = userEvent.setup();
    answers(INVOICES.toSolve);
    api.post.mockRejectedValue(failure(503, 'Odoo no respondió: no se cerró nada.'));
    show({ editable: false });
    await openWindow(user);
    await confirm(user);
    expect(await screen.findByRole('alert')).toHaveTextContent('Odoo no respondió: no se cerró nada.');
    expect(screen.getByRole('textbox', { name: 'Qué encontraste' })).toHaveValue(NOTE);
  });

  it('if somebody else solved it first, the window closes and the reason is shown', async () => {
    const user = userEvent.setup();
    answers(INVOICES.toSolve);
    show({ editable: false });
    await openWindow(user);
    answers(INVOICES.issued);
    api.post.mockRejectedValue(failure(409, 'Esa factura ya no espera a nadie.'));
    await confirm(user);
    expect(await screen.findByRole('alert')).toHaveTextContent('Esa factura ya no espera a nadie.');
    expect(note()).toBeNull();
    expect(screen.queryByText(/ya la tenía emitida/)).toBeNull();
  });

  it('a credit note is closed by its name, and its invoice stays', async () => {
    const user = userEvent.setup();
    const [invoice] = INVOICES.issued.documentos;
    const [waiting] = INVOICES.toSolve.documentos;
    answers({ ...INVOICES.issued, documentos: [invoice, { ...waiting, id: 72, clase: 'nota_credito', origen_id: 71 }] });
    show({ editable: false });
    await user.click(await screen.findByRole('button', { name: 'Cerrar sin nota de crédito' }));
    expect(screen.getByText(/Después se puede pedir otra/)).toBeVisible();
    expect(screen.getByText('Factura A 00001-00000007')).toBeVisible();
  });
});

describe('a refused one', () => {
  it('shows the reason as it came, and is corrected or sent again', async () => {
    const user = userEvent.setup();
    answers(INVOICES.refused);
    api.post.mockResolvedValue({ data: INVOICES.sending });
    const { onChange } = show({ editable: false });
    expect(await screen.findByText('ARCA: 10015 - El CUIT del receptor no figura en el padrón.')).toBeVisible();
    await user.click(button('Corregir la venta'));
    expect(api.post).toHaveBeenLastCalledWith(`${URL}/abrir`);
    await waitFor(() => expect(onChange).toHaveBeenCalledTimes(1));

    await user.click(button('Facturar de nuevo (prueba)'));
    await user.click(button('Facturar (prueba)'));
    expect(api.post).toHaveBeenLastCalledWith(`${URL}/facturar`, { actualizado_el: 'v1', total: '1469.82' });
    expect(await screen.findByText(/Pidiendo el CAE/)).toBeVisible();
  });

  it('is corrected only by who may edit the sale, with no need to invoice', async () => {
    permissions = ['ventas_fuera.issue_invoices'];
    answers(INVOICES.refused);
    show({ editable: false });
    expect(await screen.findByRole('button', { name: 'Facturar de nuevo (prueba)' })).toBeEnabled();
    expect(button('Corregir la venta')).toBeNull();
    cleanup();
    permissions = ['ventas_fuera.enter_orders'];
    show({ editable: false });
    expect(await screen.findByRole('button', { name: 'Corregir la venta' })).toBeEnabled();
  });

  it('opened again as a draft, the reason stays and there is nothing to open', async () => {
    answers(INVOICES.refused);
    show();
    expect(await screen.findByText(/El CUIT del receptor no figura/)).toBeVisible();
    expect(button('Corregir la venta')).toBeNull();
    expect(button('Facturar de nuevo (prueba)')).toBeEnabled();
  });
});

describe('an issued one', () => {
  it('stays a test after the switch to production, and a new one is not a test', async () => {
    const user = userEvent.setup();
    const [test] = INVOICES.issued.documentos;
    const inEnvironment = (ambiente) => ({ ...INVOICES.issued, ambiente: 'production', documentos: [{ ...test, ambiente }] });
    answers(inEnvironment('homologation'));
    show({ editable: false });
    expect(await screen.findByText('PRUEBA · ARCA homologación')).toBeVisible();
    await user.click(button('Nota de crédito'));
    expect(button('Hacer la nota de crédito (prueba)')).toBeVisible();
    cleanup();

    answers(inEnvironment('production'));
    show({ editable: false });
    expect(await screen.findByRole('button', { name: 'Nota de crédito' })).toBeVisible();
    expect(screen.queryByText(/PRUEBA/)).toBeNull();
    cleanup();

    // One that does not say it yet follows today's.
    answers(inEnvironment(null));
    show({ editable: false });
    expect(await screen.findByRole('button', { name: 'Nota de crédito' })).toBeVisible();
    expect(screen.queryByText(/PRUEBA/)).toBeNull();
  });

  it('a real one is not a test because Pricing went back to homologation', async () => {
    const [document] = INVOICES.issued.documentos;
    answers({ ...INVOICES.issued, documentos: [{ ...document, ambiente: 'production' }] });
    show({ editable: false });
    expect(await screen.findByRole('button', { name: 'Nota de crédito' })).toBeVisible();
    expect(screen.queryByText(/PRUEBA/)).toBeNull();
  });

  it('has its figures, the mark of a test, and its PDF', async () => {
    const user = userEvent.setup();
    const createObjectURL = vi.fn(() => 'blob:demo');
    vi.stubGlobal('URL', Object.assign(globalThis.URL, { createObjectURL, revokeObjectURL: vi.fn() }));
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    answers(INVOICES.issued);
    show({ editable: false });
    expect(await screen.findByText('Factura A 00001-00000007')).toBeVisible();
    expect(screen.getByText('PRUEBA · ARCA homologación')).toBeVisible();
    expect(screen.getByText('76510000000001')).toBeVisible();
    expect(screen.getByText('03/01/2027')).toBeVisible();
    expect(button(/Facturar/)).toBeNull();

    const pdf = new Blob(['%PDF']);
    answers(pdf);
    await user.click(button('Ver PDF de Factura A 00001-00000007'));
    expect(api.get).toHaveBeenLastCalledWith(`${URL}/documentos/71/pdf`, { responseType: 'blob' });
    expect(createObjectURL).toHaveBeenCalledWith(pdf);
    expect(click).toHaveBeenCalledTimes(1);
    click.mockRestore();
    vi.unstubAllGlobals();
  });

  it('is credited whole, with a reason, that is not lost when it fails', async () => {
    const user = userEvent.setup();
    answers(INVOICES.issued);
    api.post.mockRejectedValueOnce(failure(422, 'Falta el motivo.')).mockResolvedValue({ data: INVOICES.credited });
    show({ editable: false });
    await user.click(await screen.findByRole('button', { name: 'Nota de crédito' }));
    const confirm = button('Hacer la nota de crédito (prueba)');
    expect(confirm).toBeDisabled();
    await user.type(screen.getByRole('textbox', { name: 'Motivo' }), ' Devolvió todo ');
    await user.click(confirm);
    expect(await screen.findByRole('alert')).toHaveTextContent('Falta el motivo.');
    expect(screen.getByRole('textbox', { name: 'Motivo' })).toHaveValue(' Devolvió todo ');
    await user.click(confirm);
    expect(api.post).toHaveBeenLastCalledWith(`${URL}/documentos/71/acreditar`, { motivo: 'Devolvió todo' });
    expect(await screen.findByText('Nota de crédito A 00001-00000002')).toBeVisible();
    expect(screen.queryByRole('textbox')).toBeNull();
    // Both with their PDF, and what to do with the sale.
    expect(screen.getAllByRole('button').map((b) => b.getAttribute('aria-label') ?? b.textContent)).toEqual([
      'Ver PDF de Factura A 00001-00000007',
      'Ver PDF de Nota de crédito A 00001-00000002',
      'Corregir los datos y volver a facturar',
      'Anular la venta',
    ]);
  });

  it('the window to credit it closes when somebody else did', async () => {
    const user = userEvent.setup();
    answers(INVOICES.issued);
    show({ editable: false });
    await user.click(await screen.findByRole('button', { name: 'Nota de crédito' }));
    answers(INVOICES.credited);
    await act(async () => live({ data: { document_kind: 'sales_order', document_id: 41 } }));
    expect(await screen.findByText('Nota de crédito A 00001-00000002')).toBeVisible();
    expect(screen.queryByRole('textbox', { name: 'Motivo' })).toBeNull();

    // Theirs was refused: it can be credited again, and the window waits for a click.
    answers(INVOICES.issued);
    await act(async () => live({ data: { document_kind: 'sales_order', document_id: 41 } }));
    expect(await screen.findByRole('button', { name: 'Nota de crédito' })).toBeVisible();
    expect(screen.queryByRole('textbox', { name: 'Motivo' })).toBeNull();
  });

  it('when somebody else credited it first, the reason of the refusal is not lost with the window', async () => {
    const user = userEvent.setup();
    answers(INVOICES.issued);
    show({ editable: false });
    await user.click(await screen.findByRole('button', { name: 'Nota de crédito' }));
    await user.type(screen.getByRole('textbox', { name: 'Motivo' }), 'no ');
    expect(button('Hacer la nota de crédito (prueba)')).toBeDisabled();
    await user.clear(screen.getByRole('textbox', { name: 'Motivo' }));
    await user.type(screen.getByRole('textbox', { name: 'Motivo' }), 'Devolución');
    answers(INVOICES.credited);
    api.post.mockRejectedValue(failure(409, 'Esa factura ya tiene su nota de crédito.'));
    await user.click(button('Hacer la nota de crédito (prueba)'));
    expect(await screen.findByRole('alert')).toHaveTextContent('Esa factura ya tiene su nota de crédito.');
    expect(screen.queryByRole('textbox', { name: 'Motivo' })).toBeNull();
  });

  it('without its PDF yet, it says so and looks for it later', async () => {
    vi.useFakeTimers();
    const [invoice] = INVOICES.issued.documentos;
    answers({ ...INVOICES.issued, documentos: [{ ...invoice, tiene_pdf: false }] });
    show({ editable: false });
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByText(/El PDF todavía no está/)).toBeInTheDocument();
    answers(INVOICES.issued);
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(button(/Ver PDF/)).toBeInTheDocument();
  });
});

describe('in the list of sales', () => {
  it('says the number with its mark, or how it is going', () => {
    const { rerender } = render(<InvoiceBadge invoice={LIST_INVOICE} />);
    expect(screen.getByText('Factura A 00001-00000007')).toBeVisible();
    expect(screen.getByText('PRUEBA · ARCA homologación')).toBeVisible();
    rerender(<InvoiceBadge invoice={{ ...LIST_INVOICE, estado: 'rechazado', letra: null, numero: null }} />);
    expect(screen.getByText('Factura: rechazada')).toBeVisible();
    expect(screen.queryByText(/PRUEBA/)).toBeNull(); // it goes beside a number
    rerender(<InvoiceBadge invoice={{ ...LIST_INVOICE, ambiente: 'production', acreditada: true }} />);
    expect(screen.getByText('Factura A 00001-00000007 · con nota de crédito')).toBeVisible();
    expect(screen.queryByText(/PRUEBA/)).toBeNull();
    rerender(<InvoiceBadge invoice={null} />);
    expect(within(document.body).queryByText(/Factura/)).toBeNull();
  });
});

describe('after its credit note', () => {
  it('asks how it goes on: opened again to correct its data, or annulled', async () => {
    const user = userEvent.setup();
    const onCancel = vi.fn();
    answers(INVOICES.credited);
    api.post.mockResolvedValue({ data: {} });
    const { onChange } = show({ editable: false, onCancel });
    expect(await screen.findByText('Esta venta quedó sin factura.')).toBeVisible();
    expect(button(/^Facturar/)).toBeNull();
    await user.click(button('Anular la venta'));
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(api.post).not.toHaveBeenCalled();
    await user.click(button('Corregir los datos y volver a facturar'));
    expect(api.post.mock.calls).toEqual([[`${URL}/abrir`]]);
    expect(onChange).toHaveBeenCalled();
  });

  it('opened again it is invoiced as a new one, and annulled it is not', async () => {
    answers(INVOICES.reopened);
    const { change, onChange } = show();
    expect(await screen.findByRole('button', { name: 'Facturar (prueba)' })).toBeEnabled();
    expect(screen.queryByText('Esta venta quedó sin factura.')).toBeNull();
    expect(onChange).not.toHaveBeenCalled(); // it is a draft here and there
    answers(INVOICES.cancelled);
    change({ version: 'v2', editable: false });
    await waitFor(() => expect(button(/^Facturar/)).toBeNull());
    expect(button('Anular la venta')).toBeNull();
  });
});
