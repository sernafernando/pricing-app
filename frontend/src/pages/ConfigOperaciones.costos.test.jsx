/**
 * Config Operaciones → Costos Envío: the turbo cost is optional. Empty is stored as empty (null), never as 0 and
 * never as the previous value; a wrong number is refused and nothing is saved.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react';
import ConfigOperaciones from './ConfigOperaciones';
import api from '../services/api';

vi.mock('../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
}));

const LOGISTICAS = [
  { id: 1, nombre: 'Andes', color: null },
  { id: 2, nombre: 'Brisa', color: null },
];
const COSTO_CABA = {
  id: 10, logistica_id: 1, cordon: 'CABA', costo: 1000, costo_turbo: 2500, vigente_desde: '2026-12-01',
};

const openCosts = async (costos = []) => {
  const responses = {
    '/config-operaciones/costos': costos,
    '/logisticas?incluir_inactivas=false': LOGISTICAS,
    '/config-operaciones/lluvia-offset': { tipo: 'fijo', valor: 0 },
  };
  api.get.mockImplementation((url) => Promise.resolve({ data: responses[url] ?? [] }));
  render(<ConfigOperaciones />);
  fireEvent.click(screen.getByRole('button', { name: 'Costos Envío' }));
  await screen.findByText('Andes');
};

// Each cordón cell holds two number fields: the normal cost, then the turbo cost. CABA is the first cell.
const cell = (logistica, cordonIndex = 0) => {
  const fields = within(screen.getByText(logistica).closest('tr')).getAllByRole('spinbutton');
  return { cost: fields[cordonIndex * 2], turbo: fields[cordonIndex * 2 + 1] };
};
const type = (input, value) => fireEvent.change(input, { target: { value } });
// The browser hands over '' for text that is not a number ("5e", "-") and only says so in validity.badInput.
const typeGarbage = (input) => {
  Object.defineProperty(input, 'validity', { configurable: true, value: { badInput: true } });
  type(input, '');
};

const SAVE = [
  ['the row button', () => fireEvent.click(screen.getByRole('button', { name: 'Guardar cambios de Andes' }))],
  ['Guardar todo', () => fireEvent.click(screen.getByRole('button', { name: 'Guardar todos los cambios' }))],
];

describe.each(SAVE)('Costos Envío, saving with %s', (_name, save) => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.post.mockResolvedValue({ data: {} });
  });

  const savedBody = async () => {
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
    expect(api.post.mock.calls[0][0]).toBe('/config-operaciones/costos');
    return api.post.mock.calls[0][1];
  };

  it('saves a first cost with no turbo cost, stored as empty', async () => {
    await openCosts();
    type(cell('Andes').cost, '1500');
    save();
    expect(await savedBody()).toMatchObject({ logistica_id: 1, cordon: 'CABA', costo: 1500, costo_turbo: null });
    expect(screen.queryByText(/Costo turbo inválido/)).not.toBeInTheDocument();
  });

  it('stores an emptied turbo cost as empty, not as the previous one', async () => {
    await openCosts([COSTO_CABA]);
    type(cell('Andes').turbo, '');
    save();
    expect(await savedBody()).toMatchObject({ costo: 1000, costo_turbo: null });
  });

  it('keeps the turbo cost when only the normal cost changes', async () => {
    await openCosts([COSTO_CABA]);
    type(cell('Andes').cost, '1100');
    save();
    expect(await savedBody()).toMatchObject({ costo: 1100, costo_turbo: 2500 });
  });

  it('stores a typed 0 as 0', async () => {
    await openCosts();
    type(cell('Andes').cost, '1500');
    type(cell('Andes').turbo, '0');
    save();
    expect(await savedBody()).toMatchObject({ costo_turbo: 0 });
  });

  it('refuses a negative turbo cost', async () => {
    await openCosts();
    type(cell('Andes').cost, '1500');
    type(cell('Andes').turbo, '-5');
    save();
    expect(await screen.findByText(/^Costo turbo inválido en .*CABA$/)).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('refuses a turbo cost that is not a number, over a stored one', async () => {
    await openCosts([COSTO_CABA]);
    typeGarbage(cell('Andes').turbo);
    save();
    expect(await screen.findByText(/^Costo turbo inválido en .*CABA$/)).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('refuses a turbo cost that is not a number in a cell that never had one', async () => {
    await openCosts();
    type(cell('Andes').cost, '1500');
    typeGarbage(cell('Andes').turbo);
    save();
    expect(await screen.findByText(/^Costo turbo inválido en .*CABA$/)).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
  });
});

describe('Costos Envío, Guardar todo', () => {
  it('saves nothing when a later logística has a wrong turbo cost', async () => {
    vi.clearAllMocks();
    api.post.mockResolvedValue({ data: {} });
    await openCosts();
    type(cell('Andes').cost, '1500');
    type(cell('Brisa').cost, '1600');
    type(cell('Brisa').turbo, '-5');
    fireEvent.click(screen.getByRole('button', { name: 'Guardar todos los cambios' }));
    expect(await screen.findByText('Costo turbo inválido en Brisa — CABA')).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('refuses text that is not a number when it is the only edit of another logística', async () => {
    vi.clearAllMocks();
    api.post.mockResolvedValue({ data: {} });
    await openCosts();
    type(cell('Andes').cost, '1500');
    typeGarbage(cell('Brisa').turbo);
    fireEvent.click(screen.getByRole('button', { name: 'Guardar todos los cambios' }));
    expect(await screen.findByText('Costo turbo inválido en Brisa — CABA')).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
  });
});
