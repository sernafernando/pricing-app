/**
 * ODD `vpf-operaciones` S2/S3e: the query the PDF operations list sends (contract of GET /operaciones/listado),
 * the facets it reads and the shape a PDF line takes to open the reused ModalEditarCosto.
 */
import { describe, it, expect } from 'vitest';
import { buildListadoParams, facetas, lineaParaModalCosto, tituloCosto, CAUSAS_SIN_PRODUCTO } from './ventasFueraOperaciones';
import { OPERACION_MIXTA } from '../components/ventasFueraOperaciones/fixtures';
import { dinero } from '../components/ventasFueraPdf/formato';

const BASE = { desde: '2026-11-01', hasta: '2026-11-18' };

describe('buildListadoParams', () => {
  it('sends only the dates, cost basis, page, size and sort when no filter is on', () => {
    expect(buildListadoParams(BASE)).toEqual({
      desde: '2026-11-01',
      hasta: '2026-11-18',
      costo: 'costo_d',
      page: 1,
      page_size: 50,
      sort: 'fecha_desc',
    });
  });

  it('maps every filter to the contract names', () => {
    expect(
      buildListadoParams({
        ...BASE,
        empresa: 'Empresa Demo SA',
        vendedor: 'Vendedor Uno',
        q: '  monitor ',
        tipo: 'Nc',
        sinProducto: true,
        revisar: true,
        costo: 'costo',
        page: 3,
        pageSize: 100,
        sort: 'markup_asc',
      }),
    ).toEqual({
      desde: '2026-11-01',
      hasta: '2026-11-18',
      empresas: ['Empresa Demo SA'],
      vendedores: ['Vendedor Uno'],
      q: 'monitor',
      tipo: 'Nc',
      sin_producto: true,
      revisar: true,
      costo: 'costo',
      page: 3,
      page_size: 100,
      sort: 'markup_asc',
    });
  });
});

describe('facetas', () => {
  it('reads [{valor, cantidad}], plain names and a {name: count} map alike', () => {
    expect(facetas([{ valor: 'A', cantidad: 2 }, 'B'])).toEqual({ options: ['A', 'B'], counts: { A: 2, B: undefined } });
    expect(facetas({ A: 3 })).toEqual({ options: ['A'], counts: { A: 3 } });
    expect(facetas(undefined)).toEqual({ options: [], counts: {} });
  });
});

describe('lineaParaModalCosto without the cost (no ventas_fuera.ver_costo)', () => {
  it('keeps the cost unknown (null), never a 0 the modal would save', () => {
    const modal = lineaParaModalCosto({ cantidad: '2', precio: '1000', precio_costo: null, codigo: 'X', articulo: 'Y' }, { fecha: '2026-10-01' });
    expect(modal.costo_unitario).toBeNull();
    expect(modal.costo_pesos_sin_iva).toBeNull();
  });
});

describe('lineaParaModalCosto', () => {
  it('gives the modal the fields it reads, from the line and its document', () => {
    const [linea] = OPERACION_MIXTA.lineas;
    expect(lineaParaModalCosto(linea, OPERACION_MIXTA)).toEqual({
      codigo_item: 'DEMO-100',
      fecha: '2026-11-12',
      descripcion: 'DEMO-100 Monitor de prueba 24"',
      cantidad: 2,
      precio_unitario_sin_iva: 30000,
      precio_final_sin_iva: 60000,
      costo_unitario: 21000,
      costo_pesos_sin_iva: 44730,
      sin_costo_d: false,
    });
  });

  it('a TN shipping line (460, 2953) has no Costo D: the carrier charge as is', () => {
    const linea = { cantidad: 1, precio: 9000, precio_costo: 6000, item_id: 2953, codigo: null, articulo: 'Envio tienda nube' };
    expect(lineaParaModalCosto(linea, { fecha: '2026-12-01' })).toMatchObject({ costo_pesos_sin_iva: 6000, sin_costo_d: true });
    expect(lineaParaModalCosto({ ...linea, item_id: 460 }, { fecha: '2026-12-01' }).sin_costo_d).toBe(true);
  });

  it('never divides by a zero quantity', () => {
    const linea = { ...OPERACION_MIXTA.lineas[1], cantidad: 0 };
    const modal = lineaParaModalCosto(linea, OPERACION_MIXTA);
    expect(modal.precio_unitario_sin_iva).toBe(15000);
    expect(modal.costo_unitario).toBe(0);
  });
});

describe('CAUSAS_SIN_PRODUCTO', () => {
  it('names the three causes in plain Spanish', () => {
    expect(Object.keys(CAUSAS_SIN_PRODUCTO)).toEqual(['sin_codigo_manual', 'sin_codigo', 'codigo_no_encontrado']);
  });
});

describe('tituloCosto', () => {
  it('keeps the PDF cost on a product line', () => {
    expect(tituloCosto({ precio_costo_pdf: 40000, fuente_costo_envio: null }, dinero)).toBe('Precio Costo del PDF: $ 40.000,00');
  });

  it('says a shipping cost is real and which carrier charge it is', () => {
    expect(tituloCosto({ precio_costo_pdf: null, fuente_costo_envio: 'real_flex' })).toBe('Envío: costo real (etiqueta Flex)');
    expect(tituloCosto({ precio_costo_pdf: null, fuente_costo_envio: 'real_enviopack' })).toBe('Envío: costo real (cargo EnvioPack)');
  });

  it('says a shipping cost is estimated and from what', () => {
    expect(tituloCosto({ fuente_costo_envio: 'estimado_cp' })).toBe('Envío: costo estimado (envíos previos al mismo código postal)');
    expect(tituloCosto({ fuente_costo_envio: 'estimado_cordon' })).toBe('Envío: costo estimado (envíos previos al mismo cordón)');
    expect(tituloCosto({ fuente_costo_envio: 'estimado_localidad' })).toBe('Envío: costo estimado (envíos previos a la misma localidad)');
  });

  it('says when the stored shipping cost is out of date', () => {
    expect(tituloCosto({ fuente_costo_envio: 'pendiente' })).toBe('Envío: el costo guardado no es el actual, falta recalcularlo');
  });

  it('says a shipping line costed by hand carries the whole shipment', () => {
    expect(tituloCosto({ precio_costo_pdf: 40000, fuente_costo_envio: 'manual' })).toBe(
      'Envío: costo cargado a mano, es el de todo el envío',
    );
  });

  it('gives no title without PDF cost or shipping source', () => {
    expect(tituloCosto({ precio_costo_pdf: null, fuente_costo_envio: null })).toBeUndefined();
  });
});
