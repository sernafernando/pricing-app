/**
 * The Cumpleaños screen is back (owner, 2026-12-15): /cumpleanos opens the page itself again, with its own permission
 * (owner 21/12: cumpleanos.ver), instead of redirecting to the calendar's month. `App.jsx` keeps its route table private, so the contract is read
 * from its source (as App.metricasRedirect).
 */
import { describe, it, expect } from 'vitest';
import appSource from './App.jsx?raw';

describe('/cumpleanos route', () => {
  it('renders the Cumpleaños page with its own permission', () => {
    expect(appSource).toMatch(/\{ path: '\/cumpleanos', component: RRHHCumpleanos, permiso: 'cumpleanos\.ver' \}/);
    expect(appSource).toMatch(/RRHHCumpleanos = lazy\(\(\) => import\('\.\/pages\/RRHHCumpleanos'\)\)/);
  });

  it('no longer redirects to the calendar', () => {
    expect(appSource).not.toMatch(/CumpleanosRedirect/);
    expect(appSource).not.toMatch(/<Navigate to="\/calendario\?vista=mes"/);
  });

  it('guards the calendar with its own permission', () => {
    expect(appSource).toMatch(/\{ path: '\/calendario', component: OdooCalendario, permiso: 'calendario\.ver' \}/);
  });
});
