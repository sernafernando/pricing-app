/**
 * Drift guard: the screen catalog is a hand-written mirror of App.jsx's
 * `protectedRoutes` (permissions) and Sidebar.jsx's `menuSections` (labels and
 * sections). Neither file exports its table, so the contract is read from the
 * sources (same approach as App.publicacionesMlRoute.test.js).
 */
import { describe, it, expect } from 'vitest';
import appSource from '../App.jsx?raw';
import sidebarSource from './sidebarMenu.js?raw';
import {
  SCREENS,
  EXCLUDED_ROUTES,
  CATEGORIAS_PERMISO,
  PERMISOS_ADICIONALES,
  nombreCategoria,
} from './screenCatalog';
import { estaOculta } from './pantallasOcultas';
import { otrosPermisos, pantallasDeAdicional } from './permisosAcceso';

function parseProtectedRoutes(source) {
  const start = source.indexOf('const protectedRoutes = [');
  const end = source.indexOf('\n];', start);
  expect(start).toBeGreaterThan(-1);
  expect(end).toBeGreaterThan(start);
  const block = source.slice(start, end);

  const routes = [];
  for (const match of block.matchAll(/\{\s*path:\s*'([^']+)'([^{}]*)\}/g)) {
    const [, path, body] = match;
    const single = body.match(/permiso:\s*'([^']+)'/);
    const multiple = body.match(/permisos:\s*\[([^\]]*)\]/);
    const permisos = multiple
      ? [...multiple[1].matchAll(/'([^']+)'/g)].map((m) => m[1])
      : single
        ? [single[1]]
        : [];
    routes.push({ path, permisos });
  }

  // Every `path:` in the block must have been read: a route the regex cannot
  // match (e.g. nested braces) would otherwise slip past the drift checks.
  const declared = [...block.matchAll(/path:\s*'([^']+)'/g)].map((m) => m[1]);
  const parsed = new Set(routes.map((r) => r.path));
  const unread = declared.filter((path) => !parsed.has(path));
  if (unread.length > 0 || declared.length !== routes.length) {
    throw new Error(`protectedRoutes parser could not read: ${unread.join(', ') || '(count mismatch)'}`);
  }
  return routes;
}

function parseSidebar(source) {
  const items = [];
  let section = null;
  const lines = source.split('\n');
  lines.forEach((line, i) => {
    const title = line.match(/^\s*title:\s*'([^']+)'/);
    if (title) section = title[1];
    const item = line.match(/\{\s*label:\s*'([^']+)',\s*path:\s*'([^']+)'/);
    if (item) items.push({ label: item[1], path: item[2], section });
    // Multi-line item: `label:` alone on its line, `path:` on the next one.
    const label = line.match(/^\s*label:\s*'([^']+)',\s*$/);
    const path = label && (lines[i + 1] || '').match(/^\s*path:\s*'([^']+)'/);
    if (path) items.push({ label: label[1], path: path[1], section });
  });
  return items;
}

const appRoutes = parseProtectedRoutes(appSource);
const byPath = new Map(SCREENS.map((s) => [s.path, s]));

describe('protectedRoutes parser', () => {
  it('fails loudly on a route object it cannot read (nested braces)', () => {
    const fixture = [
      'const protectedRoutes = [',
      "  { path: '/a', component: A, permiso: 'a.ver' },",
      "  { path: '/b', component: B, meta: { x: 1 }, permiso: 'b.ver' },",
      '];',
    ].join('\n');
    expect(() => parseProtectedRoutes(fixture)).toThrow(/\/b/);
  });

  it('reads single, multiple and permission-less routes', () => {
    const fixture = [
      'const protectedRoutes = [',
      "  { path: '/a', component: A, permiso: 'a.ver' },",
      "  { path: '/b', component: B },",
      "  { path: '/c', component: C, permisos: ['c.uno', 'c.dos'] },",
      '];',
    ].join('\n');
    expect(parseProtectedRoutes(fixture)).toEqual([
      { path: '/a', permisos: ['a.ver'] },
      { path: '/b', permisos: [] },
      { path: '/c', permisos: ['c.uno', 'c.dos'] },
    ]);
  });
});

describe('screen catalog vs App.jsx protectedRoutes', () => {
  it('parses a realistic number of protected routes', () => {
    expect(appRoutes.length).toBeGreaterThan(50);
    expect(appRoutes.find((r) => r.path === '/administracion/compras').permisos).toHaveLength(5);
  });

  it('has an entry for every protected route with the same permission set', () => {
    for (const route of appRoutes) {
      if (EXCLUDED_ROUTES.includes(route.path)) continue;
      const screen = byPath.get(route.path);
      expect(screen, `missing catalog entry for ${route.path}`).toBeDefined();
      expect([...screen.permisos].sort(), `permissions drifted for ${route.path}`).toEqual(
        [...route.permisos].sort(),
      );
    }
  });

  it('only lists paths that exist in App.jsx', () => {
    const appPaths = new Set(appRoutes.map((r) => r.path));
    for (const screen of SCREENS) {
      expect(appPaths.has(screen.path), `${screen.path} is not a route in App.jsx`).toBe(true);
    }
  });

  it('keeps excluded routes real, so the exclusion list cannot rot', () => {
    const appPaths = new Set(appRoutes.map((r) => r.path));
    for (const path of EXCLUDED_ROUTES) {
      expect(appPaths.has(path), `${path} no longer exists; drop it from EXCLUDED_ROUTES`).toBe(true);
      expect(byPath.has(path)).toBe(false);
    }
  });

  it('has no duplicated paths', () => {
    expect(byPath.size).toBe(SCREENS.length);
  });
});

describe('sidebar parser', () => {
  it('reads the section of single-line and multi-line items', () => {
    const fixture = [
      '    {',
      "      title: 'Uno',",
      '      items: [',
      "        { label: 'A', path: '/a', permiso: 'a.ver' },",
      '      ],',
      '    },',
      '    {',
      "      title: 'Dos',",
      '      items: [',
      '        {',
      "          label: 'B',",
      "          path: '/b',",
      '          multiple: true,',
      '        },',
      '      ],',
      '    },',
    ].join('\n');
    expect(parseSidebar(fixture)).toEqual([
      { label: 'A', path: '/a', section: 'Uno' },
      { label: 'B', path: '/b', section: 'Dos' },
    ]);
  });
});

describe('screen catalog vs Sidebar.jsx menuSections', () => {
  const sidebarItems = parseSidebar(sidebarSource);

  it('includes every sidebar item under the same section', () => {
    expect(sidebarItems.length).toBeGreaterThan(40);
    for (const item of sidebarItems.filter((i) => !i.path.includes('?') && !estaOculta(i.path))) {
      const screen = byPath.get(item.path);
      expect(screen, `sidebar item ${item.path} missing from catalog`).toBeDefined();
      expect(screen.label).toBe(item.label);
      expect(item.section, `no section read for ${item.path}`).toBeTruthy();
      expect(screen.section, `section drifted for ${item.path}`).toBe(item.section);
    }
  });
});

describe('sidebar items with a query string (a view of a screen)', () => {
  const sidebarItems = parseSidebar(sidebarSource);
  const vistas = sidebarItems.filter((i) => i.path.includes('?'));

  it('are listed as a `vistas` entry of their screen, under the same section', () => {
    for (const item of vistas) {
      const [path, query] = item.path.split('?');
      const screen = byPath.get(path);
      expect(screen, `sidebar view ${item.path} has no catalog screen`).toBeDefined();
      expect(screen.vistas, `missing vistas entry for ${item.path}`).toContainEqual({ label: item.label, query });
      expect(screen.section).toBe(item.section);
    }
  });

  it('lists no catalog view the sidebar does not have', () => {
    const enSidebar = new Set(vistas.map((v) => v.path));
    for (const screen of SCREENS.filter((s) => s.vistas)) {
      for (const vista of screen.vistas) {
        expect(enSidebar.has(`${screen.path}?${vista.query}`), `${screen.path}?${vista.query}`).toBe(true);
      }
    }
  });
});

describe('Ventas por fuera screens (ODD vpf-metricas-canal-fe S4/S5/C4)', () => {
  const donde = (codigo) => pantallasDeAdicional(codigo, SCREENS, PERMISOS_ADICIONALES);

  it('lists the board once as "Métricas", with no Ventas por Fuera view (vpf-pdf-metricas L26 A)', () => {
    expect(byPath.get('/metricas-ml')).toMatchObject({ label: 'Métricas', section: 'Reportes', scope: 'data' });
    expect(byPath.get('/metricas-ml').vistas).toBeUndefined();
    expect(SCREENS.filter((s) => s.section === 'Reportes').map((s) => s.label)).not.toContain('Ventas por Fuera');
  });

  it('keeps /dashboard-metricas-ml (now a redirect to the ML view) outside the menu, with its permission', () => {
    expect(byPath.get('/dashboard-metricas-ml')).toMatchObject({
      label: 'Métricas ML (anterior, abre Métricas)',
      section: 'Otras',
      permisos: ['ventas_ml.ver_dashboard'],
      scope: 'data',
    });
  });

  it('opens Métricas ML with either permission and lists the PDF loads and the excluded-salespeople admin', () => {
    expect(byPath.get('/metricas-ml').permisos).toEqual([
      'ml_metricas.ver',
      'ventas_ml.ver_dashboard',
      'ventas_fuera.ver_metricas_pdf',
      'ml_publicaciones.ver_auditoria_stock',
    ]);
    // The stock audit's own screen (owner 16/12), under Reportes, with its own permission.
    expect(byPath.get('/auditoria-stock')).toMatchObject({
      label: 'Auditoría de stock',
      section: 'Reportes',
      permisos: ['ml_publicaciones.ver_auditoria_stock'],
    });
    expect(byPath.get('/metricas-ml/cargas')).toMatchObject({
      label: 'Cargas de PDF',
      section: 'Reportes',
      permisos: ['ventas_fuera.subir_pdf', 'ventas_fuera.ver_metricas_pdf'],
    });
    expect(byPath.get('/dashboard-ventas-fuera/vendedores-excluidos')).toMatchObject({
      section: 'Otras',
      permisos: ['ventas_fuera.ver_dashboard'],
    });
    expect(byPath.get('/dashboard-ventas-fuera')).toMatchObject({
      label: 'Ventas por Fuera (anterior)',
      section: 'Reportes',
      permisos: ['ventas_fuera.ver_dashboard'],
    });
  });

  it('lists "Operaciones por Fuera" under Reportes with ver_metricas_pdf (vpf-operaciones S2)', () => {
    expect(byPath.get('/ventas-fuera-listado')).toMatchObject({
      label: 'Operaciones por Fuera',
      section: 'Reportes',
      permisos: ['ventas_fuera.ver_metricas_pdf'],
    });
  });

  it('places the ventas_fuera extras on the board', () => {
    expect(donde('ventas_fuera.ver_ganancia')).toEqual(['/metricas-ml']);
  });
});

describe('sidebar sections (owner 2026-11-05: Reportes is only for reports)', () => {
  const sidebarItems = parseSidebar(sidebarSource);
  const sectionOf = (path) => sidebarItems.find((item) => item.path === path)?.section;

  it.each([
    ['/ml-publicaciones', 'Productos'],
    ['/ml-repair-control', 'Productos'],
    ['/tienda-nube/vinculaciones', 'Productos'],
    ['/gestion-full', 'Operaciones'],
    ['/novedades', 'Ayuda'],
    ['/ayuda', 'Ayuda'],
  ])('lists %s under %s', (path, section) => {
    expect(sectionOf(path)).toBe(section);
  });

  it('keeps the Ayuda section last in the sidebar', () => {
    expect(sidebarItems.at(-1).section).toBe('Ayuda');
  });
});

describe('Gestión Full access (owner 2026-11-05: its own permission, not Productos)', () => {
  it('opens with gestion_full.ver alone in the catalog, the routes and the sidebar', () => {
    expect(byPath.get('/gestion-full').permisos).toEqual(['gestion_full.ver']);
    expect(appRoutes.find((r) => r.path === '/gestion-full').permisos).toEqual(['gestion_full.ver']);
    expect(sidebarSource).toMatch(/label: 'Gestión Full', path: '\/gestion-full', permiso: 'gestion_full.ver'/);
  });
});

describe('screen catalog shape', () => {
  it('uses a valid scope, and public screens need no permission', () => {
    for (const screen of SCREENS) {
      expect(['permiso', 'data', 'public']).toContain(screen.scope);
      expect(screen.scope === 'public').toBe(screen.permisos.length === 0);
    }
  });

  it('marks the pm_scope-filtered screens as data-scoped', () => {
    const dataPaths = SCREENS.filter((s) => s.scope === 'data').map((s) => s.path).sort();
    expect(dataPaths).toEqual(['/auditoria-stock', '/consultas/ranking', '/dashboard-metricas-ml', '/metricas-ml']);
  });
});

describe('permission category labels', () => {
  it('labels every backend category', () => {
    for (const categoria of [
      'productos', 'ventas_ml', 'ventas_fuera', 'ventas_tn', 'clientes', 'administracion', 'reportes',
      'configuracion', 'alertas', 'envios_flex', 'rrhh', 'tickets', 'documentos', 'administracion_sector',
      'rma', 'ml_ops', 'consultas', 'promos', 'pxq', 'deposito_sector', 'tesoreria', 'etiquetas', 'odoo', 'crm',
    ]) {
      expect(CATEGORIAS_PERMISO[categoria], categoria).toBeTruthy();
    }
  });

  it('humanizes unknown categories', () => {
    expect(nombreCategoria('ventas_ml')).toBe('Ventas MercadoLibre');
    expect(nombreCategoria('nueva_area_x')).toBe('Nueva area x');
    expect(nombreCategoria('')).toBe('Sin categoría');
  });
});

describe('extra permissions map (PERMISOS_ADICIONALES)', () => {
  const paths = new Set(SCREENS.map((s) => s.path));
  const prefijo = (codigo) => codigo.split('.')[0];
  const accesos = new Set(SCREENS.flatMap((s) => s.permisos));
  const donde = (codigo) => pantallasDeAdicional(codigo, SCREENS, PERMISOS_ADICIONALES);

  it('only points at catalog screens', () => {
    const destinos = [
      ...Object.values(PERMISOS_ADICIONALES.prefijos).flat(),
      ...Object.keys(PERMISOS_ADICIONALES.porPantalla),
    ];
    expect(destinos.filter((path) => !paths.has(path))).toEqual([]);
  });

  it('never lists an access permission as an extra', () => {
    const codigos = Object.values(PERMISOS_ADICIONALES.porPantalla).flat();
    expect(codigos.filter((codigo) => accesos.has(codigo))).toEqual([]);
  });

  it('decides every prefix that opens more than one screen, so none spreads by accident', () => {
    const pantallasPorPrefijo = new Map();
    for (const screen of SCREENS) {
      for (const codigo of screen.permisos) {
        const p = prefijo(codigo);
        if (!pantallasPorPrefijo.has(p)) pantallasPorPrefijo.set(p, new Set());
        pantallasPorPrefijo.get(p).add(screen.path);
      }
    }
    const ambiguos = [...pantallasPorPrefijo].filter(([, set]) => set.size > 1).map(([p]) => p);
    expect(ambiguos.filter((p) => !(p in PERMISOS_ADICIONALES.prefijos))).toEqual([]);
  });

  it('places the extras where the frontend checks them', () => {
    expect(donde('productos.editar_precios')).toEqual(['/productos']);
    expect(donde('tienda.editar_precio_gremio')).toEqual(['/tienda']);
    expect(donde('admin.ver_tn_reconciliacion')).toEqual(['/items-sin-mla']);
    expect(donde('admin.gestionar_permisos')).toEqual(['/admin']);
    expect(donde('envios_flex.asignar_turbo')).toEqual(['/pedidos-preparacion']);
    expect(donde('rma.gestionar')).toEqual(['/rma', '/claims']);
    expect(donde('rrhh.liquidar_horas_extras')).toEqual(['/rrhh/horas-extras']);
    expect(donde('administracion.gestionar_ordenes_compra')).toEqual(['/administracion/compras']);
    expect(donde('ml_ops.gestionar')).toEqual(['/ml-publicaciones']);
    expect(donde('promos.escribir')).toEqual(['/productos', '/ml-publicaciones']);
    // Team management (EquiposModal) lives in Publicaciones ML too (#1860).
    expect(donde('equipos.gestionar_global')).toEqual(['/productos', '/ml-publicaciones']);
    // The PxQ tiers show in Publicaciones ML's product panel too (ProductPxq).
    expect(donde('pxq.ver')).toEqual(['/productos', '/ml-publicaciones']);
    expect(donde('deposito.despachar_retiro')).toEqual(['/administracion/compras']);
    // Vinculaciones TN (tn-vinculaciones S4): corrections follow the tn prefix; the pilot gate acts there too.
    expect(donde('tn.vinculaciones.corregir')).toEqual(['/tienda-nube/vinculaciones']);
    expect(donde('admin.gestionar_tn_publicacion')).toEqual(['/tienda-nube/vinculaciones', '/items-sin-mla']);
  });

  it('pins the "Otros permisos" set for a realistic payload: one code per mapped prefix plus the known leftovers', () => {
    const codigos = [
      'productos.editar_precios', 'productos.gestionar_markups_tienda', 'tienda.editar_precio_gremio',
      'admin.gestionar_permisos', 'admin.gestionar_banlist', 'admin.ver_tn_reconciliacion',
      'administracion.gestionar_ordenes_compra', 'administracion.consultar_afip', 'administracion.gestionar_caja',
      'administracion.sincronizar_caja', 'rma.eliminar', 'rma.gestionar', 'rma.control_deposito_no_baja',
      'ml_ops.gestionar', 'ml_metricas.ver_ganancia', 'ventas_ml.ver_todas_marcas', 'tplink.solo',
      'produccion.ver_preparacion', 'seguimiento_envios.flag', 'documentos.imprimir',
      'rrhh.config', 'rrhh.gestionar', 'rrhh.liquidar_horas_extras',
      'reportes.recibir_notificaciones_markup', 'tickets.gestionar', 'config.editar_constantes',
      'envios_flex.asignar_turbo', 'pedidos.ver_pendientes', 'promos.escribir', 'pxq.ver', 'sell_out.ver',
      'equipos.gestionar_global', 'deposito.despachar_retiro',
      // Hypothetical future codes of prefixes whose access codes exist but that have no extras today.
      'ordenes.exportar', 'alertas.exportar',
      'reportes.exportar', 'reportes.ver_auditoria', 'tplink.tema',
    ];
    const detallados = {
      todos: codigos.map((codigo) => ({ codigo, nombre: codigo, override: null, efectivo: false, origen: 'sin_permiso' })),
    };
    const otros = otrosPermisos(detallados, SCREENS, PERMISOS_ADICIONALES).map((p) => p.codigo);
    expect(otros).toEqual(['reportes.exportar', 'reportes.ver_auditoria', 'tplink.tema']);
    const sinPantalla = codigos.filter((codigo) => !otros.includes(codigo) && donde(codigo).length === 0);
    expect(sinPantalla).toEqual([]);
  });

  it('leaves only codes with no screen at all for "Otros"', () => {
    expect(donde('reportes.exportar')).toEqual([]);
    expect(donde('tplink.tema')).toEqual([]);
  });
});
