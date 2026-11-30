import { describe, it, expect, beforeEach, vi } from 'vitest';
import api from './api';
import { tacticalsAPI } from './tacticalsAPI';

describe('tacticalsAPI', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('approves a pending tactical (tacticals approval S3)', () => {
    tacticalsAPI.aprobar(12);
    expect(api.post).toHaveBeenCalledWith('/tacticals/12/aprobar');
  });

  it('still voids with the reason (previous behaviour)', () => {
    tacticalsAPI.anular(12, 'Sin acuerdo');
    expect(api.post).toHaveBeenCalledWith('/tacticals/12/anular', { motivo: 'Sin acuerdo' });
  });

  it('lists the pending ones with the same params', () => {
    tacticalsAPI.listar({ estado: 'pendientes_aprobacion', page: 1 });
    expect(api.get).toHaveBeenCalledWith('/tacticals', { params: { estado: 'pendientes_aprobacion', page: 1 } });
  });

  it('lists the standalone loads waiting for approval, by kind (tacticals approval S11)', () => {
    tacticalsAPI.cargasPendientes({ tipo: 'sell_in' });
    expect(api.get).toHaveBeenCalledWith('/tacticals/cargas-pendientes', { params: { tipo: 'sell_in' } });
  });

  it('approves a legacy profit offset waiting in the inbox (tacticals approval S10)', () => {
    tacticalsAPI.aprobarOffset(905);
    expect(api.post).toHaveBeenCalledWith('/offsets-ganancia/905/aprobar');
  });

  it('still reads one tactical by its id (previous behaviour)', () => {
    tacticalsAPI.detalle(12);
    expect(api.get).toHaveBeenCalledWith('/tacticals/12');
  });

  it('lists, uploads as multipart archivos, opens as a Blob and deletes collection documents (L46)', () => {
    const pdf = new File(['%PDF-1.7'], 'nc.pdf', { type: 'application/pdf' });
    const foto = new File(['x'], 'foto.png', { type: 'image/png' });

    tacticalsAPI.adjuntos(12);
    expect(api.get).toHaveBeenCalledWith('/tacticals/12/cobranza/adjuntos');
    tacticalsAPI.subirAdjuntos(12, [pdf, foto]);
    const [url, form, config] = api.post.mock.calls.at(-1);
    expect(url).toBe('/tacticals/12/cobranza/adjuntos');
    expect(form.getAll('archivos')).toEqual([pdf, foto]);
    expect(config).toEqual({ headers: { 'Content-Type': 'multipart/form-data' } });
    tacticalsAPI.abrirAdjunto(12, 3, true);
    expect(api.get).toHaveBeenCalledWith('/tacticals/12/cobranza/adjuntos/3', {
      params: { descargar: true },
      responseType: 'blob',
    });
    tacticalsAPI.eliminarAdjunto(12, 3);
    expect(api.delete).toHaveBeenCalledWith('/tacticals/12/cobranza/adjuntos/3');
  });
});
