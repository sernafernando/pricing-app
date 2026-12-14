/**
 * Preparación → Etiquetas ML: shipments grouped by size, then by product (or "Varios productos"), with units; print a
 * whole size batch, one product or a selection; Flex/Turbo/Colecta, address type and (Flex/Turbo only) zone filters;
 * optional zone / address type grouping levels. Invented data.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react';
import TabEtiquetasML from './TabEtiquetasML';
import { agrupar } from './etiquetasMlGrupos';
import api from '../services/api';
import { printZpl } from '../services/zebraPrint';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
vi.mock('../services/zebraPrint', () => ({ printZpl: vi.fn() }));

const envio = (shipment_id, tamano, grupo, cantidad = 1, tipo = 'flex', domicilio = 'particular', zona = 'caba') => ({
  shipment_id,
  tipo,
  domicilio,
  zona: tipo === 'colecta' ? null : zona,
  impreso: false,
  productos: [{ codigo: grupo === 'varios' ? 'A' : grupo, descripcion: `Prod ${grupo}`, cantidad }],
  unidades: cantidad,
  grupo,
  tamano,
});

const ENVIOS = [
  envio('1', 'chico', 'R1'),
  envio('2', 'chico', 'R1', 2),
  envio('3', 'chico', 'varios', 3),
  envio('4', 'grande', 'TV', 1, 'colecta'),
];

const MEZCLA = [
  envio('1', 'chico', 'R1', 1, 'flex', 'particular', 'cordon_1'),
  envio('2', 'chico', 'R1', 1, 'flex', 'comercial', 'caba'),
  envio('3', 'chico', 'R1', 1, 'flex', 'particular', 'interior'),
  envio('5', 'chico', 'R1', 1, 'flex', 'comercial', 'cordon_1'),
];

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockResolvedValue({ data: ENVIOS });
  printZpl.mockResolvedValue({ method: 'zebra', success: true });
});

describe('agrupar', () => {
  it('groups by size, then product, with "varios" last', () => {
    const [chico, grande] = agrupar(ENVIOS);
    expect(chico.key).toBe('chico');
    expect(chico.productos.map((p) => [p.key, p.envios.length])).toEqual([
      ['R1', 2],
      ['varios', 1],
    ]);
    expect(chico.productos[1].nombre).toBe('Varios productos');
    expect(grande.productos[0].nombre).toBe('TV — Prod TV');
  });
});

describe('agrupar with optional levels', () => {
  it('keeps size -> product when no level is on', () => {
    const [chico] = agrupar(MEZCLA);
    expect(chico.subgrupos).toHaveLength(1);
    expect(chico.subgrupos[0].label).toBeNull();
    expect(chico.subgrupos[0].productos.map((p) => [p.key, p.envios.length])).toEqual([['R1', 4]]);
  });

  it('adds zone and address type levels between size and product, in a fixed order', () => {
    const [porZona] = agrupar(MEZCLA, { zona: true });
    expect(porZona.subgrupos.map((g) => [g.label, g.envios.map((e) => e.shipment_id)])).toEqual([
      ['CABA', ['2']],
      ['Cordón 1', ['1', '5']],
      ['Interior / sin zona', ['3']],
    ]);
    const [ambos] = agrupar(MEZCLA, { zona: true, domicilio: true });
    expect(ambos.subgrupos.map((g) => g.label)).toEqual([
      'CABA · Comercial',
      'Cordón 1 · Comercial',
      'Cordón 1 · Particular',
      'Interior / sin zona · Particular',
    ]);
  });
});

describe('TabEtiquetasML', () => {
  it('shows each size with its shipments and units, and each product with its own', async () => {
    render(<TabEtiquetasML />);
    const chico = await screen.findByRole('region', { name: 'Chico' });
    expect(within(chico).getByText('· 3 envíos · 6 u.')).toBeInTheDocument();
    expect(within(chico).getByText('2 envíos · 3 u.')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Grande' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Mediano' })).not.toBeInTheDocument();
  });

  it('prints a whole size batch and reports what was loaded into Flex and Colecta', async () => {
    api.post.mockResolvedValue({
      data: {
        zpl: '^XA^XZ',
        impresos: ['1', '2', '3'],
        errores: [],
        carga_activa: true,
        flex: { nuevas: 2, duplicadas: 1, errores: 0 },
        colecta: null,
      },
    });
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    await waitFor(() => expect(printZpl).toHaveBeenCalledWith('^XA^XZ', 'lote-chico'));
    expect(api.post).toHaveBeenCalledWith('/preparacion/etiquetas-ml/imprimir', { shipment_ids: ['1', '2', '3'] });
    const estado = await screen.findByRole('status');
    expect(estado).toHaveTextContent('Impresas: 3 de 3');
    expect(estado).toHaveTextContent('Envíos Flex: 2 nuevas, 1 ya estaban');
  });

  it('prints one product, and a selection of single shipments', async () => {
    api.post.mockResolvedValue({ data: { zpl: 'z', impresos: ['4'], errores: [], carga_activa: false } });
    render(<TabEtiquetasML />);
    const grande = await screen.findByRole('region', { name: 'Grande' });
    fireEvent.click(within(grande).getByRole('button', { name: /Imprimir producto/ }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/preparacion/etiquetas-ml/imprimir', { shipment_ids: ['4'] }),
    );

    fireEvent.click(screen.getByRole('button', { name: 'Ver envíos de R1 — Prod R1' }));
    fireEvent.click(screen.getByLabelText('Seleccionar envío 2'));
    fireEvent.click(screen.getByRole('button', { name: /Imprimir seleccionadas \(1\)/ }));
    await waitFor(() =>
      expect(api.post).toHaveBeenLastCalledWith('/preparacion/etiquetas-ml/imprimir', { shipment_ids: ['2'] }),
    );
  });

  it('says why the labels were printed but not loaded', async () => {
    api.post.mockResolvedValue({
      data: {
        zpl: 'z',
        impresos: ['1'],
        errores: [{ shipment_id: '9', error: 'El envío no está listo para imprimir' }],
        carga_activa: true,
        carga_omitida: 'Se imprimió pero no se cargó: falta el permiso envios_flex.subir_etiquetas',
      },
    });
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote grande/ }));
    const estado = await screen.findByRole('status');
    expect(estado).toHaveTextContent('falta el permiso envios_flex.subir_etiquetas');
    expect(estado).toHaveTextContent('9: El envío no está listo para imprimir');
  });

  it('filters by type, size and already printed through the API', async () => {
    render(<TabEtiquetasML />);
    await screen.findByRole('region', { name: 'Chico' });
    fireEvent.click(screen.getByRole('button', { name: 'Colecta' }));
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/preparacion/etiquetas-ml', {
        params: { incluir_impresos: false, tipo: 'colecta' },
      }),
    );
    fireEvent.change(screen.getByLabelText('Tamaño'), { target: { value: 'grande' } });
    fireEvent.click(screen.getByLabelText('Incluir ya impresos'));
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/preparacion/etiquetas-ml', {
        params: { incluir_impresos: true, tipo: 'colecta', tamano: 'grande' },
      }),
    );
  });

  it('filters by address type for every method, and by zone only for Flex and Turbo', async () => {
    render(<TabEtiquetasML />);
    await screen.findByRole('region', { name: 'Chico' });
    expect(screen.queryByLabelText('Zona')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Agrupar por zona' })).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Tipo de domicilio'), { target: { value: 'comercial' } });
    fireEvent.click(screen.getByRole('button', { name: 'Flex' }));
    fireEvent.change(await screen.findByLabelText('Zona'), { target: { value: 'interior' } });
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/preparacion/etiquetas-ml', {
        params: { incluir_impresos: false, tipo: 'flex', domicilio: 'comercial', zona: 'interior' },
      }),
    );
    expect(screen.getByRole('option', { name: 'Interior / sin zona' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Turbo' }));
    expect(screen.getByLabelText('Zona')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Colecta' }));
    expect(screen.queryByLabelText('Zona')).not.toBeInTheDocument();
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/preparacion/etiquetas-ml', {
        params: { incluir_impresos: false, tipo: 'colecta', domicilio: 'comercial' },
      }),
    );
  });

  it('shows each shipment its address type and, for Flex/Turbo, its zone', async () => {
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: 'Ver envíos de TV — Prod TV' }));
    fireEvent.click(screen.getByRole('button', { name: 'Ver envíos de R1 — Prod R1' }));
    const colecta = screen.getByLabelText('Seleccionar envío 4').closest('li');
    expect(within(colecta).getByText('Particular')).toBeInTheDocument();
    expect(within(colecta).queryByText('CABA')).not.toBeInTheDocument();
    const flex = screen.getByLabelText('Seleccionar envío 1').closest('li');
    expect(within(flex).getByText('Particular')).toBeInTheDocument();
    expect(within(flex).getByText('CABA')).toBeInTheDocument();
  });

  it('filtering does not split the view; grouping toggles add levels and their batch prints only that group', async () => {
    api.get.mockResolvedValue({ data: MEZCLA });
    api.post.mockResolvedValue({ data: { zpl: 'z', impresos: ['1', '5'], errores: [], carga_activa: false } });
    render(<TabEtiquetasML />);
    const chico = await screen.findByRole('region', { name: 'Chico' });
    expect(within(chico).queryByRole('region')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Flex' }));
    const porZona = await screen.findByRole('button', { name: 'Agrupar por zona' });
    expect(porZona).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(porZona);
    expect(porZona).toHaveAttribute('aria-pressed', 'true');
    const cordon1 = await screen.findByRole('region', { name: 'Chico · Cordón 1' });
    fireEvent.click(within(cordon1).getByRole('button', { name: /Imprimir lote cordón 1/ }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/preparacion/etiquetas-ml/imprimir', { shipment_ids: ['1', '5'] }),
    );

    fireEvent.click(screen.getByRole('button', { name: 'Agrupar por tipo' }));
    expect(await screen.findByRole('region', { name: 'Chico · Cordón 1 · Comercial' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Colecta' }));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Agrupar por zona' })).not.toBeInTheDocument());
    expect(screen.queryByRole('region', { name: /Cordón 1/ })).not.toBeInTheDocument();
  });
});
