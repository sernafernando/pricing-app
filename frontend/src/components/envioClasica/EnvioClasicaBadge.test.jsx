/**
 * "Verificar costo de envío" on a product's Clásica price when its Clásica publications have different shipping
 * costs (owner 21/12: "si el problema es de envío que clásica tenga un badge de que hay que verificar costo de envío").
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));

import EnvioClasicaBadge from './EnvioClasicaBadge';
import { envioClasicaTitle } from './envioClasica';
import { ClasicaCell } from '../tienda/TiendaCells';
import TiendaTarjetas from '../tienda/TiendaTarjetas';
import { priceColumns } from '../publicacionesMl/priceColumns';

// TL-WA850RE: four Clásica MLAs at 6.790 / 7.290 / 7.790 / 8.290; the markup uses the dearest
const RANGO = { minimo: 6790, maximo: 8290, usado: 8290 };
const TEXTO = 'Envíos entre $6.790 y $8.290 en sus publicaciones Clásica; el markup usa el más alto ($8.290).';

describe('EnvioClasicaBadge', () => {
  it('shows the badge with the range and the cost the markup uses', () => {
    render(<EnvioClasicaBadge rango={RANGO} />);
    const badge = screen.getByText('Verificar costo de envío');
    expect(badge).toHaveAttribute('title', TEXTO);
  });

  it('names the cost the markup uses when it is not the dearest (a PM choice or a Premium MLA)', () => {
    expect(envioClasicaTitle({ minimo: 6790, maximo: 8290, usado: 7540 })).toBe(
      'Envíos entre $6.790 y $8.290 en sus publicaciones Clásica; el markup usa $7.540.',
    );
  });

  it('renders nothing without a range (equal costs or a single MLA)', () => {
    const { container } = render(<EnvioClasicaBadge rango={null} />);
    expect(container).toBeEmptyDOMElement();
  });
});

const FILA = { item_id: 1, codigo: 'SKU-1', descripcion: 'Producto', stock: 924, precio_lista_ml: 41000, markup: 1.03 };

describe('where the Clásica price shows it', () => {
  it.each([
    ['Tienda cell and row panel', (p) => render(<ClasicaCell p={p} />).container],
    ['Tienda "Filas finas" cell', (p) => render(<ClasicaCell p={p} ctx={{ densa: true }} />).container],
    ['Tienda phone card', (p) => render(<TiendaTarjetas productos={[p]} ctx={{}} visibles={new Set(['precio_clasica'])} onAbrirFila={() => {}} />).container],
  ])('%s: badge with differing costs, nothing without', (_nombre, pintar) => {
    expect(pintar({ ...FILA, envio_clasica_rango: RANGO })).toHaveTextContent('Verificar costo de envío');
    expect(pintar({ ...FILA, envio_clasica_rango: null })).not.toHaveTextContent('Verificar costo de envío');
  });

  it("Publicaciones ML's Precio Clásica column: badge with differing costs, nothing without", () => {
    const product = { item_id: 7, precio_lista_ml: 41000, markup: 1.03 };
    const pintar = (p) => {
      const [clasica] = priceColumns('normal', { prices: { byId: new Map([[7, p]]), loading: false, error: false }, canSeeMargin: true });
      return render(<>{clasica.render({ item_id: 'MLA1', link: { producto_item_id: 7 } })}</>).container;
    };
    expect(pintar({ ...product, envio_clasica_rango: RANGO })).toHaveTextContent('Verificar costo de envío');
    expect(pintar({ ...product, envio_clasica_rango: null })).not.toHaveTextContent('Verificar costo de envío');
  });
});
