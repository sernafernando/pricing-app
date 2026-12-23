import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { rrhhAPI } from '../../services/api';
import LegajoUnificacion from './LegajoUnificacion';

// CRM D4 PR1b: the legajo's "Vendedor, WhatsApp y Anura" section, against #2555's contract
// (GET/PUT /rrhh/empleados/{id}/unificacion, GET /rrhh/unificacion/opciones). Demo data.

vi.mock('../../services/api', () => ({
  rrhhAPI: { obtenerUnificacion: vi.fn(), opcionesUnificacion: vi.fn(), guardarUnificacion: vi.fn() },
}));

const LEGAJO_OTRO = { empleado_id: 9, legajo: '0012', nombre: 'Pérez, Ana' };

const ACTUAL = {
  empleado_id: 4,
  usuario_id: 31,
  sm_id: 7,
  vendedor: 'GOMEZ JUAN',
  whatsapp: [{ phone_id: 2, label: 'Ventas 2', session: 'ventas-2' }],
  internos: [{ cuenta_id: 501, nombre: 'Recepción (ext. 400)' }],
};

const OPCIONES = {
  vendedores: [
    { sm_id: 7, nombre: 'GOMEZ JUAN' },
    { sm_id: 8, nombre: 'LOPEZ MARIA', legajo: LEGAJO_OTRO },
  ],
  whatsapp: [
    { phone_id: 1, label: 'Ventas 1', session: 'ventas-1', legajo: LEGAJO_OTRO },
    { phone_id: 2, label: 'Ventas 2', session: 'ventas-2', legajo: { empleado_id: 4, legajo: '0004', nombre: 'Gómez, Juan' } },
    { phone_id: 3, label: 'Mostrador', session: 'mostrador' },
  ],
  internos: [
    { cuenta_id: 501, nombre: 'Recepción (ext. 400)', legajo: { empleado_id: 4, legajo: '0004', nombre: 'Gómez, Juan' } },
    { cuenta_id: 502, nombre: 'Ventas2 (ext. 101)' },
    { cuenta_id: 503, nombre: 'Caja (ext. 300)', legajo: LEGAJO_OTRO },
  ],
};

const conflicto = (message) => Object.assign(new Error('409'), { response: { status: 409, data: { error: { message } } } });

const renderSection = (props = {}) =>
  render(<LegajoUnificacion empleadoId={4} puedeUnificar onCrearUsuario={vi.fn()} {...props} />);

const vendedor = () => screen.findByRole('combobox', { name: 'Vendedor del ERP' });
const internos = () => screen.getByRole('group', { name: 'Internos' });
const agregar = () => within(internos()).getByRole('combobox', { name: 'Agregar interno' });
const elegidos = () => within(internos()).getAllByRole('listitem').map((item) => item.firstChild.textContent);
const lineas = () => screen.getByRole('group', { name: 'Líneas de WhatsApp de la empresa' });

describe('LegajoUnificacion (CRM D4 PR1b)', () => {
  beforeEach(() => {
    rrhhAPI.obtenerUnificacion.mockReset().mockResolvedValue({ data: ACTUAL });
    rrhhAPI.opcionesUnificacion.mockReset().mockResolvedValue({ data: OPCIONES });
    rrhhAPI.guardarUnificacion.mockReset().mockImplementation((id, body) => Promise.resolve({ data: { ...ACTUAL, ...body } }));
  });

  it('shows the current links picked, and names who holds each other option', async () => {
    renderSection();

    expect(await vendedor()).toHaveValue('7');
    expect(screen.getByRole('option', { name: 'LOPEZ MARIA — de 0012 Pérez, Ana' })).toBeInTheDocument();
    expect(within(lineas()).getByRole('checkbox', { name: /Ventas 2/ })).toBeChecked();
    expect(within(lineas()).getByRole('checkbox', { name: /Ventas 1.*de 0012 Pérez, Ana/ })).not.toBeChecked();
    expect(within(lineas()).getByRole('checkbox', { name: /Mostrador/ })).not.toBeChecked();
    expect(elegidos()).toEqual(['Recepción (ext. 400)']);
    // The internos left to add, by label: whoever holds one is named, and the ones already chosen are not offered.
    expect(within(agregar()).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Agregar interno…',
      'Ventas2 (ext. 101)',
      'Caja (ext. 300) — de 0012 Pérez, Ana',
    ]);
  });

  it('never shows an interno by its numeric id', async () => {
    renderSection();
    await vendedor();
    for (const id of ['501', '502', '503']) expect(internos()).not.toHaveTextContent(id);
    expect(screen.queryByText(/Cuenta de Anura/)).not.toBeInTheDocument();
  });

  it('adds and removes internos, and saves them all', async () => {
    const user = userEvent.setup();
    renderSection();
    await vendedor();
    await user.selectOptions(agregar(), '502');
    expect(elegidos()).toEqual(['Recepción (ext. 400)', 'Ventas2 (ext. 101)']);
    expect(agregar()).toHaveValue('');
    await user.click(within(internos()).getByRole('button', { name: 'Quitar Recepción (ext. 400)' }));
    expect(elegidos()).toEqual(['Ventas2 (ext. 101)']);
    await user.click(screen.getByRole('button', { name: 'Guardar vínculos' }));

    expect(rrhhAPI.guardarUnificacion).toHaveBeenCalledWith(4, { sm_id: 7, phone_ids: [2], anura_cuenta_ids: [502], mover: false });
  });

  it('a person without internos says so', async () => {
    rrhhAPI.obtenerUnificacion.mockResolvedValue({ data: { ...ACTUAL, internos: [] } });
    renderSection();
    await vendedor();
    expect(within(internos()).getByText('Sin internos')).toBeInTheDocument();
  });

  it('saves the three links in one request', async () => {
    const user = userEvent.setup();
    renderSection();
    await user.selectOptions(await vendedor(), '8');
    await user.click(within(lineas()).getByRole('checkbox', { name: /Mostrador/ }));
    await user.selectOptions(agregar(), '502');
    await user.click(screen.getByRole('button', { name: 'Guardar vínculos' }));

    expect(rrhhAPI.guardarUnificacion).toHaveBeenCalledWith(4, {
      sm_id: 8,
      phone_ids: [2, 3],
      anura_cuenta_ids: [501, 502],
      mover: false,
    });
    expect(await screen.findByRole('status')).toHaveTextContent('Guardado');
  });

  it('a link held by another legajo: the server names the holder and "Mover" saves again taking it', async () => {
    const user = userEvent.setup();
    rrhhAPI.guardarUnificacion.mockRejectedValueOnce(conflicto('La línea Ventas 1 es de 0012 Pérez, Ana'));
    renderSection();
    await vendedor();
    await user.click(within(lineas()).getByRole('checkbox', { name: /Ventas 1/ }));
    await user.click(screen.getByRole('button', { name: 'Guardar vínculos' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('La línea Ventas 1 es de 0012 Pérez, Ana');
    await user.click(screen.getByRole('button', { name: 'Mover y guardar' }));
    expect(rrhhAPI.guardarUnificacion).toHaveBeenLastCalledWith(4, { sm_id: 7, phone_ids: [2, 1], anura_cuenta_ids: [501], mover: true });
    expect(await screen.findByRole('status')).toHaveTextContent('Guardado');
    // The options are read again: the moved line no longer names its old holder.
    expect(rrhhAPI.opcionesUnificacion).toHaveBeenCalledTimes(2);
  });

  it('another rejection shows its message, with no "Mover"', async () => {
    const user = userEvent.setup();
    rrhhAPI.guardarUnificacion.mockRejectedValueOnce({ response: { status: 422, data: { detail: 'Vendedor desconocido' } } });
    renderSection();
    await vendedor();
    await user.click(screen.getByRole('button', { name: 'Guardar vínculos' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Vendedor desconocido');
    expect(screen.queryByRole('button', { name: 'Mover y guardar' })).not.toBeInTheDocument();
  });

  it('a legajo without user: vendedor and lines are off with the reason and "Crear usuario"; internos still work', async () => {
    const user = userEvent.setup();
    const onCrearUsuario = vi.fn();
    rrhhAPI.obtenerUnificacion.mockResolvedValue({ data: { ...ACTUAL, usuario_id: null, sm_id: null, vendedor: null, whatsapp: [] } });
    renderSection({ onCrearUsuario });

    expect(await vendedor()).toBeDisabled();
    for (const box of within(lineas()).getAllByRole('checkbox')) expect(box).toBeDisabled();
    expect(agregar()).toBeEnabled();
    expect(screen.getByText(/necesita un usuario/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Crear usuario' }));
    expect(onCrearUsuario).toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'Guardar vínculos' }));
    expect(rrhhAPI.guardarUnificacion).toHaveBeenCalledWith(4, { sm_id: null, phone_ids: [], anura_cuenta_ids: [501], mover: false });
  });

  it('without rrhh.unificar it shows the same links, every control off and no save', async () => {
    renderSection({ puedeUnificar: false });

    expect(await vendedor()).toHaveValue('7');
    expect(await vendedor()).toBeDisabled();
    expect(within(lineas()).getByRole('checkbox', { name: /Ventas 2/ })).toBeChecked();
    for (const box of within(lineas()).getAllByRole('checkbox')) expect(box).toBeDisabled();
    expect(elegidos()).toEqual(['Recepción (ext. 400)']);
    expect(agregar()).toBeDisabled();
    expect(within(internos()).getByRole('button', { name: 'Quitar Recepción (ext. 400)' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Guardar vínculos' })).not.toBeInTheDocument();
  });

  it('a 403 on read says there is no permission, not the generic read error', async () => {
    rrhhAPI.obtenerUnificacion.mockRejectedValue({ response: { status: 403, data: { detail: 'Sin permiso: rrhh.ver' } } });
    renderSection();
    expect(await screen.findByRole('alert')).toHaveTextContent('No tenés permiso para ver los vínculos del legajo');
    expect(screen.getByRole('alert')).not.toHaveTextContent('No se pudieron leer');
  });

  it('a failed read says so', async () => {
    rrhhAPI.obtenerUnificacion.mockRejectedValue({ response: { status: 500, data: {} } });
    renderSection();
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudieron leer los vínculos del legajo');
  });
});
