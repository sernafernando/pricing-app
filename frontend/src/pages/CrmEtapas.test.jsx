/**
 * CRM → Etapas del pipeline (`crm.configurar_etapas`, contract of feat/crm-oportunidades @8de9d373b): every stage in
 * funnel order with its default probability and result; edit one (only what changed is sent), add one, deactivate or
 * reactivate one (there is no delete). Mocked API; invented stages.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../services/api';
import CrmEtapas from './CrmEtapas';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));

const ETAPAS = [
  { id: 2, nombre: 'Cotizado', orden: 20, probabilidad: 40, resultado: 'abierta', activa: true },
  { id: 1, nombre: 'Contacto', orden: 10, probabilidad: 10, resultado: 'abierta', activa: true },
  { id: 4, nombre: 'Perdido', orden: 90, probabilidad: 0, resultado: 'perdida', activa: true },
  { id: 5, nombre: 'Viejo', orden: 50, probabilidad: 20, resultado: 'abierta', activa: false },
];
const falla = (status, message) => Object.assign(new Error(String(status)), { response: { status, data: { error: { code: 'x', message } } } });

beforeEach(() => {
  for (const fn of [api.get, api.post, api.put]) fn.mockReset();
  api.get.mockResolvedValue({ data: { etapas: ETAPAS } });
});
const fila = async (nombre) => (await screen.findByDisplayValue(nombre)).closest('tr');

describe('CrmEtapas', () => {
  it('lists every stage in funnel order, inactive ones marked', async () => {
    render(<CrmEtapas />);
    await fila('Contacto');
    const nombres = screen.getAllByRole('textbox', { name: /^Nombre de / }).map((c) => c.value);
    expect(nombres).toEqual(['Contacto', 'Cotizado', 'Viejo', 'Perdido']);
    expect(within(await fila('Viejo')).getByRole('button', { name: 'Reactivar Viejo' })).toBeInTheDocument();
    expect(within(await fila('Perdido')).getByRole('combobox', { name: 'Resultado de Perdido' })).toHaveValue('perdida');
  });

  it('saves only what changed in a stage', async () => {
    api.put.mockResolvedValueOnce({ data: { ...ETAPAS[0], probabilidad: 50 } });
    const user = userEvent.setup();
    render(<CrmEtapas />);
    const cotizado = await fila('Cotizado');
    const prob = within(cotizado).getByRole('spinbutton', { name: 'Probabilidad de Cotizado' });
    await user.clear(prob);
    await user.type(prob, '50');
    await user.click(within(cotizado).getByRole('button', { name: 'Guardar Cotizado' }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/crm/etapas/2', { probabilidad: 50 }));
    expect(await screen.findByRole('status')).toHaveTextContent('Cotizado guardada. La nueva probabilidad vale para las oportunidades que entren desde ahora.');
  });

  it('a stage without changes has nothing to save', async () => {
    render(<CrmEtapas />);
    expect(within(await fila('Cotizado')).getByRole('button', { name: 'Guardar Cotizado' })).toBeDisabled();
  });

  it('deactivates and reactivates a stage', async () => {
    api.put.mockResolvedValueOnce({ data: { ...ETAPAS[1], activa: false } }).mockResolvedValueOnce({ data: { ...ETAPAS[3], activa: true } });
    const user = userEvent.setup();
    render(<CrmEtapas />);
    await user.click(within(await fila('Contacto')).getByRole('button', { name: 'Desactivar Contacto' }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/crm/etapas/1', { activa: false }));
    expect(within(await fila('Contacto')).getByRole('button', { name: 'Reactivar Contacto' })).toBeInTheDocument();
    await user.click(within(await fila('Viejo')).getByRole('button', { name: 'Reactivar Viejo' }));
    await waitFor(() => expect(api.put).toHaveBeenLastCalledWith('/crm/etapas/5', { activa: true }));
  });

  it('adds a stage', async () => {
    api.post.mockResolvedValueOnce({ status: 201, data: { id: 9, nombre: 'Negociación', orden: 30, probabilidad: 70, resultado: 'abierta', activa: true } });
    const user = userEvent.setup();
    render(<CrmEtapas />);
    const nueva = await screen.findByRole('group', { name: 'Nueva etapa' });
    await user.type(within(nueva).getByLabelText('Nombre'), 'Negociación');
    await user.type(within(nueva).getByLabelText('Orden'), '30');
    await user.type(within(nueva).getByLabelText('Probabilidad'), '70');
    await user.click(within(nueva).getByRole('button', { name: 'Agregar' }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/crm/etapas', { nombre: 'Negociación', orden: 30, probabilidad: 70, resultado: 'abierta', activa: true }),
    );
    const nombres = (await screen.findAllByRole('textbox', { name: /^Nombre de / })).map((c) => c.value);
    expect(nombres).toEqual(['Contacto', 'Cotizado', 'Negociación', 'Viejo', 'Perdido']);
    expect(within(nueva).getByLabelText('Nombre')).toHaveValue('');
  });

  it('a refused name says why', async () => {
    api.post.mockRejectedValueOnce(falla(409, 'Ya existe la etapa «Cotizado»'));
    const user = userEvent.setup();
    render(<CrmEtapas />);
    const nueva = await screen.findByRole('group', { name: 'Nueva etapa' });
    await user.type(within(nueva).getByLabelText('Nombre'), 'Cotizado');
    await user.type(within(nueva).getByLabelText('Probabilidad'), '40');
    await user.click(within(nueva).getByRole('button', { name: 'Agregar' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Ya existe la etapa «Cotizado»');
  });
});
