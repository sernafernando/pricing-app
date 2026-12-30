/**
 * The customers a chat suggests, above the search (owner 03/12), in real Chromium: the chat's panel at 375 and the
 * linker of Números para vincular at 1366, both themes; nothing wider than the screen. Invented data. Screenshots
 * (review aid, never a committed baseline):
 *
 *   VITE_WA_SUGGESTED_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/whatsappSuggestedCustomers.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import BuscarCliente from '../../components/whatsappNumeros/BuscarCliente';

const SHOTS_DIR = import.meta.env.VITE_WA_SUGGESTED_SHOTS_DIR;
const SUGERIDOS = [
  {
    cust_id: 310,
    cust_name: 'Electricidad y Materiales Demostración del Oeste SRL',
    cust_taxnumber: '30-71234567-1',
    cust_address: 'Avenida Inventada 12345, piso 10',
    cust_city: 'Ciudad Autónoma de Buenos Aires',
    por: [
      { dato: 'TELEFONO', valor: '1100000142' },
      { dato: 'CUIT', valor: '30712345671' },
    ],
  },
  { cust_id: 320, cust_name: 'Martín Demo', cust_taxnumber: '30.111.222', cust_address: null, cust_city: 'Morón', por: [{ dato: 'DNI', valor: '30111222' }] },
];

beforeEach(() => {
  vi.spyOn(api, 'get').mockResolvedValue({ data: SUGERIDOS });
});
afterAll(() => vi.restoreAllMocks());

describe.each([
  [375, 'light', 'hoja'],
  [375, 'dark', 'hoja'],
  [1366, 'light', 'columnas'],
  [1366, 'dark', 'columnas'],
])('suggested customers at %i, %s theme', (ancho, theme, variante) => {
  it('fits, above the search', async () => {
    await page.viewport(ancho, 800);
    setTheme(theme);
    const screen = await render(<BuscarCliente chatId={1} telefono="+5491100000142" variante={variante} onElegir={() => {}} />);
    const region = screen.getByRole('region', { name: 'Puede ser uno de estos 2 clientes' });
    await expect.element(region).toBeVisible();
    for (const el of document.querySelectorAll('section *, input')) {
      expect(el.getBoundingClientRect().right).toBeLessThanOrEqual(ancho);
    }
    const buscador = screen.getByRole('searchbox').element();
    expect(region.element().getBoundingClientRect().bottom).toBeLessThanOrEqual(buscador.getBoundingClientRect().top);
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${ancho}-${theme}.png` });
  });
});
