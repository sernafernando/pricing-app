import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import SmartRedirect from './SmartRedirect';

let permisos = new Set();

vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    tienePermiso: (codigo) => permisos.has(codigo),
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
  menu.inicio = null;
  menu.cargado = true;
  menu.cargar.mockClear();
});

function Donde() {
  const location = useLocation();
  return <div>{`EN ${location.pathname}${location.search}`}</div>;
}

function renderAt() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <Routes>
        <Route path="/" element={<SmartRedirect />} />
        <Route path="/productos" element={<div>PRODUCTOS</div>} />
        <Route path="/ml-publicaciones" element={<div>PUBLICACIONES</div>} />
        <Route path="/tienda" element={<div>TIENDA</div>} />
        <Route path="/fichaje" element={<div>FICHAJE</div>} />
        <Route path="/login" element={<div>LOGIN</div>} />
        <Route path="/metricas-ml" element={<Donde />} />
        <Route path="/dashboard-ventas-fuera" element={<Donde />} />
        <Route path="/dashboard-tienda-nube" element={<Donde />} />
        <Route path="/rma" element={<Donde />} />
        <Route path="/admin" element={<Donde />} />
        <Route path="/calendario" element={<Donde />} />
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
  it('lands a ventas_ml.ver_dashboard user on the board ML view, not the redirected old dashboard URL', () => {
    permisos = new Set(['ventas_ml.ver_dashboard']);
    renderAt();
    expect(screen.getByText('EN /metricas-ml?canal=ml')).toBeInTheDocument();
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

  it('keeps the TP-Link dashboard as the landing of a user who still has it', () => {
    permisos = new Set(['ml_metricas.ver', 'tplink.solo', 'dashboard_tplink.ver']);
    renderAt();
    expect(screen.getByText('EN /dashboard-tplink')).toBeInTheDocument();
  });

  it('keeps an earlier landing ahead of Métricas', () => {
    permisos = new Set(['ml_metricas.ver', 'rma.ver']);
    renderAt();
    expect(screen.getByText('EN /rma')).toBeInTheDocument();
  });
});

describe('SmartRedirect — Ventas por fuera (ODD vpf-metricas-canal-fe S4)', () => {
  it('lands a ventas_fuera.ver_metricas_pdf user on the board with canal=fuera', () => {
    permisos = new Set(['ventas_fuera.ver_metricas_pdf']);
    renderAt();
    expect(screen.getByText('EN /metricas-ml?canal=fuera')).toBeInTheDocument();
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

  it('lands on a chosen home any logged-in user may open', () => {
    permisos = new Set(['productos.ver']);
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
