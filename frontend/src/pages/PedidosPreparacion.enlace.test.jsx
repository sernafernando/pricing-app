/** The link of a shipment in its venta por fuera opens Envíos Flex on it, and only for who may see that tab. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import PedidosPreparacion from './PedidosPreparacion';

let permisos;
vi.mock('../services/api', () => ({ default: { get: vi.fn(() => Promise.resolve({ data: [] })), post: vi.fn() } }));
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: (p) => permisos.includes(p) }) }));
vi.mock('../hooks/useOperador', () => ({ default: () => ({ operadorActivo: null }) }));
vi.mock('../hooks/usePrearmadasStats', () => ({ usePrearmadasStats: () => ({ statsById: {} }) }));
vi.mock('../components/OperadorPinLock', () => ({ default: ({ children }) => children }));
vi.mock('../components/TabCodigosPostales', () => ({ default: () => <div>códigos postales</div> }));
vi.mock('../components/TabEnviosFlex', () => ({ default: ({ fecha, envio }) => <div>{`envíos ${fecha} ${envio}`}</div> }));

const FLEX = 'envios_flex.ver';
const CODIGOS = ['envios_flex.ver_codigos_postales'];

describe('the link of a shipment', () => {
  afterEach(() => window.history.replaceState({}, '', '/'));

  it.each([
    ['opens Envíos Flex on its day and its number', '?tab=envios-flex&fecha=2026-12-29&envio=MAN_1', true, 'envíos 2026-12-29 MAN_1'],
    ['without the permission opens the first tab', '?tab=envios-flex&fecha=2026-12-29&envio=MAN_1', false, 'códigos postales'],
    ['without a link opens the first tab', '', true, 'códigos postales'],
  ])('%s', async (_name, search, flex, text) => {
    window.history.replaceState({}, '', `/pedidos-preparacion${search}`);
    permisos = CODIGOS.concat(flex ? FLEX : []);
    render(<PedidosPreparacion />);
    expect(await screen.findByText(text)).toBeInTheDocument();
  });

  it('opens it once: coming back to the tab is as always', async () => {
    const user = userEvent.setup();
    window.history.replaceState({}, '', '/pedidos-preparacion?tab=envios-flex&fecha=2026-12-29&envio=MAN_1');
    permisos = CODIGOS.concat(FLEX);
    render(<PedidosPreparacion />);
    await screen.findByText('envíos 2026-12-29 MAN_1');
    await user.click(screen.getByRole('button', { name: /Códigos Postales/i }));
    await user.click(screen.getByRole('button', { name: /Envíos Flex/i }));
    expect(screen.getByText('envíos undefined undefined')).toBeInTheDocument();
  });
});
