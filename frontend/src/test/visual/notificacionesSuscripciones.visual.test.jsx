/**
 * Notification subscriptions: "Recibe" and "No recibe" switches share one fixed width and line up in one
 * column, in both themes, on the own list and on the admin list. Real Chromium geometry: jsdom does no layout.
 */

import { describe, it, expect } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import ListaSuscripciones from '../../components/notificaciones/ListaSuscripciones';

const tipo = (over) => ({
  tipo: 'compras.factura_cargada',
  label: 'Factura cargada en un pedido de compra',
  familia: 'compras',
  por_defecto: true,
  override: null,
  recibe: true,
  ...over,
});

const TIPOS = [
  tipo(),
  tipo({ tipo: 'compras.pedido_monto_difiere_factura', label: 'Monto del pedido distinto de la factura', por_defecto: false, recibe: false }),
  tipo({ tipo: 'compras.faltantes', label: 'Faltantes en un pedido a cargo', por_defecto: null, recibe: null }),
  tipo({ tipo: 'markup_bajo', label: 'Venta con markup bajo', familia: 'markup', override: false, recibe: false }),
];

describe.each([
  { theme: 'light', puedeEditar: true },
  { theme: 'dark', puedeEditar: true },
  { theme: 'dark', puedeEditar: false },
])('Subscriptions switches at 1440 px, $theme, editable=$puedeEditar', ({ theme, puedeEditar }) => {
  it('every switch has the same width and the same left edge', async () => {
    await page.viewport(1440, 900);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    const screen = await render(
      <div style={{ width: 1000, padding: 24 }}>
        <ListaSuscripciones tipos={TIPOS} puedeEditar={puedeEditar} guardando={null} onCambiar={() => {}} avisoSoloLectura="Solo lectura." />
      </div>,
    );

    await expect.element(screen.getByText('Venta con markup bajo')).toBeVisible();
    const switches = [...document.querySelectorAll('[role="switch"]')];
    expect(switches.map((s) => s.textContent)).toEqual(['Recibe', 'No recibe', 'Recibe', 'No recibe']);
    const rects = switches.map((s) => s.getBoundingClientRect());
    const anchos = new Set(rects.map((r) => Math.round(r.width)));
    const izquierdas = new Set(rects.map((r) => Math.round(r.left)));
    expect(anchos.size).toBe(1);
    expect(izquierdas.size).toBe(1);
    // Wide enough for the longer label: its text does not overflow the chip.
    const largo = switches[1];
    expect(largo.scrollWidth).toBeLessThanOrEqual(largo.clientWidth);
  });
});
