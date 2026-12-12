import { describe, it, expect } from 'vitest';
import sidebarSource from '../components/Sidebar.jsx?raw';
import MENU_CLAVES from './menuClaves';

describe('menu search keywords', () => {
  it('every path with keywords is a sidebar entry', () => {
    const rutas = new Set([...sidebarSource.matchAll(/path: '([^']+)'/g)].map((m) => m[1]));
    expect(Object.keys(MENU_CLAVES).filter((path) => !rutas.has(path))).toEqual([]);
  });
});
