/**
 * Checkeo Colecta: Reimprimir in each row, with the behaviour and the messages of Envíos Flex, for whoever can reprint in
 * Etiquetas ML. Invented data.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import api from '../services/api';
import { printZpl } from '../services/zebraPrint';
import TabCheckeoColecta from './TabCheckeoColecta';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../services/zebraPrint', () => ({ printZpl: vi.fn() }));
vi.mock('./CalendarioEnvios', () => ({ default: () => null }));
let permisos;
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: (p) => permisos.includes(p) }) }));

const ID = '47000000001';
let etiqueta;

beforeEach(() => {
  vi.clearAllMocks();
  permisos = ['preparacion.etiquetas_ml'];
  etiqueta = { ok: true, zpl: 'COPIA', copia: true };
  api.get.mockImplementation(async (url) => {
    if (url.endsWith('/etiqueta')) return { data: etiqueta };
    return { data: /^\/etiquetas-colecta(\?|$)/.test(url) ? [{ shipping_id: ID, colecta_numero: 1, mlreceiver_name: 'Persona Demo' }] : [] };
  });
  printZpl.mockResolvedValue({ method: 'zebra', success: true });
});

const reimprimir = async () => fireEvent.click(await screen.findByRole('button', { name: `Reimprimir etiqueta ${ID}` }));

describe('Checkeo Colecta: Reimprimir', () => {
  it('prints the kept copy, says it is, and does not open the row', async () => {
    render(<TabCheckeoColecta />);
    await reimprimir();
    expect(await screen.findByText(`Etiqueta ${ID} enviada a la impresora. Es la copia guardada.`)).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith(`/etiquetas-colecta/${ID}/etiqueta`);
    expect(printZpl).toHaveBeenCalledWith('COPIA', ID);
    expect(api.get).not.toHaveBeenCalledWith(`/etiquetas-colecta/${ID}/items`);
  });

  it('shows the reason when there is no label, and prints nothing', async () => {
    etiqueta = { ok: false, error: 'El envío está cancelado: no se imprime su etiqueta', code: 'CANCELLED' };
    render(<TabCheckeoColecta />);
    await reimprimir();
    expect(await screen.findByText(etiqueta.error)).toBeInTheDocument();
    expect(printZpl).not.toHaveBeenCalled();
  });

  it('is not there without the permission to reprint in Etiquetas ML', async () => {
    permisos = ['envios_flex.ver', 'envios_flex.subir_etiquetas'];
    render(<TabCheckeoColecta />);
    await screen.findByText(ID);
    expect(screen.queryByRole('button', { name: /Reimprimir/ })).not.toBeInTheDocument();
  });
});
