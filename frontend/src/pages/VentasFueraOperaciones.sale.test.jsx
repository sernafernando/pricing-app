/** Operaciones por Fuera: a document of a sale loaded in Pricing (odoo-roadmap G). Invented data. */
import { expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import VentasFueraOperaciones from './VentasFueraOperaciones';
import { LISTADO, OPERACION_CON_ENVIO, OPERACION_MIXTA } from '../components/ventasFueraOperaciones/fixtures';

vi.mock('../services/api', () => ({ default: { get: vi.fn() } }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: () => true, tieneAlgunPermiso: () => true, cargandoPermisos: false }),
}));

const [product, shipping] = OPERACION_CON_ENVIO.lineas;
const SALE = {
  ...OPERACION_CON_ENVIO,
  sale_id: 53,
  possible_double: 'Fc A 00008-00018060',
  lineas: [product, { ...shipping, envio_vinculado: { ...shipping.envio_vinculado, via: 'venta' } }],
};

async function open(number, sale = SALE) {
  api.get.mockImplementation((url) =>
    Promise.resolve({ data: url.endsWith('/listado') ? { ...LISTADO, operaciones: [sale, OPERACION_MIXTA] } : {} }),
  );
  render(<VentasFueraOperaciones />, { wrapper: MemoryRouter });
  await userEvent.click(await screen.findByText(number));
  return within(screen.getByRole('complementary', { name: 'Líneas del comprobante' }));
}

it('opens the sale, tells the document it may be a double of, and has the shipment we paid', async () => {
  const panel = await open('Fc A 00008-00018051');
  expect(panel.getByRole('link', { name: 'Ver el pedido N° 53' })).toHaveAttribute('href', '/ventas-fuera-pedidos?venta=53');
  expect(panel.getByRole('region', { name: 'Posible doble' })).toHaveTextContent('¿Es la misma venta que Fc A 00008-00018060?');
  const row = panel.getByRole('row', { name: /Gastos de envío/ });
  expect(row).toHaveTextContent('Cargado desde la venta en Pricing. Lo pagamos nosotros');
  expect(within(row).queryByRole('button')).not.toBeInTheDocument();
  expect(within(screen.getByRole('row', { name: /00018051/ })).getByText('Posible doble')).toHaveAttribute(
    'title',
    'Puede ser la misma venta que Fc A 00008-00018060: mismo cliente, fecha e importe',
  );
});

it('has none of it on a document that is not of a sale of Pricing', async () => {
  const panel = await open('Fc A 00008-00018044');
  expect(panel.queryByRole('link')).not.toBeInTheDocument();
  expect(panel.queryByRole('region', { name: 'Posible doble' })).not.toBeInTheDocument();
  expect(within(screen.getByRole('row', { name: /00018044/ })).queryByText('Posible doble')).not.toBeInTheDocument();
});

const ORDER = '2000000000000555';
it.each([
  [{ counted_in_ml: true, doubt: null }, 'Ya suma en ML', `Es la refactura de la venta de Mercado Libre ${ORDER}`, 'no suma en los totales'],
  [{ counted_in_ml: false, doubt: null }, 'Refactura de ML', `Es la refactura de la venta de Mercado Libre ${ORDER}`, 'suma esta factura'],
  [{ counted_in_ml: false, doubt: 'late' }, '¿Refactura de ML?', `¿Es la refactura de la venta de Mercado Libre ${ORDER}?`, 'pasaron más de 7 días'],
])('an invoice that repeats a Mercado Libre sale says whether it adds: %o', async (link, label, title, detail) => {
  const panel = await open('Fc A 00008-00018051', { ...SALE, ml_reinvoice: { orders: [ORDER], ...link } });
  expect(within(screen.getByRole('row', { name: /00018051/ })).getByText(label)).toHaveAttribute('title', expect.stringContaining(title));
  const notice = panel.getByRole('region', { name: 'Refactura de Mercado Libre' });
  expect(notice).toHaveTextContent(title);
  expect(notice).toHaveTextContent(detail);
});

it('lists only the ones a person has to decide', async () => {
  const panel = await open('Fc A 00008-00018051');
  expect(panel.queryByRole('region', { name: 'Refactura de Mercado Libre' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('switch', { name: '¿Refactura de ML?' }));
  await waitFor(() => expect(api.get).toHaveBeenCalledWith(expect.stringContaining('/listado'), expect.objectContaining({ params: expect.objectContaining({ ml_reinvoice_doubt: true }) })));
});
