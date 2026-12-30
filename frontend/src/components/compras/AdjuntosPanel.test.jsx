import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import api from '../../services/api';
import AdjuntosPanel from './AdjuntosPanel';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));

const selectFile = (size) => {
  const { container } = render(<AdjuntosPanel entidadTipo="pedido_compra" entidadId={1} canManage />);
  const file = new File([new Uint8Array(size)], 'factura.pdf', { type: 'application/pdf' });
  fireEvent.change(container.querySelector('input[type="file"]'), { target: { files: [file] } });
  return file;
};

beforeEach(() => {
  vi.resetAllMocks();
  api.get.mockResolvedValue({ data: [] });
  api.post.mockResolvedValue({ data: {} });
});

describe('Compras attachment limit', () => {
  it('advertises 15 MB and rejects one byte more without uploading', async () => {
    selectFile(15_000_001);
    expect(screen.getByText(/máx 15 MB/)).toBeVisible();
    expect(await screen.findByText(/ · Supera el máximo de 15 MB$/)).toBeVisible();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('uploads a file of exactly 15 MB', async () => {
    selectFile(15_000_000);
    await waitFor(() => expect(api.post).toHaveBeenCalledOnce());
    const [url, data] = api.post.mock.calls[0];
    expect(url).toBe('/administracion/compras/pedidos/1/adjuntos');
    expect(data.get('file').size).toBe(15_000_000);
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));
  });

  it('shows the real limit when the proxy returns 413 with an HTML body', async () => {
    api.post.mockRejectedValueOnce({ response: { status: 413, data: '<html>Payload Too Large</html>' } });
    selectFile(15_000_000);
    expect(await screen.findByText(/ · Supera el máximo de 15 MB$/)).toBeVisible();
  });
});
