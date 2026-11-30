/**
 * The Documentos field of the Cobranza box (L46): list, upload several images or PDFs, open, download and delete; a
 * refused file is shown in the box (never an alert) and nothing is sent.
 */
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import TacticalDocumentos from './TacticalDocumentos';
import { tacticalsAPI } from '../../services/tacticalsAPI';

vi.mock('../../services/tacticalsAPI', () => ({
  tacticalsAPI: { adjuntos: vi.fn(), subirAdjuntos: vi.fn(), abrirAdjunto: vi.fn(), eliminarAdjunto: vi.fn() },
}));

const NC = { id: 1, tactical_id: 7, nombre_archivo: 'NC 0003-1.pdf', mime_type: 'application/pdf', tamano_bytes: 2048,
             subido_por_id: 1, created_at: '2026-11-25T14:00:00Z' };  // prettier-ignore
const FOTO = { ...NC, id: 2, nombre_archivo: 'foto.png', mime_type: 'image/png', tamano_bytes: 1_363_149 };

const input = () => screen.getByLabelText('Archivos a subir');
const archivo = (nombre, tipo = 'application/pdf') => new File(['%PDF-1.7'], nombre, { type: tipo });

beforeEach(() => {
  vi.clearAllMocks();
  tacticalsAPI.adjuntos.mockResolvedValue({ data: [NC] });
  globalThis.URL.createObjectURL = vi.fn(() => 'blob:documento');
  globalThis.URL.revokeObjectURL = vi.fn();
  vi.spyOn(window, 'alert').mockImplementation(() => {});
});

afterEach(() => vi.restoreAllMocks());

describe('TacticalDocumentos', () => {
  it('lists the tactical documents with their size', async () => {
    render(<TacticalDocumentos tacticalId={7} />);

    const fila = (await screen.findByText('NC 0003-1.pdf')).closest('li');
    expect(within(fila).getByText('2 KB')).toBeInTheDocument();
    expect(tacticalsAPI.adjuntos).toHaveBeenCalledWith(7);
  });

  it('says so when there are none', async () => {
    tacticalsAPI.adjuntos.mockResolvedValue({ data: [] });
    render(<TacticalDocumentos tacticalId={7} />);

    expect(await screen.findByText('Sin documentos.')).toBeInTheDocument();
  });

  it('uploads several files at once and adds them to the list', async () => {
    tacticalsAPI.subirAdjuntos.mockResolvedValue({ data: [FOTO] });
    render(<TacticalDocumentos tacticalId={7} />);
    await screen.findByText('NC 0003-1.pdf');
    const pdf = archivo('nc2.pdf');
    const png = archivo('foto.png', 'image/png');

    await userEvent.upload(input(), [pdf, png]);

    expect(tacticalsAPI.subirAdjuntos).toHaveBeenCalledWith(7, [pdf, png]);
    expect(await screen.findByText('foto.png')).toBeInTheDocument();
    expect(screen.getByText('NC 0003-1.pdf')).toBeInTheDocument();
  });

  it('refuses a file that is not an image or a PDF in the box, sends nothing and never alerts', async () => {
    render(<TacticalDocumentos tacticalId={7} />);
    await screen.findByText('NC 0003-1.pdf');

    await userEvent.upload(input(), [archivo('nc.pdf'), archivo('planilla.xlsx', '')], { applyAccept: false });

    expect(screen.getByRole('alert')).toHaveTextContent('«planilla.xlsx» no es una imagen (JPG, PNG, WebP) ni un PDF.');
    expect(tacticalsAPI.subirAdjuntos).not.toHaveBeenCalled();
    expect(window.alert).not.toHaveBeenCalled();
  });

  it('shows the server refusal (a file told by its content) and keeps the list as it was', async () => {
    tacticalsAPI.subirAdjuntos.mockRejectedValue({
      response: { status: 422, data: { error: { message: '«nc.pdf» no es una imagen (JPG, PNG, WebP) ni un PDF' } } },
    });
    render(<TacticalDocumentos tacticalId={7} />);
    await screen.findByText('NC 0003-1.pdf');

    await userEvent.upload(input(), [archivo('nc.pdf')]);

    expect(await screen.findByRole('alert')).toHaveTextContent('«nc.pdf» no es una imagen (JPG, PNG, WebP) ni un PDF');
    expect(screen.getAllByRole('listitem')).toHaveLength(1);
  });

  it('opens a document in a new tab and downloads it with its name', async () => {
    const blob = new Blob(['%PDF'], { type: 'application/pdf' });
    tacticalsAPI.abrirAdjunto.mockResolvedValue({ data: blob });
    const abrir = vi.spyOn(window, 'open').mockImplementation(() => null);
    render(<TacticalDocumentos tacticalId={7} />);
    await screen.findByText('NC 0003-1.pdf');

    await userEvent.click(screen.getByRole('button', { name: 'Ver NC 0003-1.pdf' }));
    expect(tacticalsAPI.abrirAdjunto).toHaveBeenCalledWith(7, 1, false);
    expect(abrir).toHaveBeenCalledWith('blob:documento', '_blank', 'noopener,noreferrer');

    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    await userEvent.click(screen.getByRole('button', { name: 'Descargar NC 0003-1.pdf' }));
    expect(tacticalsAPI.abrirAdjunto).toHaveBeenLastCalledWith(7, 1, true);
    expect(click).toHaveBeenCalledTimes(1);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:documento');
  });

  it('asks in the row before deleting; No keeps it, Sí deletes it; a failure stays in the box', async () => {
    tacticalsAPI.adjuntos.mockResolvedValue({ data: [NC, FOTO] });
    tacticalsAPI.eliminarAdjunto
      .mockResolvedValueOnce({})
      .mockRejectedValueOnce({ response: { status: 403, data: { error: { message: 'Falta el permiso sell_in.gestionar' } } } });
    vi.spyOn(window, 'confirm');
    render(<TacticalDocumentos tacticalId={7} />);
    await screen.findByText('foto.png');

    await userEvent.click(screen.getByRole('button', { name: 'Eliminar NC 0003-1.pdf' }));
    const pregunta = screen.getByRole('group', { name: 'Eliminar NC 0003-1.pdf' });
    expect(pregunta).toHaveTextContent('¿Eliminar?');
    await userEvent.click(within(pregunta).getByRole('button', { name: 'No' }));
    expect(tacticalsAPI.eliminarAdjunto).not.toHaveBeenCalled();
    expect(screen.getByText('NC 0003-1.pdf')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Eliminar NC 0003-1.pdf' }));
    await userEvent.click(screen.getByRole('button', { name: 'Sí, eliminar' }));
    await waitFor(() => expect(screen.queryByText('NC 0003-1.pdf')).not.toBeInTheDocument());
    expect(tacticalsAPI.eliminarAdjunto).toHaveBeenCalledWith(7, 1);

    await userEvent.click(screen.getByRole('button', { name: 'Eliminar foto.png' }));
    await userEvent.click(screen.getByRole('button', { name: 'Sí, eliminar' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Falta el permiso sell_in.gestionar');
    expect(screen.getByText('foto.png')).toBeInTheDocument();
    expect(window.confirm).not.toHaveBeenCalled();
    expect(window.alert).not.toHaveBeenCalled();
  });
});
