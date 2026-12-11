/**
 * CRM → Oportunidades (D4b pipeline, PR 4 frontend, contract of feat/crm-oportunidades @8de9d373b): a board with one
 * column per stage (crm_etapas order), cards dragged between stages, the probability editable on the card, the
 * weighted total of the open ones per seller, and a modal to load or edit one with its history. Mocked API; invented
 * companies, sellers and amounts.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import api from '../services/api';
import CrmOportunidades from './CrmOportunidades';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
const perms = vi.hoisted(() => ({ granted: [] }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => perms.granted.includes(code) }),
}));
// dnd-kit needs real pointer geometry: the test keeps the board's onDragEnd and calls it like a drop would.
const dnd = vi.hoisted(() => ({ onDragEnd: null }));
vi.mock('@dnd-kit/core', async (importOriginal) => {
  const real = await importOriginal();
  return {
    ...real,
    DndContext: ({ onDragEnd, children }) => {
      dnd.onDragEnd = onDragEnd;
      return children;
    },
  };
});

const ETAPAS = [
  { id: 2, nombre: 'Cotizado', orden: 20, probabilidad: 40, resultado: 'abierta', activa: true },
  { id: 1, nombre: 'Contacto', orden: 10, probabilidad: 10, resultado: 'abierta', activa: true },
  { id: 3, nombre: 'Negociación', orden: 30, probabilidad: 70, resultado: 'abierta', activa: true },
  { id: 4, nombre: 'Ganado', orden: 40, probabilidad: 100, resultado: 'ganada', activa: true },
  { id: 5, nombre: 'Viejo', orden: 50, probabilidad: 20, resultado: 'abierta', activa: false },
  { id: 6, nombre: 'Sin uso', orden: 60, probabilidad: 5, resultado: 'abierta', activa: false },
];
const op = (extra) => ({
  id: 1,
  usuario_id: 5,
  vendedor: 'Carla Méndez',
  cust_id: null,
  cliente: null,
  empresa: 'Estudio Ficticio SA',
  segmento: 'CORPO',
  categoria: 'Notebooks',
  monto_estimado: 1000000,
  probabilidad: 40,
  monto_ponderado: 400000,
  etapa_id: 2,
  etapa: 'Cotizado',
  estado: 'abierta',
  proxima_accion: 'Llamar para cerrar',
  fecha_proxima_accion: '2026-12-15',
  observaciones: null,
  creado_at: '2026-12-01T12:00:00Z',
  actualizado_at: '2026-12-05T12:00:00Z',
  ...extra,
});
const ITEMS = [
  op(),
  op({ id: 2, empresa: null, cust_id: 48213, cliente: 'Electricidad Quiroga SRL', etapa_id: 1, etapa: 'Contacto', probabilidad: 10, monto_estimado: 500000, monto_ponderado: 50000 }),
  op({ id: 3, usuario_id: 7, vendedor: 'Beto Sosa', empresa: 'Colegio Inventado', etapa_id: 3, etapa: 'Negociación', probabilidad: 70, monto_estimado: 2000000, monto_ponderado: 1400000 }),
  op({ id: 4, empresa: 'Ya Cerrado SRL', etapa_id: 4, etapa: 'Ganado', estado: 'ganada', probabilidad: 100, monto_estimado: 300000, monto_ponderado: 300000 }),
  op({ id: 5, empresa: 'Quedó Atrás SA', etapa_id: 5, etapa: 'Viejo', probabilidad: 20, monto_estimado: 100000, monto_ponderado: 20000 }),
];
// The sellers come from GET /crm/vendedores (crm.ver_equipo): Ana has no opportunity yet and is still offered.
const VENDEDORES = [
  { usuario_id: 9, nombre: 'Ana Ruiz' },
  { usuario_id: 7, nombre: 'Beto Sosa' },
  { usuario_id: 5, nombre: 'Carla Méndez' },
];
const falla = (status, message) => Object.assign(new Error(String(status)), { response: { status, data: { error: { code: 'x', message } } } });

beforeEach(() => {
  perms.granted = ['crm.oportunidades'];
  for (const fn of [api.get, api.post, api.put]) fn.mockReset();
  dnd.onDragEnd = null;
  api.get.mockImplementation((url) => {
    if (url === '/crm/etapas') return Promise.resolve({ data: { etapas: ETAPAS } });
    if (url === '/crm/oportunidades') return Promise.resolve({ data: { items: ITEMS } });
    if (url === '/crm/vendedores') return Promise.resolve({ data: { items: VENDEDORES } });
    if (url === '/crm/clientes') return Promise.resolve({ data: { items: [{ cust_id: 48213, nombre: 'Electricidad Quiroga SRL', ciudad: 'Rosario' }] } });
    if (url === '/crm/oportunidades/1')
      return Promise.resolve({
        data: {
          ...op(),
          historial: [
            { etapa: 'Cotizado', probabilidad: 40, monto_estimado: 1000000, proxima_accion: 'Llamar para cerrar', fecha_proxima_accion: '2026-12-15', usuario_id: 5, creado_at: '2026-12-05T12:00:00Z' },
            { etapa: 'Contacto', probabilidad: 10, monto_estimado: 800000, proxima_accion: null, fecha_proxima_accion: null, usuario_id: 5, creado_at: '2026-12-01T12:00:00Z' },
          ],
          ultimo_contacto: '2026-12-04T15:00:00Z',
          ultimo_contacto_canal: 'whatsapp',
          dias_sin_contacto: 5,
        },
      });
    return Promise.reject(falla(404, url));
  });
});

const pagina = (ruta = '/crm/oportunidades') =>
  render(
    <MemoryRouter initialEntries={[ruta]}>
      <CrmOportunidades />
    </MemoryRouter>,
  );
const columna = (nombre) => screen.findByRole('region', { name: new RegExp(`^Etapa ${nombre}`) });
const tarjeta = (nombre) => screen.findByRole('article', { name: nombre });
const soltar = (opId, etapaId) => act(() => dnd.onDragEnd({ active: { id: `op-${opId}` }, over: etapaId ? { id: `etapa-${etapaId}` } : null }));

describe('CrmOportunidades — board', () => {
  it('shows one column per active stage in funnel order, and an inactive one only while it holds opportunities', async () => {
    pagina();
    await columna('Contacto');
    const nombres = screen.getAllByRole('region', { name: /^Etapa / }).map((r) => r.getAttribute('aria-label'));
    expect(nombres).toEqual(['Etapa Contacto', 'Etapa Cotizado', 'Etapa Negociación', 'Etapa Ganado', 'Etapa Viejo (inactiva)']);
    expect(within(await columna('Cotizado')).getByRole('article', { name: 'Estudio Ficticio SA' })).toBeInTheDocument();
    const quiroga = within(await columna('Contacto')).getByRole('article', { name: 'Electricidad Quiroga SRL' });
    expect(quiroga).toHaveTextContent('$ 500.000');
    expect(quiroga).toHaveTextContent('Ponderado $ 50.000');
  });

  it('dragging a card to another stage saves it and takes the probability the server answers', async () => {
    api.put.mockResolvedValueOnce({ data: { ...op(), etapa_id: 3, etapa: 'Negociación', probabilidad: 70, monto_ponderado: 700000, historial: [] } });
    pagina();
    await tarjeta('Estudio Ficticio SA');
    await soltar(1, 3);
    expect(api.put).toHaveBeenCalledWith('/crm/oportunidades/1', { etapa_id: 3 });
    const movida = within(await columna('Negociación')).getByRole('article', { name: 'Estudio Ficticio SA' });
    expect(within(movida).getByRole('spinbutton', { name: 'Probabilidad de Estudio Ficticio SA' })).toHaveValue(70);
    expect(within(await columna('Cotizado')).queryByRole('article', { name: 'Estudio Ficticio SA' })).toBeNull();
  });

  it('dropping on the same stage, an inactive one or outside the board saves nothing', async () => {
    pagina();
    await tarjeta('Estudio Ficticio SA');
    await soltar(1, 2);
    await soltar(1, 5);
    await soltar(1, null);
    expect(api.put).not.toHaveBeenCalled();
  });

  it('a refused move leaves the card where it was and says why', async () => {
    api.put.mockRejectedValueOnce(falla(422, 'La etapa no existe o está inactiva'));
    pagina();
    await tarjeta('Estudio Ficticio SA');
    await soltar(1, 3);
    expect(await screen.findByRole('alert')).toHaveTextContent('La etapa no existe o está inactiva');
    expect(within(await columna('Cotizado')).getByRole('article', { name: 'Estudio Ficticio SA' })).toBeInTheDocument();
  });

  it('the probability is edited on the card and the weighted amount follows the answer', async () => {
    api.put.mockResolvedValueOnce({ data: { ...op(), probabilidad: 65, monto_ponderado: 650000, historial: [] } });
    const user = userEvent.setup();
    pagina();
    const campo = within(await tarjeta('Estudio Ficticio SA')).getByRole('spinbutton', { name: 'Probabilidad de Estudio Ficticio SA' });
    await user.clear(campo);
    await user.type(campo, '65{enter}');
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/crm/oportunidades/1', { probabilidad: 65 }));
    expect(await tarjeta('Estudio Ficticio SA')).toHaveTextContent('Ponderado $ 650.000');
  });

  it('an out-of-range probability is not sent and goes back', async () => {
    const user = userEvent.setup();
    pagina();
    const campo = within(await tarjeta('Estudio Ficticio SA')).getByRole('spinbutton', { name: 'Probabilidad de Estudio Ficticio SA' });
    await user.clear(campo);
    await user.type(campo, '140');
    await user.tab();
    expect(api.put).not.toHaveBeenCalled();
    expect(campo).toHaveValue(40);
  });

  it('a refused probability goes back to the saved one and says why', async () => {
    api.put.mockRejectedValueOnce(falla(422, 'Probabilidad inválida'));
    const user = userEvent.setup();
    pagina();
    const campo = within(await tarjeta('Estudio Ficticio SA')).getByRole('spinbutton', { name: 'Probabilidad de Estudio Ficticio SA' });
    await user.clear(campo);
    await user.type(campo, '65{enter}');
    expect(await screen.findByRole('alert')).toHaveTextContent('Probabilidad inválida');
    await waitFor(() => expect(campo).toHaveValue(40));
  });
});

describe('CrmOportunidades — totals and sellers', () => {
  it('adds up the weighted amount of the open opportunities per seller', async () => {
    perms.granted = ['crm.oportunidades', 'crm.ver_equipo'];
    pagina();
    const totales = await screen.findByRole('table', { name: 'Ponderado por vendedor' });
    const filas = within(totales).getAllByRole('row').slice(1).map((r) => r.textContent);
    // Carla: 400.000 + 50.000 + 20.000 (the won one is out); Beto: 1.400.000.
    expect(filas).toEqual(['Beto Sosa1$ 1.400.000', 'Carla Méndez3$ 470.000', 'Total4$ 1.870.000']);
  });

  it('two sellers with the same name get a row each', async () => {
    perms.granted = ['crm.oportunidades', 'crm.ver_equipo'];
    const mismos = [op(), op({ id: 8, usuario_id: 9, empresa: 'Otro Estudio SA', monto_ponderado: 100000 })];
    const base = api.get.getMockImplementation();
    api.get.mockImplementation((url, config) => (url === '/crm/oportunidades' ? Promise.resolve({ data: { items: mismos } }) : base(url, config)));
    pagina();
    const totales = await screen.findByRole('table', { name: 'Ponderado por vendedor' });
    const filas = within(totales).getAllByRole('row').slice(1).map((r) => r.textContent);
    expect(filas).toEqual(['Carla Méndez1$ 400.000', 'Carla Méndez1$ 100.000', 'Total2$ 500.000']);
  });

  it('a new one outside the chosen seller is saved but not put on the board', async () => {
    perms.granted = ['crm.oportunidades', 'crm.ver_equipo'];
    api.post.mockResolvedValueOnce({ status: 201, data: { ...op({ id: 9, empresa: 'Fuera Del Filtro SA', etapa_id: 1, etapa: 'Contacto' }), historial: [] } });
    const user = userEvent.setup();
    pagina();
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Vendedor' }), '7');
    await waitFor(() => expect(api.get).toHaveBeenLastCalledWith('/crm/oportunidades', { params: { usuario_id: 7 } }));
    await user.click(screen.getByRole('button', { name: 'Nueva oportunidad' }));
    const modal = (await screen.findByRole('heading', { name: 'Nueva oportunidad' })).closest('.modal-tesla');
    await user.type(within(modal).getByLabelText('Empresa'), 'Fuera Del Filtro SA');
    await user.selectOptions(within(modal).getByLabelText('Segmento'), 'CF');
    await user.type(within(modal).getByLabelText('Monto estimado'), '250000');
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Oportunidad cargada');
    expect(screen.queryByRole('article', { name: 'Fuera Del Filtro SA' })).toBeNull();
  });

  it('with crm.ver_equipo the board can show one seller, any of /crm/vendedores', async () => {
    perms.granted = ['crm.oportunidades', 'crm.ver_equipo'];
    const user = userEvent.setup();
    pagina();
    const filtro = await screen.findByRole('combobox', { name: 'Vendedor' });
    await waitFor(() => expect(within(filtro).getAllByRole('option').map((o) => o.textContent)).toEqual(['Todos', 'Ana Ruiz', 'Beto Sosa', 'Carla Méndez']));
    await user.selectOptions(filtro, '7');
    await waitFor(() => expect(api.get).toHaveBeenLastCalledWith('/crm/oportunidades', { params: { usuario_id: 7 } }));
  });

  // The cliente ficha and the WhatsApp panel link here with ?cliente=<cust_id> (buscar's open opportunities badge).
  it('?cliente= shows that customer only, and the filter can be dropped', async () => {
    function Ubicacion() {
      return <output aria-label="ubicacion">{useLocation().search}</output>;
    }
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={['/crm/oportunidades?cliente=48213']}>
        <CrmOportunidades />
        <Ubicacion />
      </MemoryRouter>,
    );
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/crm/oportunidades', { params: { cust_id: 48213 } }));
    expect(await screen.findByText('Solo Electricidad Quiroga SRL')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Ver todas' }));
    await waitFor(() => expect(api.get).toHaveBeenLastCalledWith('/crm/oportunidades', { params: {} }));
    expect(screen.getByLabelText('ubicacion')).not.toHaveTextContent('cliente=');
  });

  it('an invalid ?cliente= is ignored', async () => {
    pagina('/crm/oportunidades?cliente=abc');
    await tarjeta('Estudio Ficticio SA');
    expect(api.get).toHaveBeenCalledWith('/crm/oportunidades', { params: {} });
  });

  it('without crm.ver_equipo there is no seller filter nor seller on the cards', async () => {
    pagina();
    await tarjeta('Estudio Ficticio SA');
    expect(screen.queryByRole('combobox', { name: 'Vendedor' })).toBeNull();
    expect(api.get).toHaveBeenCalledWith('/crm/oportunidades', { params: {} });
    expect(await tarjeta('Estudio Ficticio SA')).not.toHaveTextContent('Carla Méndez');
  });
});

describe('CrmOportunidades — load and edit', () => {
  it('loads a new opportunity for a prospect', async () => {
    api.post.mockResolvedValueOnce({ status: 201, data: { ...op({ id: 9, empresa: 'Nueva Empresa SA', etapa_id: 1, etapa: 'Contacto', probabilidad: 10 }), historial: [] } });
    const user = userEvent.setup();
    pagina();
    await user.click(await screen.findByRole('button', { name: 'Nueva oportunidad' }));
    const modal = (await screen.findByRole('heading', { name: 'Nueva oportunidad' })).closest('.modal-tesla');
    await user.type(within(modal).getByLabelText('Empresa'), 'Nueva Empresa SA');
    await user.selectOptions(within(modal).getByLabelText('Segmento'), 'CF');
    await user.type(within(modal).getByLabelText('Monto estimado'), '250000');
    expect(within(modal).getByLabelText('Etapa')).toHaveValue('1');
    expect(within(modal).queryByRole('option', { name: /Viejo/ })).toBeNull();
    await user.type(within(modal).getByLabelText('Próxima acción'), 'Mandar cotización');
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/crm/oportunidades', {
        empresa: 'Nueva Empresa SA',
        segmento: 'CF',
        monto_estimado: 250000,
        etapa_id: 1,
        proxima_accion: 'Mandar cotización',
      }),
    );
    expect(within(await columna('Contacto')).getByRole('article', { name: 'Nueva Empresa SA' })).toBeInTheDocument();
  });

  it('loads one for a GBP customer picked from /crm/clientes', async () => {
    api.post.mockResolvedValueOnce({ status: 201, data: { ...op({ id: 9, empresa: null, cust_id: 48213, cliente: 'Electricidad Quiroga SRL', etapa_id: 1, etapa: 'Contacto' }), historial: [] } });
    const user = userEvent.setup();
    pagina();
    await user.click(await screen.findByRole('button', { name: 'Nueva oportunidad' }));
    const modal = (await screen.findByRole('heading', { name: 'Nueva oportunidad' })).closest('.modal-tesla');
    await user.click(within(modal).getByRole('radio', { name: 'Cliente' }));
    await user.type(within(modal).getByRole('searchbox', { name: 'Buscar cliente' }), 'quir');
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/crm/clientes', { params: { q: 'quir' } }));
    await user.click(await within(modal).findByRole('button', { name: /Electricidad Quiroga SRL/ }));
    expect(within(modal).getByText('Cliente: Electricidad Quiroga SRL (48213)')).toBeInTheDocument();
    await user.selectOptions(within(modal).getByLabelText('Segmento'), 'CORPO');
    await user.type(within(modal).getByLabelText('Monto estimado'), '90000');
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/crm/oportunidades', { cust_id: 48213, segmento: 'CORPO', monto_estimado: 90000, etapa_id: 1 }));
  });

  it('with crm.ver_equipo a new one can be assigned to another seller', async () => {
    perms.granted = ['crm.oportunidades', 'crm.ver_equipo'];
    api.post.mockResolvedValueOnce({ status: 201, data: { ...op({ id: 9, usuario_id: 9, vendedor: 'Ana Ruiz', empresa: 'Otra SA', etapa_id: 1, etapa: 'Contacto' }), historial: [] } });
    const user = userEvent.setup();
    pagina();
    await user.click(await screen.findByRole('button', { name: 'Nueva oportunidad' }));
    const modal = (await screen.findByRole('heading', { name: 'Nueva oportunidad' })).closest('.modal-tesla');
    await user.type(within(modal).getByLabelText('Empresa'), 'Otra SA');
    await user.selectOptions(within(modal).getByLabelText('Segmento'), 'CF');
    await user.type(within(modal).getByLabelText('Monto estimado'), '1000');
    await user.selectOptions(within(modal).getByLabelText('Vendedor a cargo'), '9');
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/crm/oportunidades', { empresa: 'Otra SA', segmento: 'CF', monto_estimado: 1000, etapa_id: 1, usuario_id: 9 }),
    );
  });

  it('without crm.ver_equipo there is no seller to pick and no sellers list is asked', async () => {
    const user = userEvent.setup();
    pagina();
    await user.click(await screen.findByRole('button', { name: 'Nueva oportunidad' }));
    const modal = (await screen.findByRole('heading', { name: 'Nueva oportunidad' })).closest('.modal-tesla');
    expect(within(modal).queryByLabelText('Vendedor a cargo')).toBeNull();
    expect(api.get).not.toHaveBeenCalledWith('/crm/vendedores');
  });

  it('opens one with its history and last contact, and saves only what changed', async () => {
    api.put.mockResolvedValueOnce({ data: { ...op({ monto_estimado: 1200000, monto_ponderado: 480000 }), historial: [] } });
    const user = userEvent.setup();
    pagina();
    await user.click(within(await tarjeta('Estudio Ficticio SA')).getByRole('button', { name: 'Abrir Estudio Ficticio SA' }));
    const modal = (await screen.findByRole('heading', { name: 'Estudio Ficticio SA' })).closest('.modal-tesla');
    expect(await within(modal).findByText(/5 días sin contacto/)).toBeInTheDocument();
    const historial = within(modal).getByRole('list', { name: 'Historial' });
    expect(within(historial).getAllByRole('listitem')).toHaveLength(2);
    const monto = within(modal).getByLabelText('Monto estimado');
    await user.clear(monto);
    await user.type(monto, '1200000');
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/crm/oportunidades/1', { monto_estimado: 1200000 }));
    expect(await tarjeta('Estudio Ficticio SA')).toHaveTextContent('Ponderado $ 480.000');
  });

  it('editing one, an emptied company or probability cannot be saved', async () => {
    const user = userEvent.setup();
    pagina();
    await user.click(within(await tarjeta('Estudio Ficticio SA')).getByRole('button', { name: 'Abrir Estudio Ficticio SA' }));
    const modal = (await screen.findByRole('heading', { name: 'Estudio Ficticio SA' })).closest('.modal-tesla');
    const guardarBoton = within(modal).getByRole('button', { name: 'Guardar' });
    const empresa = within(modal).getByLabelText('Empresa');
    await user.clear(empresa);
    expect(guardarBoton).toBeDisabled();
    await user.type(empresa, 'Estudio Ficticio SA');
    const probabilidad = within(modal).getByLabelText('Probabilidad (%)');
    await user.clear(probabilidad);
    expect(guardarBoton).toBeDisabled();
    expect(api.put).not.toHaveBeenCalled();
  });
});
