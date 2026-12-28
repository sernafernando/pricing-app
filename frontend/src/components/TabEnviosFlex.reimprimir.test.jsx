/**
 * Envíos Flex: the printer button of a MercadoLibre label prints our kept copy when there is one, and the screen says
 * so. Both places where the button is: the row, and the bar with one shipment ticked. Invented data.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import api from '../services/api';
import { printZpl } from '../services/zebraPrint';
import TabEnviosFlex from './TabEnviosFlex';

vi.mock('../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));
vi.mock('../services/zebraPrint', () => ({ printZpl: vi.fn() }));
// Without the permission to upload: the notice must reach whoever can press the button.
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (p) => p !== 'envios_flex.subir_etiquetas' }),
}));
vi.mock('../contexts/SSEContext', () => ({ useSSE: () => ({ isDegraded: () => false, subscribe: () => () => {} }) }));
vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
vi.mock('./MapaEnviosFlex', () => ({ default: () => null }));
vi.mock('./CalendarioEnvios', () => ({ default: () => null }));
vi.mock('@tanstack/react-virtual', () => ({
  useVirtualizer: ({ count }) => ({
    getVirtualItems: () => Array.from({ length: count }, (_, index) => ({ index, key: index, start: 0, end: 0, size: 40 })),
    getTotalSize: () => 0,
    measureElement: () => {},
    scrollToIndex: () => {},
  }),
}));

const ID = '47000000001';
const ENVIO = { shipping_id: ID, mlreceiver_name: 'Persona Demo', mlstatus: 'shipped', fecha_envio: '2026-12-23', es_manual: false };
const COPIA = `Etiqueta ${ID} enviada a la impresora. Es la copia guardada.`;
let etiqueta;

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
  etiqueta = { ok: true, zpl: 'COPIA', copia: true };
  api.get.mockImplementation(async (url) => {
    if (url.endsWith('/etiqueta')) return { data: etiqueta };
    return { data: url.startsWith('/etiquetas-envio?') ? [ENVIO] : [] };
  });
  printZpl.mockResolvedValue({ method: 'zebra', success: true });
});
afterEach(() => vi.unstubAllGlobals());

const desdeLaFila = async () => fireEvent.click(await screen.findByRole('button', { name: `Imprimir etiqueta ${ID}` }));

describe('Envíos Flex: reprint of a MercadoLibre label', () => {
  it('from the row says it is the kept copy', async () => {
    render(<TabEnviosFlex />);
    await desdeLaFila();
    expect(await screen.findByText(COPIA)).toBeInTheDocument();
    expect(printZpl).toHaveBeenCalledWith('COPIA', ID);
  });

  it('from the bar of the ticked shipment says it too', async () => {
    render(<TabEnviosFlex />);
    fireEvent.click(await screen.findByLabelText(`Seleccionar envío ${ID}`));
    fireEvent.click(await screen.findByRole('button', { name: 'Imprimir etiqueta' }));
    expect(await screen.findByText(COPIA)).toBeInTheDocument();
  });

  it('the one MercadoLibre gave is not called a copy, and a download says so', async () => {
    etiqueta = { ok: true, zpl: 'ML' };
    printZpl.mockResolvedValue({ method: 'download', success: true });
    render(<TabEnviosFlex />);
    await desdeLaFila();
    expect(await screen.findByText(`Etiqueta ${ID} descargada (Zebra no disponible).`)).toBeInTheDocument();
  });

  it('shows the reason when there is no label, and prints nothing', async () => {
    etiqueta = { ok: false, error: 'MercadoLibre ya no da esta etiqueta y no hay copia guardada', code: 'NOT_PRINTABLE_STATUS' };
    render(<TabEnviosFlex />);
    await desdeLaFila();
    expect(await screen.findByText(etiqueta.error)).toBeInTheDocument();
    await waitFor(() => expect(printZpl).not.toHaveBeenCalled());
  });
});
