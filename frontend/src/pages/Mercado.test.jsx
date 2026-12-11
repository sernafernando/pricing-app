/**
 * Mercado (handoffs/nubimetrics-plan.md PR2): search the whole MercadoLibre market through Nubimetrics; "Sin datos de
 * mercado" with its reason when Nubimetrics is off, out of budget or refuses (owner L7); the admin panel only with
 * `nubimetrics.config`.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import Mercado from './Mercado';
import { nubimetricsAPI } from '../services/api';
import { ESTADO_APAGADO, ESTADO_PRENDIDO, MERCADO_HEX_S } from '../components/mercado/mercadoFixtures';

const permisos = vi.hoisted(() => ({ lista: ['nubimetrics.ver'] }));

vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (codigo) => permisos.lista.includes(codigo), cargandoPermisos: false }),
}));

vi.mock('../services/api', () => ({
  nubimetricsAPI: { mercado: vi.fn(), estado: vi.fn(), guardarEstado: vi.fn() },
}));

const rechazo = (status, message) => Object.assign(new Error(message), { response: { status, data: { error: { message } } } });

// The screen inside the app's router, with the product panel of Publicaciones ML as the place its links lead to.
function mostrar() {
  return render(
    <MemoryRouter initialEntries={['/mercado']}>
      <Routes>
        <Route path="/mercado" element={<Mercado />} />
        <Route path="/ml-publicaciones" element={<p>Panel de Publicaciones ML</p>} />
      </Routes>
    </MemoryRouter>,
  );
}

async function buscar(user, titulo = 'hex s', marca = 'Mikrotik') {
  await user.type(screen.getByLabelText('Título'), titulo);
  if (marca) await user.type(screen.getByLabelText('Marca'), marca);
  await user.click(screen.getByRole('button', { name: /buscar/i }));
}

beforeEach(() => {
  vi.clearAllMocks();
  permisos.lista = ['nubimetrics.ver'];
});

describe('Mercado', () => {
  it('opens with the search a product link brings (?titulo&marca&categoria), without asking until Buscar', () => {
    window.history.pushState({}, '', '/mercado?titulo=hex+s&marca=MIKROTIK&categoria=MLA430901');
    try {
      mostrar();
      expect(screen.getByLabelText(/título/i)).toHaveValue('hex s');
      expect(screen.getByLabelText(/marca/i)).toHaveValue('MIKROTIK');
      expect(screen.getByLabelText(/categoría/i)).toHaveValue('MLA430901');
      expect(nubimetricsAPI.mercado).not.toHaveBeenCalled();
    } finally {
      window.history.pushState({}, '', '/');
    }
  });

  it('searches title + brand and shows the model summary and the listings, labeled approximate', async () => {
    nubimetricsAPI.mercado.mockResolvedValue({ data: MERCADO_HEX_S });
    const user = userEvent.setup();
    mostrar();
    await buscar(user, '  hex s ');

    expect(nubimetricsAPI.mercado).toHaveBeenCalledWith({ titulo: 'hex s', marca: 'Mikrotik' });
    expect(await screen.findByText(/Ventana 1\/11 – 8\/12 \(38 días\)/)).toBeInTheDocument();
    expect(screen.getByText('Aprox.')).toBeInTheDocument();

    const modelos = screen.getByRole('table', { name: 'Resumen por modelo' });
    const hexS = within(modelos).getByText('E60IUGSHEXS2025').closest('tr');
    // 2.32 units/day ≈ 69.6 a month; 88 units in the window; price range; 4 listings, 3 sellers; both EANs.
    expect(hexS).toHaveTextContent('69,6');
    expect(hexS).toHaveTextContent('88');
    expect(hexS).toHaveTextContent(/127\.750.*146\.800/);
    expect(hexS).toHaveTextContent('0691044647308');
    expect(hexS).toHaveTextContent('4752224009753');

    const publicaciones = screen.getByRole('table', { name: 'Publicaciones del mercado' });
    expect(within(publicaciones).getAllByRole('row')).toHaveLength(1 + MERCADO_HEX_S.publicaciones.length);
    expect(within(publicaciones).getAllByText('Catálogo')).toHaveLength(3);
  });

  it('refreshes on demand with actualizar=true', async () => {
    nubimetricsAPI.mercado.mockResolvedValue({ data: MERCADO_HEX_S });
    const user = userEvent.setup();
    mostrar();
    await buscar(user);
    await user.click(await screen.findByRole('button', { name: /actualizar/i }));
    expect(nubimetricsAPI.mercado).toHaveBeenLastCalledWith({ titulo: 'hex s', marca: 'Mikrotik', actualizar: true });
  });

  // The reasons the backend gives (#2522 app/routers/nubimetrics.py, nubimetrics_estado.py).
  it.each([
    [503, 'Nubimetrics no está configurado'],
    [503, 'Nubimetrics está apagado (lo apagó un administrador); las búsquedas ya hechas siguen disponibles'],
    [503, 'Nubimetrics está apagado (se apagó solo y se avisó a los administradores); las búsquedas ya hechas siguen disponibles'],
    [429, 'Se usó el cupo diario de pedidos a Nubimetrics; las búsquedas ya hechas siguen disponibles'],
    [429, 'Se usó el cupo de esta hora de pedidos a Nubimetrics; las búsquedas ya hechas siguen disponibles'],
    [
      429,
      'Nubimetrics limitó las consultas: se apagó la integración y se avisó a los administradores. Las búsquedas ya hechas siguen disponibles',
    ],
    [502, 'Nubimetrics no pudo responder la consulta. Probá de nuevo más tarde; las búsquedas ya hechas siguen disponibles'],
  ])('says "Sin datos de mercado" and why when the API answers %i', async (status, message) => {
    nubimetricsAPI.mercado.mockRejectedValue(rechazo(status, message));
    const user = userEvent.setup();
    mostrar();
    await buscar(user);
    const sinDatos = await screen.findByRole('status');
    expect(sinDatos).toHaveTextContent('Sin datos de mercado');
    expect(sinDatos).toHaveTextContent(message);
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it.each([
    ['a FastAPI validation list in error.message', { error: { message: [{ loc: ['query', 'titulo'], msg: 'String should have at least 2 characters' }] } }, 'String should have at least 2 characters'],
    ['a FastAPI validation list in detail', { detail: [{ loc: ['query', 'categoria'], msg: 'String should match pattern' }] }, 'String should match pattern'],
    ['an object it cannot read', { error: { message: { raro: true } } }, 'Nubimetrics no respondió.'],
  ])('reads %s without crashing', async (_caso, data, esperado) => {
    nubimetricsAPI.mercado.mockRejectedValue(Object.assign(new Error('422'), { response: { status: 422, data } }));
    const user = userEvent.setup();
    mostrar();
    await buscar(user);
    const sinDatos = await screen.findByRole('status');
    expect(sinDatos).toHaveTextContent('Sin datos de mercado');
    expect(sinDatos).toHaveTextContent(esperado);
  });

  it('says "Sin datos de mercado" when the network fails without an answer', async () => {
    nubimetricsAPI.mercado.mockRejectedValue(new Error('Network Error'));
    const user = userEvent.setup();
    mostrar();
    await buscar(user);
    expect(await screen.findByRole('status')).toHaveTextContent('Sin datos de mercado');
  });

  it('says so when the market has no listings for the search', async () => {
    nubimetricsAPI.mercado.mockResolvedValue({ data: { ...MERCADO_HEX_S, publicaciones: [], modelos: [] } });
    const user = userEvent.setup();
    mostrar();
    await buscar(user);
    expect(await screen.findByRole('status')).toHaveTextContent('Nubimetrics no encontró publicaciones');
  });

  it('checks the title and the category before asking', async () => {
    const user = userEvent.setup();
    mostrar();
    await buscar(user, ' x ', '');
    expect(screen.getByRole('alert')).toHaveTextContent('al menos 2 letras');
    await user.clear(screen.getByLabelText('Título'));
    await user.type(screen.getByLabelText('Título'), 'hex s');
    await user.type(screen.getByLabelText('Categoría (opcional)'), 'routers');
    await user.click(screen.getByRole('button', { name: /buscar/i }));
    expect(screen.getByRole('alert')).toHaveTextContent('MLA430901');
    expect(nubimetricsAPI.mercado).not.toHaveBeenCalled();
  });

  it('shows the Nubimetrics panel only with nubimetrics.config', async () => {
    mostrar();
    expect(screen.queryByRole('region', { name: 'Estado de Nubimetrics' })).not.toBeInTheDocument();
    expect(nubimetricsAPI.estado).not.toHaveBeenCalled();
  });
});

describe('Nubimetrics panel (nubimetrics.config)', () => {
  beforeEach(() => {
    permisos.lista = ['nubimetrics.ver', 'nubimetrics.config'];
  });

  it('shows the switch, today and this hour against the budgets, and the requests per day', async () => {
    nubimetricsAPI.estado.mockResolvedValue({ data: ESTADO_PRENDIDO });
    mostrar();
    const panel = await screen.findByRole('region', { name: 'Estado de Nubimetrics' });
    expect(await within(panel).findByText('Prendido')).toBeInTheDocument();
    expect(within(panel).getByText('9 / 100')).toBeInTheDocument();
    expect(within(panel).getByText('3 / 15')).toBeInTheDocument();
    expect(within(panel).getByText('Ninguno todavía')).toBeInTheDocument();
    const uso = within(panel).getByRole('table', { name: 'Pedidos de los últimos 7 días' });
    expect(within(uso).getAllByRole('columnheader')).toHaveLength(7);
    expect(within(uso).getByText('1 con error')).toBeInTheDocument();
    expect(panel).toHaveTextContent('misma cuenta de Nubimetrics');
  });

  it('shows why it turned itself off and the limit Nubimetrics stated, and turns it back on', async () => {
    nubimetricsAPI.estado.mockResolvedValue({ data: ESTADO_APAGADO });
    nubimetricsAPI.guardarEstado.mockResolvedValue({ data: { ...ESTADO_APAGADO, activo: true, motivo_apagado: null } });
    const user = userEvent.setup();
    mostrar();
    const panel = await screen.findByRole('region', { name: 'Estado de Nubimetrics' });
    expect(await within(panel).findByText('Apagado')).toBeInTheDocument();
    expect(within(panel).getByText(/Se apagó solo: Nubimetrics limitó/)).toBeInTheDocument();
    expect(within(panel).getByText('60/hour')).toBeInTheDocument();

    await user.click(within(panel).getByRole('button', { name: /prender/i }));
    expect(nubimetricsAPI.guardarEstado).toHaveBeenCalledWith({
      activo: true,
      llamadas_por_dia: 100,
      llamadas_por_hora: 15,
      consultas_por_usuario_hora: 10,
    });
    expect(await within(panel).findByText('Prendido')).toBeInTheDocument();
    expect(within(panel).queryByText(/Se apagó solo/)).not.toBeInTheDocument();
  });

  it('saves the budgets per day and per hour, and refuses values out of range', async () => {
    nubimetricsAPI.estado.mockResolvedValue({ data: ESTADO_PRENDIDO });
    nubimetricsAPI.guardarEstado.mockResolvedValue({ data: { ...ESTADO_PRENDIDO, llamadas_por_dia: 50, llamadas_por_hora: 5 } });
    const user = userEvent.setup();
    mostrar();
    const panel = await screen.findByRole('region', { name: 'Estado de Nubimetrics' });
    const dia = await within(panel).findByLabelText('Pedidos por día');
    const hora = within(panel).getByLabelText('Pedidos por hora');

    await user.clear(hora);
    await user.type(hora, '0');
    await user.click(within(panel).getByRole('button', { name: /guardar/i }));
    expect(within(panel).getByRole('alert')).toHaveTextContent('de 1 a 1000');
    expect(nubimetricsAPI.guardarEstado).not.toHaveBeenCalled();

    await user.clear(dia);
    await user.type(dia, '50');
    await user.clear(hora);
    await user.type(hora, '5');
    await user.click(within(panel).getByRole('button', { name: /guardar/i }));
    expect(nubimetricsAPI.guardarEstado).toHaveBeenCalledWith({
      activo: true,
      llamadas_por_dia: 50,
      llamadas_por_hora: 5,
      consultas_por_usuario_hora: 10,
    });
  });

  it('saves the new searches each user may make an hour, and refuses values out of range', async () => {
    nubimetricsAPI.estado.mockResolvedValue({ data: ESTADO_PRENDIDO });
    nubimetricsAPI.guardarEstado.mockResolvedValue({ data: { ...ESTADO_PRENDIDO, consultas_por_usuario_hora: 4 } });
    const user = userEvent.setup();
    mostrar();
    const panel = await screen.findByRole('region', { name: 'Estado de Nubimetrics' });
    const porUsuario = await within(panel).findByLabelText('Búsquedas nuevas por usuario por hora');
    expect(porUsuario).toHaveValue(10);

    await user.clear(porUsuario);
    await user.type(porUsuario, '1001');
    await user.click(within(panel).getByRole('button', { name: /guardar/i }));
    expect(within(panel).getByRole('alert')).toHaveTextContent('por usuario de 1 a 1000');
    expect(nubimetricsAPI.guardarEstado).not.toHaveBeenCalled();

    await user.clear(porUsuario);
    await user.type(porUsuario, '4');
    await user.click(within(panel).getByRole('button', { name: /guardar/i }));
    expect(nubimetricsAPI.guardarEstado).toHaveBeenCalledWith({
      activo: true,
      llamadas_por_dia: 100,
      llamadas_por_hora: 15,
      consultas_por_usuario_hora: 4,
    });
    expect(await within(panel).findByDisplayValue('4')).toBeInTheDocument();
  });

  it('says when the panel cannot be read, without breaking the search', async () => {
    nubimetricsAPI.estado.mockRejectedValue(rechazo(500, 'Error interno'));
    mostrar();
    const panel = await screen.findByRole('region', { name: 'Estado de Nubimetrics' });
    expect(await within(panel).findByText('Error interno')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /buscar/i })).toBeEnabled();
  });
});

describe('Mercado: what we sell and what we do not (use (a))', () => {
  const filaDe = (tabla, texto) => within(tabla).getByText(texto).closest('tr');

  it('says per model whether we sell it, linking ours to its product in Publicaciones ML', async () => {
    permisos.lista = ['nubimetrics.ver', 'productos.ver'];
    nubimetricsAPI.mercado.mockResolvedValue({ data: MERCADO_HEX_S });
    const user = userEvent.setup();
    mostrar();
    await buscar(user);

    const modelos = await screen.findByRole('table', { name: 'Resumen por modelo' });
    const nuestro = within(filaDe(modelos, 'E60IUGSHEXS2025')).getByRole('link', { name: /Lo vendemos/ });
    expect(nuestro).toHaveAttribute('href', '/ml-publicaciones?vista=producto&prod=455');
    expect(nuestro).toHaveAttribute('title', 'ROUTER MIKROTIK HEX S');
    expect(within(filaDe(modelos, 'RB5009UGSIN')).getByText('No lo vendemos')).toBeInTheDocument();
    expect(screen.getByText('1 de 2 modelos no los vendemos')).toBeInTheDocument();
  });

  it('opens our product inside the app, without reloading the page', async () => {
    permisos.lista = ['nubimetrics.ver', 'productos.ver'];
    nubimetricsAPI.mercado.mockResolvedValue({ data: MERCADO_HEX_S });
    const user = userEvent.setup();
    mostrar();
    await buscar(user);

    await user.click(await screen.findByRole('link', { name: /Lo vendemos/ }));

    expect(screen.getByText('Panel de Publicaciones ML')).toBeInTheDocument();
  });

  it('says so when the filter leaves no model because we sell them all', async () => {
    const todosNuestros = {
      ...MERCADO_HEX_S,
      modelos: MERCADO_HEX_S.modelos.map((m, i) => ({
        ...m,
        nuestro: m.nuestro || { item_id: 900 + i, codigo: `77900000000${i}`, descripcion: null },
      })),
    };
    nubimetricsAPI.mercado.mockResolvedValue({ data: todosNuestros });
    const user = userEvent.setup();
    mostrar();
    await buscar(user);
    await screen.findByRole('table', { name: 'Resumen por modelo' });

    await user.click(screen.getByRole('checkbox', { name: 'Solo los que no vendemos' }));

    expect(screen.getByText('Vendemos todos los modelos de esta búsqueda.')).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Resumen por modelo' })).not.toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Publicaciones del mercado' })).not.toBeInTheDocument();
  });

  it('when no model can be matched to ours it says it could not tell, never that we do not sell them', async () => {
    const sinLeer = { ...MERCADO_HEX_S, modelos: MERCADO_HEX_S.modelos.map((m) => ({ ...m, nuestro: null })) };
    nubimetricsAPI.mercado.mockResolvedValue({ data: sinLeer });
    const user = userEvent.setup();
    mostrar();
    await buscar(user);

    const modelos = await screen.findByRole('table', { name: 'Resumen por modelo' });
    expect(within(modelos).getAllByText('No pudimos saber cuáles vendemos')).toHaveLength(2);
    expect(within(modelos).queryByText('No lo vendemos')).not.toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: 'Solo los que no vendemos' })).not.toBeInTheDocument();
  });

  it('without access to Productos it says we sell it, with our code, but links nowhere', async () => {
    nubimetricsAPI.mercado.mockResolvedValue({ data: MERCADO_HEX_S });
    const user = userEvent.setup();
    mostrar();
    await buscar(user);

    const modelos = await screen.findByRole('table', { name: 'Resumen por modelo' });
    const fila = filaDe(modelos, 'E60IUGSHEXS2025');
    expect(within(fila).getByText(/Lo vendemos · 691044647308/)).toBeInTheDocument();
    expect(within(fila).queryByRole('link')).not.toBeInTheDocument();
  });

  it('"Solo los que no vendemos" keeps the models we do not sell and their listings', async () => {
    nubimetricsAPI.mercado.mockResolvedValue({ data: MERCADO_HEX_S });
    const user = userEvent.setup();
    mostrar();
    await buscar(user);
    await screen.findByRole('table', { name: 'Resumen por modelo' });

    await user.click(screen.getByRole('checkbox', { name: 'Solo los que no vendemos' }));

    const modelos = screen.getByRole('table', { name: 'Resumen por modelo' });
    expect(within(modelos).queryByText('E60IUGSHEXS2025')).not.toBeInTheDocument();
    expect(within(modelos).getByText('RB5009UGSIN')).toBeInTheDocument();
    const publicaciones = screen.getByRole('table', { name: 'Publicaciones del mercado' });
    expect(within(publicaciones).queryByText(/Hex S/i)).not.toBeInTheDocument();
    expect(within(publicaciones).getByText('Router Mikrotik Rb5009ug+s+in 7 Gbe 1 Puerto 10g Sfp+')).toBeInTheDocument();
    // Asking again is not needed to filter.
    expect(nubimetricsAPI.mercado).toHaveBeenCalledTimes(1);
  });

  it('an answer that does not say what we sell shows neither the column nor the filter', async () => {
    const sinNuestro = {
      ...MERCADO_HEX_S,
      modelos: MERCADO_HEX_S.modelos.map((modelo) => {
        const m = { ...modelo };
        delete m.nuestro;
        return m;
      }),
    };
    nubimetricsAPI.mercado.mockResolvedValue({ data: sinNuestro });
    const user = userEvent.setup();
    mostrar();
    await buscar(user);

    await screen.findByRole('table', { name: 'Resumen por modelo' });
    expect(screen.queryByText(/lo vendemos/i)).not.toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: 'Solo los que no vendemos' })).not.toBeInTheDocument();
  });
});

describe('Mercado: Por producto | Por categoría (PR6)', () => {
  it('opens on the product search and switches to the category one, keeping the product results', async () => {
    nubimetricsAPI.mercado.mockResolvedValue({ data: MERCADO_HEX_S });
    const user = userEvent.setup();
    mostrar();
    expect(screen.getByRole('tab', { name: 'Por producto' })).toHaveAttribute('aria-selected', 'true');
    await buscar(user);
    await screen.findByRole('table', { name: 'Resumen por modelo' });

    await user.click(screen.getByRole('tab', { name: 'Por categoría' }));
    expect(screen.getByRole('search', { name: 'Buscar categorías' })).toBeInTheDocument();
    expect(screen.queryByRole('search', { name: 'Buscar en el mercado' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: 'Por producto' }));
    expect(screen.getByRole('table', { name: 'Resumen por modelo' })).toBeInTheDocument();
    expect(nubimetricsAPI.mercado).toHaveBeenCalledTimes(1);
  });

  it('opens on categories with ?vista=categorias', () => {
    window.history.pushState({}, '', '/mercado?vista=categorias');
    try {
      mostrar();
      expect(screen.getByRole('tab', { name: 'Por categoría' })).toHaveAttribute('aria-selected', 'true');
    } finally {
      window.history.pushState({}, '', '/');
    }
  });
});
