/** The label of an annulled sale is refused, and the depot reads why (the shipments of ventas por fuera). */
import { beforeEach, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../services/api';
import TabPistoleado from './TabPistoleado';

vi.mock('../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));

const STATS = {
  total_etiquetas: 4,
  pistoleadas: 1,
  pendientes: 3,
  porcentaje: 25,
  en_preparacion: 0,
  por_caja: {},
  por_operador: {},
};
const OPERATOR = { operadorActivo: { id: 1, nombre: 'Operador Demo' } };

async function scan(status, error) {
  api.post.mockRejectedValue({ response: { status, data: { error } } });
  render(<TabPistoleado operador={OPERATOR} />);
  const user = userEvent.setup();
  await user.type(await screen.findByRole('textbox'), 'MAN_20261229_1{Enter}');
}

beforeEach(() => {
  vi.clearAllMocks();
  sessionStorage.setItem('pistoleado_logisticaId', '"3"');
  sessionStorage.setItem('pistoleado_cajaActiva', '"CAJA 1"');
  sessionStorage.setItem('pistoleado_ttsEnabled', 'false');
  sessionStorage.removeItem('pistoleado_scanLog');
  api.get.mockImplementation((url) =>
    Promise.resolve({ data: url === '/logisticas' ? [{ id: 3, nombre: 'Logística Demo', activa: true }] : STATS }),
  );
});

it('says that the sale was annulled, as the server tells it', async () => {
  const message = 'Venta N° 53 anulada: el paquete MAN_20261229_1 no se despacha. Separalo.';
  await scan(410, { code: 'VENTA_ANULADA', message });
  expect(await screen.findByText(message)).toBeVisible();
  expect(api.post).toHaveBeenCalledTimes(1);
});

it('one already scanned reads as before', async () => {
  await scan(409, { code: 'YA_PISTOLEADA', pistoleado_por: 'Otro Demo', pistoleado_caja: 'CAJA 2' });
  expect(await screen.findByText('Ya pistoleada: MAN_20261229_1 por Otro Demo en CAJA 2')).toBeVisible();
});

it('one of a zone the logistics does not do says which, and what to do', async () => {
  const message = 'MAN_20261229_1: Elite Demo no hace Cañuelas (CP 1814). Elegí otra logística.';
  await scan(422, { code: 'FUERA_DE_ZONA', message });
  expect(await screen.findByText(message)).toBeVisible();
  expect(screen.queryByText(/Logística no coincide/)).not.toBeInTheDocument();
});
