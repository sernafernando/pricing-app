/** «Canceladas en viaje»: every list and every answer of the scan fits, in both widths and themes. Invented data.
 * Screenshots with `VITE_CANCELLED_SHOTS_DIR`. */
import { expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import SeguimientoEnvios from '../../pages/SeguimientoEnvios';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true, tieneAlgunPermiso: () => true }) }));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
vi.mock('../../services/api', async () => ({ default: (await import('../../components/cancelledInTransit/demo')).demoApi }));
vi.mock('../../components/EnviosVistaFlag', () => ({ default: () => null }));
vi.mock('../../components/CheckColectaReadonly', () => ({ default: () => null }));

const DIR = import.meta.env.VITE_CANCELLED_SHOTS_DIR;
const press = (name) => userEvent.click(page.getByRole('button', { name }).first());
const scan = (code) => async () => {
  await userEvent.fill(page.getByLabelText('Etiqueta, serie o EAN'), code);
  await userEvent.keyboard('{Enter}');
  await expect.element(page.getByRole('status')).not.toBeEmptyDOMElement();
};
const SCREENS = [
  ['01-lista', async () => {}],
  ['02-etiqueta', scan('49000000102')],
  ['03-etiqueta-rota-ultimos-numeros', scan('0102')],
  ['04-serie-correcta', scan('DEMO-RT-000101')],
  ['05-otra-serie', scan('DEMO-NB-000777')],
  ['06-ean-un-envio', scan('7790000000105')],
  ['07-ean-varios-envios', scan('7790000000101')],
  ['08-no-se-lee-nada', () => press('No se lee nada')],
  ['09-producto-de-ningun-envio', scan('7790000000199')],
  ['10-volvio-una-de-dos', scan('DEMO-CM-000103')],
  ['11-vacia-o-rota', async () => {
    await scan('49000000102')();
    await press('Vino vacía, rota o incompleta');
  }],
  ['12-no-esta-cancelado', scan('49000000200')],
  ['13-ya-habia-vuelto', scan('49000000091')],
  ['14-aparecio-un-extraviado', scan('49000000082')],
  ['15-volvio-uno-viejo', scan('49000000071')],
  ['16-solo-sin-confirmar', () => userEvent.selectOptions(page.getByLabelText('Salida'), 'yes')],
  ['17-marcar-extraviado', () => press('¿Extraviado?')],
  ['18-lista-volvieron', () => press(/^Volvieron \(/)],
  ['19-lista-extraviados', () => press(/^Extraviados \(/)],
  ['22-extraviados-marcar-varios', async () => {
    await press(/^Extraviados \(/);
    await userEvent.click(page.getByLabelText('Elegir 49000000083'));
    await userEvent.click(page.getByLabelText('Elegir 49000000084'));
  }],
  ['20-lista-sin-identificar', () => press(/^Sin identificar \(/)],
  ['21-ver-viejas', () => userEvent.click(page.getByLabelText('Ver viejas'))],
];

for (const [name, act] of SCREENS) {
  for (const width of [1440, 390]) {
    for (const theme of ['light', 'dark']) {
      it(`${name} ${width} ${theme}`, async () => {
        await page.viewport(width, width === 390 ? 844 : 900);
        setTheme(theme);
        await render(<SeguimientoEnvios />);
        await press('Canceladas en viaje');
        await expect.element(page.getByText('49000000101')).toBeVisible();
        await act();
        expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
        if (DIR) await page.screenshot({ path: `${DIR}/${name}-${width}-${theme}.png` });
      });
    }
  }
}
