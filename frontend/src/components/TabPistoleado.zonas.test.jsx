/** A scan that would give the label to a logistics that does not do its zone asks first, once, and the reader stays ready. */
import { beforeEach, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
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

const ID = 'MAN_20261229_1';
const ASK = { code: 'FUERA_DE_ZONA', message: 'Elite Demo no hace Cañuelas (CP 1814).', logistica: 'Elite Demo', zona: 'Cañuelas (CP 1814)' };
const SCANNED = { ok: true, shipping_id: ID, receiver_name: 'Persona Demo', logistica_asignada: true };
const reader = () => screen.getByRole('textbox');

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

async function scan() {
  api.post.mockRejectedValueOnce({ response: { status: 422, data: { error: ASK } } });
  render(<TabPistoleado operador={OPERATOR} />);
  const user = userEvent.setup();
  await user.type(await screen.findByRole('textbox'), `${ID}{Enter}`);
  const question = await screen.findByRole('alertdialog', { name: 'Elite Demo no hace Cañuelas (CP 1814)' });
  expect(question).toHaveTextContent(ID);
  return { user, question };
}

it('"Asignar igual" scans it, and the reader is ready for the next one', async () => {
  const { user, question } = await scan();
  api.post.mockResolvedValueOnce({ data: SCANNED });
  await user.click(within(question).getByRole('button', { name: 'Asignar igual' }));
  expect(await screen.findByText(/\[ASIGNADA\]/)).toBeVisible();
  expect(api.post).toHaveBeenCalledTimes(2);
  expect(api.post.mock.calls[1][1]).toEqual({ ...api.post.mock.calls[0][1], asignar_igual: true });
  await waitFor(() => expect(reader()).toHaveFocus());
});

it('cancelled, it is not assigned and says so', async () => {
  const { user, question } = await scan();
  await user.click(within(question).getByRole('button', { name: 'No asignar' }));
  expect(await screen.findByText(`${ID}: no se asignó ni se pistoleó. Elite Demo no hace Cañuelas (CP 1814).`)).toBeVisible();
  expect(api.post).toHaveBeenCalledTimes(1);
  await waitFor(() => expect(reader()).toHaveFocus());
});

it('what the reader sends while the question is open answers nothing', async () => {
  const { user, question } = await scan();
  await waitFor(() => expect(question.contains(document.activeElement)).toBe(true));
  await user.keyboard('MAN_20261229_2{Enter}');
  expect(question).toBeInTheDocument();
  expect(api.post).toHaveBeenCalledTimes(1);
});
