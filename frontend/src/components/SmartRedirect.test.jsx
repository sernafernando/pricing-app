import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import SmartRedirect from './SmartRedirect';

let permisos = new Set();

vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    tienePermiso: (codigo) => permisos.has(codigo),
    tieneAlgunPermiso: (codigos) => codigos.some((c) => permisos.has(c)),
    loading: false,
    initialized: true,
  }),
}));

// The saved personal menu (ODD menu-personal S3): already loaded, no home chosen unless a test sets one.
const menu = { ocultos: [], inicio: null, cargado: true, cargar: vi.fn() };
vi.mock('../store/menuPersonalStore', () => ({
  useMenuPersonalStore: (selector) => selector(menu),
}));

beforeEach(() => {
  menu.ocultos = [];
  menu.inicio = null;
  menu.cargado = true;
  menu.cargar.mockClear();
});

function Donde() {
  const location = useLocation();
  return <div>{`EN ${location.pathname}${location.search}`}</div>;
}

// `desdePricing` tells Fichaje to use Pricing's login (FichajeMobile.jsx).
function Fichaje() {
  return <div>{useLocation().state?.desdePricing ? 'FICHAJE' : 'FICHAJE SIN ORIGEN'}</div>;
}

function renderAt() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <Routes>
        <Route path="/" element={<SmartRedirect />} />
        <Route path="/productos" element={<div>PRODUCTOS</div>} />
        <Route path="/ml-publicaciones" element={<div>PUBLICACIONES</div>} />
        <Route path="/tienda" element={<div>TIENDA</div>} />
        <Route path="/fichaje" element={<Fichaje />} />
        <Route path="/login" element={<div>LOGIN</div>} />
        <Route path="/metricas-ml" element={<Donde />} />
        <Route path="/dashboard-ventas-fuera" element={<Donde />} />
        <Route path="/dashboard-tienda-nube" element={<Donde />} />
        <Route path="/rma" element={<Donde />} />
        <Route path="/admin" element={<Donde />} />
        <Route path="/calendario" element={<Donde />} />
        <Route path="/notificaciones" element={<Donde />} />
        <Route path="/dashboard-tplink" element={<Donde />} />
      </Routes>
    </MemoryRouter>
  );
}

describe('SmartRedirect — Publicaciones ML', () => {
  it('lands a user whose only access is ml_ops.ver on /ml-publicaciones', () => {
    permisos = new Set(['ml_ops.ver']);
    renderAt();
    expect(screen.getByText('PUBLICACIONES')).toBeInTheDocument();
  });

  it('lands a productos.ver user on /ml-publicaciones, not /productos', () => {
    permisos = new Set(['productos.ver']);
    renderAt();
    expect(screen.getByText('PUBLICACIONES')).toBeInTheDocument();
  });

  it('puts /ml-publicaciones ahead of every other landing', () => {
    permisos = new Set(['productos.ver', 'productos.ver_tienda', 'ml_ops.ver']);
    renderAt();
    expect(screen.getByText('PUBLICACIONES')).toBeInTheDocument();
  });

  it('keeps the next landing for users without productos.ver or ml_ops.ver', () => {
    permisos = new Set(['productos.ver_tienda']);
    renderAt();
    expect(screen.getByText('TIENDA')).toBeInTheDocument();
  });
});

describe('SmartRedirect — Métricas ML (vpf-pdf-metricas L26 A)', () => {
  it('lands a ventas_ml.ver_dashboard user on the board (its menu entry), not the redirected old dashboard URL', () => {
    permisos = new Set(['ventas_ml.ver_dashboard']);
    renderAt();
    expect(screen.getByText('EN /metricas-ml')).toBeInTheDocument();
  });
});

describe('SmartRedirect — a TP-only user without the TP-Link dashboard (owner 21/12)', () => {
  // "fijate que al sacarle dashboard tp no entra a métricas el usuario de tp": with ml_metricas.ver and no
  // dashboard_tplink.ver nothing in the list matched, so he fell to /fichaje (no sidebar, no way into Métricas).
  it('lands a tplink.solo + ml_metricas.ver user on Métricas, not /fichaje', () => {
    permisos = new Set(['ml_metricas.ver', 'tplink.solo']);
    renderAt();
    expect(screen.getByText('EN /metricas-ml')).toBeInTheDocument();
  });

  it('lands a TP-Link dashboard-only user on that dashboard', () => {
    permisos = new Set(['dashboard_tplink.ver']);
    renderAt();
    expect(screen.getByText('EN /dashboard-tplink')).toBeInTheDocument();
  });
});

describe('SmartRedirect — first page of the user\'s own menu (owner 21/12)', () => {
  // "si pusimos el sistema de home con un botón, debería caer por default en alguna de las ventanas que tiene"
  it('follows the menu order: Soporte comes before Reportes', () => {
    permisos = new Set(['ml_metricas.ver', 'rma.ver']);
    renderAt();
    expect(screen.getByText('EN /rma')).toBeInTheDocument();
  });

  it('skips the entries the user hid in the personal menu', () => {
    permisos = new Set(['ml_metricas.ver', 'rma.ver']);
    menu.ocultos = ['/rma', '/claims'];
    renderAt();
    expect(screen.getByText('EN /metricas-ml')).toBeInTheDocument();
  });

  it('still lands on a page of theirs when they hid every one', () => {
    permisos = new Set(['rma.ver']);
    menu.ocultos = ['/rma', '/claims'];
    renderAt();
    expect(screen.getByText('EN /rma')).toBeInTheDocument();
  });

  it('never lands on a page everyone has (Mis pendientes, Calendario, Cumpleaños, Novedades, Ayuda)', () => {
    permisos = new Set(['pendientes.ver', 'calendario.ver', 'cumpleanos.ver', 'novedades.ver', 'ayuda.ver', 'rma.ver']);
    renderAt();
    expect(screen.getByText('EN /rma')).toBeInTheDocument();
  });

  it('lands a user whose only page is outside the menu (Notificaciones) there, not on /fichaje', () => {
    permisos = new Set(['reportes.ver_notificaciones', 'notificaciones.ver', 'ayuda.ver']);
    renderAt();
    expect(screen.getByText('EN /notificaciones')).toBeInTheDocument();
  });

  it('never sends there without notificaciones.ver (its route would bounce back: a loop)', () => {
    permisos = new Set(['reportes.ver_notificaciones', 'ayuda.ver']);
    localStorage.setItem('token', 't');
    renderAt();
    expect(screen.getByText('FICHAJE')).toBeInTheDocument();
    localStorage.removeItem('token');
  });

  it('ignores a chosen home of Notificaciones without notificaciones.ver', () => {
    permisos = new Set(['reportes.ver_notificaciones', 'rma.ver']);
    menu.inicio = '/notificaciones';
    renderAt();
    expect(screen.getByText('EN /rma')).toBeInTheDocument();
  });

  it('sends a user with no work page to /fichaje', () => {
    permisos = new Set(['calendario.ver', 'ayuda.ver']);
    localStorage.setItem('token', 't');
    renderAt();
    expect(screen.getByText('FICHAJE')).toBeInTheDocument();
    localStorage.removeItem('token');
  });
});

describe('SmartRedirect — Ventas por fuera (ODD vpf-metricas-canal-fe S4)', () => {
  it('lands a ventas_fuera.ver_metricas_pdf user on the board, which opens on the only channel it may use', () => {
    permisos = new Set(['ventas_fuera.ver_metricas_pdf']);
    renderAt();
    expect(screen.getByText('EN /metricas-ml')).toBeInTheDocument();
  });

  it('sends a ventas_fuera.ver_dashboard user to the restored old dashboard (vpf-operaciones S4)', () => {
    permisos = new Set(['ventas_fuera.ver_dashboard', 'ventas_tn.ver_dashboard']);
    renderAt();
    expect(screen.getByText('EN /dashboard-ventas-fuera')).toBeInTheDocument();
  });
});

describe('SmartRedirect — chosen home page (ODD menu-personal S3)', () => {
  it('lands on the home page the user chose instead of the first permitted one', () => {
    permisos = new Set(['productos.ver', 'rma.ver']);
    menu.inicio = '/rma';
    renderAt();
    expect(screen.getByText('EN /rma')).toBeInTheDocument();
  });

  it('keeps the query of a chosen view', () => {
    permisos = new Set(['productos.ver', 'ventas_fuera.ver_metricas_pdf']);
    menu.inicio = '/metricas-ml?canal=fuera';
    renderAt();
    expect(screen.getByText('EN /metricas-ml?canal=fuera')).toBeInTheDocument();
  });

  it('lands on a chosen home the user may open', () => {
    permisos = new Set(['productos.ver', 'calendario.ver']);
    menu.inicio = '/calendario';
    renderAt();
    expect(screen.getByText('EN /calendario')).toBeInTheDocument();
  });

  it('falls back to the first permitted page when the chosen home is no longer permitted', () => {
    permisos = new Set(['productos.ver']);
    menu.inicio = '/admin';
    renderAt();
    expect(screen.getByText('PUBLICACIONES')).toBeInTheDocument();
  });

  it('falls back to the first permitted page when the chosen home is not a screen of the app', () => {
    permisos = new Set(['productos.ver']);
    menu.inicio = '/no-existe';
    renderAt();
    expect(screen.getByText('PUBLICACIONES')).toBeInTheDocument();
  });

  it('waits for the saved menu before choosing, and asks for it', () => {
    permisos = new Set(['productos.ver', 'rma.ver']);
    menu.cargado = false;
    renderAt();
    expect(screen.queryByText('PUBLICACIONES')).not.toBeInTheDocument();
    expect(menu.cargar).toHaveBeenCalled();
  });
});
