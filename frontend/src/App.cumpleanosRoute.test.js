/**
 * The Cumpleaños screen is back (owner, 2026-12-15): /cumpleanos opens the page itself again, for any logged-in user,
 * instead of redirecting to the calendar's month. `App.jsx` keeps its route table private, so the contract is read
 * from its source (as App.metricasRedirect).
 */
import { describe, it, expect } from 'vitest';
import appSource from './App.jsx?raw';

describe('/cumpleanos route', () => {
  it('renders the Cumpleaños page with no permission', () => {
    expect(appSource).toMatch(/\{ path: '\/cumpleanos', component: RRHHCumpleanos \}/);
    expect(appSource).toMatch(/RRHHCumpleanos = lazy\(\(\) => import\('\.\/pages\/RRHHCumpleanos'\)\)/);
  });

  it('no longer redirects to the calendar', () => {
    expect(appSource).not.toMatch(/CumpleanosRedirect/);
    expect(appSource).not.toMatch(/<Navigate to="\/calendario\?vista=mes"/);
  });

  it('keeps the calendar open to everyone', () => {
    expect(appSource).toMatch(/\{ path: '\/calendario', component: OdooCalendario \}/);
  });
});
