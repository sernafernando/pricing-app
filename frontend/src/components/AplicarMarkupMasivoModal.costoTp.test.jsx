/** The bulk markup over the Costo TP (Publicaciones ML, "Costos TP" on): which products enter and what is sent. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import AplicarMarkupMasivoModal from './AplicarMarkupMasivoModal';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { post: vi.fn(), get: vi.fn() }, productosAPI: { listar: vi.fn() } }));

const IDS = [1, 2, 3, 4];
const PRODUCTOS = [
  { item_id: 1, grupo: 'solo_tp', otras_tiendas: 0 },
  { item_id: 2, grupo: 'compartido', otras_tiendas: 3 },
  { item_id: 3, grupo: 'sin_costo_tp', otras_tiendas: 0 },
  { item_id: 4, grupo: 'otras_tiendas', otras_tiendas: 2 },
];
const ALCANCE = '/precios/aplicar-markup-masivo/alcance';
const APLICAR = '/precios/aplicar-markup-masivo';
const aplicados = () => api.post.mock.calls.filter(([url]) => url === APLICAR).map(([, body]) => body);

const show = (props) =>
  render(<AplicarMarkupMasivoModal itemIds={IDS} costosTp onClose={vi.fn()} onSuccess={vi.fn()} showToast={vi.fn()} {...props} />);

beforeEach(() => {
  vi.clearAllMocks();
  api.post.mockImplementation((url, body) =>
    Promise.resolve({
      data: url === ALCANCE ? { productos: PRODUCTOS } : { total: body.item_ids.length, ok: body.item_ids.length, errores: 0, resultados: [] },
    }),
  );
});

describe('AplicarMarkupMasivoModal over the Costo TP', () => {
  it('says what enters and calculates only the products of the TP store', async () => {
    const user = userEvent.setup();
    show();
    const tabla = await screen.findByRole('table', { name: /Costo TP/ });
    expect(within(tabla).getAllByRole('row').map((fila) => fila.textContent)).toEqual([
      'Solo en TP-Link, con costo TP1se calculan',
      'TP-Link que comparten precio con otras tiendas1afuera, salvo que los incluyas',
      'TP-Link sin costo TP1afuera',
      'Sin avisos de TP-Link en estas listas1afuera',
    ]);
    await user.click(screen.getByRole('button', { name: 'Calcular 1' }));
    await waitFor(() =>
      expect(aplicados()).toEqual([
        { markup_objetivo: 5, pricelist_id: 4, recalcular_cuotas: true, item_ids: [1], sobre_costo: 'tp', compartidas_confirmadas: {} },
      ]),
    );
  });

  it('including the shared ones says how many publications of other stores move and asks first', async () => {
    const user = userEvent.setup();
    show();
    await user.click(await screen.findByRole('checkbox', { name: /Incluir el compartido.*3 avisos de otras tiendas/ }));
    await user.click(screen.getByRole('button', { name: 'Calcular 2' }));
    expect(screen.getByText('3 avisos de otras tiendas')).toBeInTheDocument();
    expect(aplicados()).toEqual([]);
    await user.click(screen.getByRole('button', { name: 'Confirmar' }));
    await waitFor(() => expect(aplicados()).toEqual([expect.objectContaining({ item_ids: [1, 2], compartidas_confirmadas: { 2: 3 } })]));
  });

  it('a negative markup with shared ones still says what other stores move', async () => {
    const user = userEvent.setup();
    show();
    await user.click(await screen.findByRole('checkbox', { name: /Incluir el compartido/ }));
    const campo = screen.getByPlaceholderText('5.0');
    await user.clear(campo);
    await user.type(campo, '-3');
    await user.click(screen.getByRole('button', { name: 'Calcular 2' }));
    await user.click(screen.getByRole('button', { name: 'Guardar de todas formas' }));
    expect(screen.getByText('3 avisos de otras tiendas')).toBeInTheDocument();
    expect(aplicados()).toEqual([]);
  });

  it('asks the reach again without the cuotas', async () => {
    const user = userEvent.setup();
    show();
    await screen.findByRole('table', { name: /Costo TP/ });
    await user.click(screen.getByRole('checkbox', { name: /Recalcular precios de cuotas/ }));
    await waitFor(() => expect(api.post).toHaveBeenLastCalledWith(ALCANCE, { item_ids: IDS, recalcular_cuotas: false }));
  });

  it('nothing can be calculated while the reach is unknown', async () => {
    api.post.mockRejectedValue(new Error('x'));
    show();
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo leer el Costo TP');
    expect(screen.getByRole('button', { name: 'Calcular 0' })).toBeDisabled();
  });

  it('over the costo SI, or with the tick off, it applies to every product as always', async () => {
    const user = userEvent.setup();
    const { unmount } = show();
    await user.click(await screen.findByRole('radio', { name: 'Costo SI' }));
    await user.click(screen.getByRole('button', { name: 'Aplicar a 4 productos' }));
    const siempre = { markup_objetivo: 5, pricelist_id: 4, recalcular_cuotas: true, item_ids: IDS };
    await waitFor(() => expect(aplicados()).toEqual([siempre]));
    unmount();

    vi.clearAllMocks();
    show({ costosTp: false });
    expect(screen.queryByRole('radiogroup')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Aplicar a 4 productos' }));
    await waitFor(() => expect(api.post.mock.calls).toEqual([[APLICAR, siempre]]));
  });
});
