/** Operaciones por Fuera: a document of a sale loaded in Pricing (odoo-roadmap G). Invented data. */
import { expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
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

async function open(number) {
  api.get.mockImplementation((url) =>
    Promise.resolve({ data: url.endsWith('/listado') ? { ...LISTADO, operaciones: [SALE, OPERACION_MIXTA] } : {} }),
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
