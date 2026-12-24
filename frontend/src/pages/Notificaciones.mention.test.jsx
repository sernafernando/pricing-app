/** /notificaciones: a mention in a sale's chat is a link to that sale, grouped or not. */
import { beforeEach, expect, it } from 'vitest';
import { screen } from '@testing-library/react';
import { renderWithRouter } from '../test/renderWithRouter';
import api from '../services/api';
import Notificaciones from './Notificaciones';

const mention = {
  id: 901,
  item_id: 41,
  tipo: 'chat.sales_order',
  mensaje: 'Ana te mencionó en la venta N° 41: ¿lo ves?',
  leida: false,
  severidad: 'INFO',
  estado: 'PENDIENTE',
  fecha_creacion: '2026-12-23T18:42:00Z',
};
const group = {
  item_id: 41,
  tipo: mention.tipo,
  count: 1,
  primera_fecha: mention.fecha_creacion,
  ultima_fecha: mention.fecha_creacion,
  notificacion_reciente: mention,
  notificaciones_ids: [901],
};

beforeEach(() => {
  api.get.mockImplementation((url) => {
    const answers = { '/notificaciones/agrupadas': [group], '/notificaciones': [mention], '/notificaciones/total': { total: 1 } };
    return Promise.resolve({ data: answers[url] ?? { no_leidas: 1, no_leidas_por_familia: {} } });
  });
});

it('links the mention to its sale', async () => {
  renderWithRouter(<Notificaciones />);
  expect(await screen.findByRole('link', { name: /Ana te mencionó/ })).toHaveAttribute('href', '/ventas-fuera-pedidos?venta=41');
});

it.each(['odoo.factura_sin_respuesta', 'odoo.factura_inesperada'])('links a notice of an invoice (%s) to its sale', async (tipo) => {
  const aviso = { ...mention, tipo, mensaje: 'No sabemos si se emitió la factura' };
  api.get.mockImplementation((url) => {
    const grupo = { ...group, tipo: aviso.tipo, notificacion_reciente: aviso };
    const answers = { '/notificaciones/agrupadas': [grupo], '/notificaciones': [aviso], '/notificaciones/total': { total: 1 } };
    return Promise.resolve({ data: answers[url] ?? { no_leidas: 1, no_leidas_por_familia: {} } });
  });
  renderWithRouter(<Notificaciones />);
  expect(await screen.findByRole('link', { name: /No sabemos si se emitió/ })).toHaveAttribute('href', '/ventas-fuera-pedidos?venta=41');
});
