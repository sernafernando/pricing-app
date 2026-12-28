/**
 * The "Sigue a la base" checks of a base's variants (owner, 28/12): what changes is shown before confirming, nothing
 * is written until then, the ones that cannot follow say why, and the last change can be undone.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import FichaVariantes from './FichaVariantes';
import { productoSpecsAPI } from '../../services/api';

vi.mock('../../services/api', () => ({
  productoSpecsAPI: { leer: vi.fn(), previaHerencia: vi.fn(), cambiarHerencia: vi.fn(), historialHerencia: vi.fn(), deshacerHerencia: vi.fn() },
}));

const COD = '199271947425';
const INFO = { ram_gb: { unidad: 'GB' }, pantalla_pulgadas: { unidad: 'pulgadas' } };
const variante = (item_id, sufijo, over = {}) => ({
  item_id, codigo: `${COD}-${sufijo}`, sufijo, entendido: true, contradice: false, hereda: false, nombra: [], fijos: [], faltan: [],
  ram_gb: 24, disco_gb: 512, so_nombre: 'Windows', so_edicion: 'Home', ...over,
});
const cambio = (campo, grupo, etiqueta, hoy, nuevo, origen, origen_hoy = 'ml') => ({ campo, grupo, etiqueta, hoy, nuevo, origen, origen_hoy });
const RAM = cambio('ram_gb', 'Memoria', 'Capacidad', 24, 16, 'base', 'manual');
const DISCO = cambio('disco_gb', 'Almacenamiento', 'Capacidad', 512, 1024, 'codigo');
const SISTEMA = cambio('so_nombre', 'Sistema operativo', 'Sistema', 'Windows', 'FreeDOS', 'base');
const EDICION = cambio('so_edicion', 'Sistema operativo', 'Edición', 'Home', null, null);
const VRAM = cambio('gpu_vram_gb', 'Placa de video', 'Memoria', 4, null, 'base');
const PREVIAS = {
  1: { item_id: 1, codigo: `${COD}-1T`, pedida: true, bloqueo: null, cambios: [RAM, DISCO, SISTEMA, EDICION, VRAM] },
  2: { item_id: 2, codigo: `${COD}-WH`, pedida: true, bloqueo: null, cambios: [] },
  3: { item_id: 3, codigo: `${COD}-OB`, pedida: true, bloqueo: 'sin_entender', cambios: [cambio('ram_gb', 'Memoria', 'Capacidad', 24, null, null)] },
  4: { item_id: 4, codigo: `${COD}-24`, pedida: true, bloqueo: 'sobrante', cambios: [] },
};
const specs = (variantes, over = {}) => ({
  item_id: 100, codigo: COD, can_edit: true, variantes,
  campos: [{ campo: 'ram_gb', valor: 16 }, { campo: 'disco_gb', valor: 512 }, { campo: 'so_nombre', valor: 'FreeDOS' }], ...over,
});
const FAMILIA = [variante(1, '1T'), variante(2, 'WH'), variante(3, 'OB', { entendido: false }), variante(4, '24')];
const check = (sufijo) => screen.getByRole('checkbox', { name: `Sigue a la base: ${COD}-${sufijo}` });
const panel = () => screen.getByRole('region', { name: 'Qué va a cambiar' });

beforeEach(() => {
  vi.clearAllMocks();
  productoSpecsAPI.previaHerencia.mockImplementation((_base, ids) =>
    Promise.resolve({ data: { codigo: `c-${ids.join('-')}`, variantes: ids.map((i) => PREVIAS[i]) } }),
  );
  productoSpecsAPI.historialHerencia.mockResolvedValue({ data: [] });
});

const montar = async (variantes = FAMILIA, over = {}) => {
  const onSpecs = vi.fn();
  const onAbrir = vi.fn();
  const datos = specs(variantes, over);
  const vista = render(<FichaVariantes specs={datos} info={INFO} onSpecs={onSpecs} onAbrir={onAbrir} />);
  if (variantes.some((v) => !v.hereda) && datos.can_edit) await waitFor(() => expect(check('1T')).toBeEnabled());
  return { onSpecs, onAbrir, user: userEvent.setup(), vista };
};

describe('the "Sigue a la base" checks', () => {
  it('checking one shows today and after, where it comes from and what is lost, and writes nothing', async () => {
    const { user } = await montar();
    await user.click(check('1T'));

    const cambios = await within(panel()).findAllByRole('term');
    expect(cambios.map((t) => t.parentElement.textContent)).toEqual([
      'Memoria: Capacidad24 GB → 16 GBde la base, pisa lo cargado a mano',
      'Almacenamiento: Capacidad512 GB → 1 TBde su código',
      'Sistema operativo: SistemaWindows → FreeDOSde la base',
      'Sistema operativo: EdiciónHome → sin datoSe pierde: era de otro sistema operativo',
      'Placa de video: Memoria4 GB → sin datoSe pierde: en la base no aplica',
    ]);
    expect(productoSpecsAPI.cambiarHerencia).not.toHaveBeenCalled();

    await user.click(within(panel()).getByRole('button', { name: 'Cancelar' }));
    expect(screen.queryByRole('region', { name: 'Qué va a cambiar' })).not.toBeInTheDocument();
    expect(check('1T')).not.toBeChecked();
  });

  it('the one in the header takes the whole family but the ones that cannot follow, in one confirmation', async () => {
    const nuevas = specs(FAMILIA);
    productoSpecsAPI.cambiarHerencia.mockResolvedValue({ data: nuevas });
    const { user, onSpecs } = await montar();
    await user.click(screen.getByRole('checkbox', { name: 'Todas siguen a la base' }));
    await user.click(await screen.findByRole('button', { name: 'Confirmar 2 variantes' }));

    expect(productoSpecsAPI.cambiarHerencia).toHaveBeenCalledTimes(1);
    expect(productoSpecsAPI.cambiarHerencia).toHaveBeenCalledWith(100, { seguir: [1, 2], dejar: [], codigo: 'c-1-2' });
    await waitFor(() => expect(onSpecs).toHaveBeenCalledWith(nuevas));
  });

  it('a code nobody understands says why and what it would lose, and is loaded by hand', async () => {
    const { user, onAbrir } = await montar();
    expect(check('OB')).toBeDisabled();
    expect(screen.getByText('No se entiende «OB»: perdería Memoria: 24 GB')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: `Cargar a mano ${COD}-OB` }));
    expect(onAbrir).toHaveBeenCalledWith(3);
  });

  it('a leftover says it does not follow the base', async () => {
    await montar();
    expect(check('24')).toBeDisabled();
    expect(screen.getByText('Es un sobrante con FreeDOS: no sigue a la base')).toBeInTheDocument();
  });

  it('unchecking one says it keeps its data and confirms without a preview', async () => {
    productoSpecsAPI.cambiarHerencia.mockResolvedValue({ data: specs(FAMILIA) });
    const { user } = await montar([variante(1, '1T', { hereda: true }), variante(2, 'WH', { hereda: true })]);
    await user.click(check('1T'));
    expect(within(panel()).getByText(/Conserva los datos que tiene/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Confirmar 1 variante' }));
    expect(productoSpecsAPI.cambiarHerencia).toHaveBeenCalledWith(100, { seguir: [], dejar: [1], codigo: null });
    expect(productoSpecsAPI.previaHerencia).not.toHaveBeenCalled();
  });

  it('cannot be confirmed before knowing what changes', async () => {
    const { user } = await montar();
    productoSpecsAPI.previaHerencia.mockRejectedValue({ response: { status: 500 } });
    await user.click(check('1T'));
    expect(await within(panel()).findByRole('alert')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Confirmar 1 variante' })).toBeDisabled();
  });

  it('when what blocks each one could not be read, it is asked again from there', async () => {
    productoSpecsAPI.previaHerencia.mockRejectedValueOnce({ response: { status: 500 } });
    render(<FichaVariantes specs={specs(FAMILIA)} info={INFO} onSpecs={vi.fn()} />);
    const reintentar = await screen.findByRole('button', { name: 'Reintentar' });
    expect(check('1T')).toBeDisabled();
    await userEvent.setup().click(reintentar);
    await waitFor(() => expect(check('1T')).toBeEnabled());
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('when the data changed meanwhile it says so and reads again, keeping what was checked', async () => {
    productoSpecsAPI.cambiarHerencia.mockRejectedValue({ response: { status: 409, data: { detail: 'Los datos cambiaron' } } });
    const nuevas = specs(FAMILIA);
    productoSpecsAPI.leer.mockResolvedValue({ data: nuevas });
    const { user, onSpecs, vista } = await montar();
    await user.click(check('1T'));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Confirmar 1 variante' })).toBeEnabled());
    const antes = productoSpecsAPI.previaHerencia.mock.calls.length;
    await user.click(screen.getByRole('button', { name: 'Confirmar 1 variante' }));

    expect(await screen.findByText('Los datos cambiaron')).toBeInTheDocument();
    await waitFor(() => expect(onSpecs).toHaveBeenCalledWith(nuevas));
    vista.rerender(<FichaVariantes specs={nuevas} info={INFO} onSpecs={onSpecs} />);
    expect(check('1T')).toBeChecked();
    await waitFor(() => expect(productoSpecsAPI.previaHerencia.mock.calls.length).toBeGreaterThan(antes));
  });

  it('who cannot edit the specs sees the checks and cannot change them', async () => {
    productoSpecsAPI.historialHerencia.mockResolvedValue({
      data: [{ id: 7, fecha: '2026-12-28T19:50:00Z', usuario: 'Ana', siguen: [`${COD}-1T`], dejan: [], deshace: false, se_puede_deshacer: true }],
    });
    await montar(FAMILIA, { can_edit: false });
    expect(check('1T')).toBeDisabled();
    expect(screen.getByRole('checkbox', { name: 'Todas siguen a la base' })).toBeDisabled();
    expect(await screen.findByText('28/12/2026 16:50 · Ana')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Deshacer/ })).not.toBeInTheDocument();
  });
});

it('the last change is undone from the history, after asking', async () => {
  const nuevas = specs(FAMILIA);
  productoSpecsAPI.deshacerHerencia.mockResolvedValue({ data: nuevas });
  productoSpecsAPI.historialHerencia.mockResolvedValue({
    data: [
      { id: 7, fecha: '2026-12-28T19:50:00Z', usuario: 'Ana', siguen: [`${COD}-1T`, `${COD}-WH`], dejan: [], deshace: false, se_puede_deshacer: true },
      { id: 6, fecha: '2026-12-28T19:40:00Z', usuario: null, siguen: [], dejan: [`${COD}-1T`], deshace: false, se_puede_deshacer: false },
    ],
  });
  const { user, onSpecs } = await montar();
  const [ultimo, anterior] = await screen.findAllByRole('listitem');
  expect(within(ultimo).getByText('Empezaron a seguir a la base: -1T, -WH')).toBeInTheDocument();
  expect(within(anterior).getByText('Dejó de seguir a la base: -1T')).toBeInTheDocument();
  expect(within(anterior).queryByRole('button')).not.toBeInTheDocument();

  await user.click(within(ultimo).getByRole('button', { name: /Deshacer/ }));
  expect(productoSpecsAPI.deshacerHerencia).not.toHaveBeenCalled();
  await user.click(within(ultimo).getByRole('button', { name: 'Sí, deshacer' }));
  expect(productoSpecsAPI.deshacerHerencia).toHaveBeenCalledWith(100, 7);
  await waitFor(() => expect(onSpecs).toHaveBeenCalledWith(nuevas));
});
