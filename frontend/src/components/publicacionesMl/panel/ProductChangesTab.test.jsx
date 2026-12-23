/**
 * The product's changes made in the app (publicaciones-ml-paridad-productos S12b), the same log Productos' "Historial
 * de Cambios" reads (`GET /productos/{id}/auditoria`): when, who, what kind of change and each value before → after.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import ProductChangesTab, { PAGE_SIZE } from './ProductChangesTab';
import { productosAPI } from '../../../services/api';

vi.mock('../../../services/api', () => ({
  default: {
    get: vi.fn(() => Promise.resolve({ data: [] })),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  },
  productosAPI: { auditoria: vi.fn() },
  registerAuthFailureHandler: vi.fn(),
}));

const httpError = (status) => Object.assign(new Error(`HTTP ${status}`), { response: { status, data: {} } });

const entry = (overrides = {}) => ({
  id: 1,
  item_id: 4101,
  usuario_nombre: 'Ana Pérez',
  usuario_email: 'ana@example.com',
  tipo_accion: 'modificar_precio_clasica',
  valores_anteriores: { precio_lista_ml: 98500 },
  valores_nuevos: { precio_lista_ml: 102000.5 },
  // Naive UTC, as the server stores it: 14:30 UTC is 11:30 in Buenos Aires.
  fecha_cambio: '2026-10-20T14:30:00',
  comentario: null,
  ...overrides,
});

const renderTab = () => render(<ProductChangesTab productItemId={4101} />);

beforeEach(() => {
  productosAPI.auditoria.mockReset();
  productosAPI.auditoria.mockResolvedValue({ data: [entry()] });
});

describe('each change', () => {
  it('says when, who and what changed, value by value', async () => {
    renderTab();
    const card = await screen.findByRole('article');

    expect(productosAPI.auditoria).toHaveBeenCalledWith(4101, { limit: PAGE_SIZE + 1, offset: 0 });
    expect(card).toHaveTextContent('Precio Clásica');
    expect(card).toHaveTextContent('Ana Pérez');
    expect(card).toHaveTextContent('ana@example.com');
    expect(card).toHaveTextContent('20/10/2026');
    expect(card).toHaveTextContent('11:30');
    const line = within(card).getByText('Precio lista ml').closest('[data-line]');
    expect(line).toHaveTextContent('98.500');
    expect(line).toHaveTextContent('102.000,5');
  });

  it('lists the changes newest first, as the server sends them', async () => {
    productosAPI.auditoria.mockResolvedValue({
      data: [entry({ id: 2, tipo_accion: 'activar_rebate' }), entry({ id: 1 })],
    });
    renderTab();
    const cards = await screen.findAllByRole('article');
    expect(cards.map((card) => card.querySelector('h4').textContent)).toEqual(['Activar rebate', 'Precio Clásica']);
  });

  it('a value only before or only after, a yes/no and a nested value all read in words', async () => {
    productosAPI.auditoria.mockResolvedValue({
      data: [
        entry({
          tipo_accion: 'ml_vinculo_manual',
          valores_anteriores: { out_of_cards: false, quitado: 'X' },
          valores_nuevos: { out_of_cards: true, vinculo: { mla: 'MLA1' } },
        }),
      ],
    });
    renderTab();
    const card = await screen.findByRole('article');
    expect(card).toHaveTextContent('Vínculo manual a publicación');
    expect(within(card).getByText('Out of cards').closest('[data-line]')).toHaveTextContent(/No\s*→\s*Sí/);
    expect(within(card).getByText('Quitado').closest('[data-line]')).toHaveTextContent(/X\s*→\s*—/);
    expect(within(card).getByText('Vinculo').closest('[data-line]')).toHaveTextContent('{"mla":"MLA1"}');
  });

  it('a sell-in cost mode change reads in words', async () => {
    productosAPI.auditoria.mockResolvedValue({ data: [entry({ tipo_accion: 'sell_in_modo_creado' })] });
    renderTab();
    const card = await screen.findByRole('article');
    expect(card.querySelector('h4')).toHaveTextContent('Modo de costo de sell in cambiado');
  });

  it.each([
    ['envio_producto_eleccion', 'Elección de costo de envío'],
    ['venta_costo_editado', 'Costo de venta editado a mano'],
    ['gestion_full_override', 'Gestión Full: cantidad ajustada a mano'],
    ['gestion_full_pm_ready', 'Gestión Full: PM listo'],
    ['gestion_full_pm_unlock', 'Gestión Full: PM desbloqueado'],
    ['gestion_full_line_add', 'Gestión Full: línea agregada al envío'],
    ['gestion_full_lines_ready', 'Gestión Full: líneas listas'],
    ['gestion_full_qty_export', 'Gestión Full: cantidad a enviar'],
    ['gestion_full_inbound_set', 'Gestión Full: inbound asignado'],
    ['gestion_full_lines_remove', 'Gestión Full: líneas quitadas del envío'],
    ['gestion_full_inbound_clear', 'Gestión Full: inbound quitado'],
    ['gestion_full_exported', 'Gestión Full: envío exportado'],
    ['gestion_full_locked', 'Gestión Full: envío cerrado'],
    ['gestion_full_caja', 'Gestión Full: unidades por caja'],
    ['gestion_full_caja_import', 'Gestión Full: unidades por caja importadas'],
    ['gestion_full_plan_reset', 'Gestión Full: planificación reiniciada'],
  ])('the %s change reads in words', async (kind, label) => {
    productosAPI.auditoria.mockResolvedValue({ data: [entry({ tipo_accion: kind })] });
    renderTab();
    const card = await screen.findByRole('article');
    expect(card.querySelector('h4')).toHaveTextContent(label);
  });

  it('a kind of change with no label yet shows its code, and the type filter keeps one option per kind', async () => {
    productosAPI.auditoria.mockResolvedValue({
      data: [entry({ id: 3, tipo_accion: 'algo_nuevo' }), entry({ id: 2, tipo_accion: 'otro_nuevo' }), entry({ id: 1 })],
    });
    renderTab();
    const cards = await screen.findAllByRole('article');
    expect(cards.map((card) => card.querySelector('h4').textContent)).toEqual(['algo_nuevo', 'otro_nuevo', 'Precio Clásica']);
    const options = within(screen.getByLabelText('Tipo de cambio')).getAllByRole('option').map((o) => o.textContent);
    expect(options).toEqual([expect.any(String), 'algo_nuevo', 'otro_nuevo', 'Precio Clásica']);
    expect(new Set(options).size).toBe(options.length);
  });

  it('shows the comment when there is one', async () => {
    productosAPI.auditoria.mockResolvedValue({ data: [entry({ comentario: 'Ajuste por lista nueva' })] });
    renderTab();
    expect(await screen.findByRole('article')).toHaveTextContent('Ajuste por lista nueva');
  });
});

describe('the tab', () => {
  it('says so when the app has no change for the product', async () => {
    productosAPI.auditoria.mockResolvedValue({ data: [] });
    renderTab();
    expect(await screen.findByText('No hay cambios hechos desde la app en este producto.')).toBeInTheDocument();
  });

  it('a failure says so and retries', async () => {
    productosAPI.auditoria.mockRejectedValueOnce(httpError(500));
    const user = userEvent.setup();
    renderTab();
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo cargar la auditoría.');
    await user.click(screen.getByRole('button', { name: 'Reintentar' }));
    expect(await screen.findByRole('article')).toBeInTheDocument();
    expect(productosAPI.auditoria).toHaveBeenCalledTimes(2);
  });

  it('a 403 names the permission', async () => {
    productosAPI.auditoria.mockRejectedValue(httpError(403));
    renderTab();
    expect(await screen.findByRole('alert')).toHaveTextContent('No tenés permiso para ver la auditoría.');
  });
});

describe('paging, filters and scope (auditoria-pestana S1-S4)', () => {
  const page = (from, n) => Array.from({ length: n }, (_, i) => entry({ id: from + i }));

  it('a full page offers "Ver más", which brings the next page after the loaded ones', async () => {
    productosAPI.auditoria
      .mockResolvedValueOnce({ data: page(1, PAGE_SIZE + 1) })
      .mockResolvedValueOnce({ data: page(PAGE_SIZE + 1, 3) });
    const user = userEvent.setup();
    renderTab();
    expect(await screen.findAllByRole('article')).toHaveLength(PAGE_SIZE);

    await user.click(screen.getByRole('button', { name: 'Ver más' }));

    expect(await screen.findAllByRole('article')).toHaveLength(PAGE_SIZE + 3);
    expect(productosAPI.auditoria).toHaveBeenLastCalledWith(4101, { limit: PAGE_SIZE + 1, offset: PAGE_SIZE });
    expect(screen.queryByRole('button', { name: 'Ver más' })).not.toBeInTheDocument();
  });

  it('exactly one page of changes has no "Ver más", so it never opens an empty page', async () => {
    productosAPI.auditoria.mockResolvedValueOnce({ data: page(1, PAGE_SIZE) });
    renderTab();
    expect(await screen.findAllByRole('article')).toHaveLength(PAGE_SIZE);
    expect(screen.queryByRole('button', { name: 'Ver más' })).not.toBeInTheDocument();
  });

  it('a short page has no "Ver más"', async () => {
    renderTab();
    await screen.findByRole('article');
    expect(screen.queryByRole('button', { name: 'Ver más' })).not.toBeInTheDocument();
  });

  it('the kind filter narrows the loaded changes to one kind of change', async () => {
    productosAPI.auditoria.mockResolvedValue({
      data: [entry({ id: 2, tipo_accion: 'activar_rebate' }), entry({ id: 1 })],
    });
    const user = userEvent.setup();
    renderTab();
    await screen.findAllByRole('article');

    await user.selectOptions(screen.getByLabelText('Tipo de cambio'), 'activar_rebate');

    const cards = screen.getAllByRole('article');
    expect(cards.map((card) => card.querySelector('h4').textContent)).toEqual(['Activar rebate']);
  });

  it('a bulk change says so and how many products it reached', async () => {
    productosAPI.auditoria.mockResolvedValue({
      data: [entry({ tipo_accion: 'modificacion_masiva', es_masivo: true, productos_afectados: 1250 })],
    });
    renderTab();
    expect(await screen.findByRole('article')).toHaveTextContent('Masivo (1.250 productos)');
  });

  it('in a publication, "Solo esta publicación" asks for the rows naming it, and back to the whole product', async () => {
    const user = userEvent.setup();
    render(<ProductChangesTab productItemId={4101} mla="MLA123" />);
    await screen.findByRole('article');
    expect(screen.getByRole('button', { name: 'Todo el producto' })).toHaveAttribute('aria-pressed', 'true');
    expect(productosAPI.auditoria).toHaveBeenLastCalledWith(4101, { limit: PAGE_SIZE + 1, offset: 0 });

    await user.click(screen.getByRole('button', { name: 'Solo esta publicación' }));
    await screen.findByRole('article');
    expect(productosAPI.auditoria).toHaveBeenLastCalledWith(4101, { limit: PAGE_SIZE + 1, offset: 0, mla: 'MLA123' });
    expect(screen.getByRole('button', { name: 'Solo esta publicación' })).toHaveAttribute('aria-pressed', 'true');

    await user.click(screen.getByRole('button', { name: 'Todo el producto' }));
    await screen.findByRole('article');
    expect(productosAPI.auditoria).toHaveBeenLastCalledWith(4101, { limit: PAGE_SIZE + 1, offset: 0 });
  });

  it('a failed "Ver más" retries the same page, never skipping one', async () => {
    productosAPI.auditoria
      .mockResolvedValueOnce({ data: page(1, PAGE_SIZE + 1) })
      .mockRejectedValueOnce(httpError(500))
      .mockResolvedValueOnce({ data: page(PAGE_SIZE + 1, 2) });
    const user = userEvent.setup();
    renderTab();
    await screen.findAllByRole('article');

    await user.click(screen.getByRole('button', { name: 'Ver más' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo cargar la auditoría.');
    await user.click(screen.getByRole('button', { name: 'Ver más' }));

    expect(await screen.findAllByRole('article')).toHaveLength(PAGE_SIZE + 2);
    const offsets = productosAPI.auditoria.mock.calls.map(([, params]) => params.offset);
    expect(offsets).toEqual([0, PAGE_SIZE, PAGE_SIZE]);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('changing the scope clears the kind filter, so the new rows are never hidden behind it', async () => {
    productosAPI.auditoria
      .mockResolvedValueOnce({ data: [entry({ id: 2, tipo_accion: 'activar_rebate' }), entry({ id: 1 })] })
      .mockResolvedValueOnce({ data: [entry({ id: 3, tipo_accion: 'pxq_precio_publicado' })] });
    const user = userEvent.setup();
    render(<ProductChangesTab productItemId={4101} mla="MLA123" />);
    await screen.findAllByRole('article');
    await user.selectOptions(screen.getByLabelText('Tipo de cambio'), 'activar_rebate');

    await user.click(screen.getByRole('button', { name: 'Solo esta publicación' }));

    const cards = await screen.findAllByRole('article');
    expect(cards.map((card) => card.querySelector('h4').textContent)).toEqual(['Precio PxQ publicado']);
  });

  it('a product without a publication has no scope chips', async () => {
    renderTab();
    await screen.findByRole('article');
    expect(screen.queryByRole('button', { name: 'Solo esta publicación' })).not.toBeInTheDocument();
  });
});
