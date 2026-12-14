/**
 * ODD vpf-pdf-metricas L26 (A): the old ML dashboard's URL /dashboard-metricas-ml now opens the board's ML view,
 * /metricas-ml?canal=ml (replacing the history entry), with no other parameter: the board does not understand the old
 * dashboard's ones (?tab=...). The route keeps its permission, so the screen catalog and the home redirect still read
 * it. `App.jsx` keeps its route table private, so the contract is read from its source (as App.ventasFueraRoutes).
 */
import { describe, it, expect } from 'vitest';
import appSource from './App.jsx?raw';

describe('/dashboard-metricas-ml redirects to the board', () => {
  it('routes /dashboard-metricas-ml to the redirect, with the permission it had', () => {
    expect(appSource).toMatch(
      /\{ path: '\/dashboard-metricas-ml', component: DashboardMetricasMlRedirect, permiso: 'ventas_ml\.ver_dashboard' \}/,
    );
  });

  it('the redirect replaces the entry with /metricas-ml?canal=ml', () => {
    expect(appSource).toMatch(
      /function DashboardMetricasMlRedirect\(\) \{\s*return <Navigate to="\/metricas-ml\?canal=ml" replace \/>;\s*\}/,
    );
  });

  it('no longer loads the old dashboard page', () => {
    expect(appSource).not.toMatch(/import\('\.\/pages\/DashboardMetricasML'\)/);
    expect(appSource).not.toMatch(/component: DashboardMetricasML\b/);
  });

  it('opens /metricas-ml with ml_metricas.ver, ventas_ml.ver_dashboard (the redirected old dashboard) OR ventas_fuera.ver_metricas_pdf', () => {
    expect(appSource).toMatch(
      /\{ path: '\/metricas-ml', component: MetricasML, permisos: \['ml_metricas\.ver', 'ventas_ml\.ver_dashboard', 'ventas_fuera\.ver_metricas_pdf', 'ml_publicaciones\.ver_auditoria_stock'\] \}/,
    );
  });
});
