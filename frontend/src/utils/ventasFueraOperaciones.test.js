/**
 * ODD `vpf-operaciones` S2/S3e: the query the PDF operations list sends (contract of GET /operaciones/listado),
 * the facets it reads and the shape a PDF line takes to open the reused ModalEditarCosto.
 */
import { describe, it, expect } from 'vitest';
import {
  buildListadoParams,
  cuponDe,
  envioDe,
  facetas,
  lineaParaModalCosto,
  tituloCosto,
  CAUSAS_SIN_PRODUCTO,
} from './ventasFueraOperaciones';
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
      costo_d_factor: 1.065,
    });
  });

  it('takes Costo D from the document (the dated admin constant the list sends), never a fixed 1,065', () => {
    const linea = { cantidad: 1, precio: 9000, precio_costo: 5000, item_id: 701, codigo: 'X', articulo: 'Y' };
    expect(lineaParaModalCosto(linea, { fecha: '2026-12-01', costo_d_factor: 1.08 })).toMatchObject({
      costo_pesos_sin_iva: 5400,
      costo_d_factor: 1.08,
    });
    // Without the factor there is no Costo D to show: unknown (null), never a guessed 1,065.
    expect(lineaParaModalCosto(linea, { fecha: '2026-12-01' })).toMatchObject({
      costo_pesos_sin_iva: null,
      costo_d_factor: null,
    });
  });

  it('a shipping line has no Costo D, a product of the catalogue or typed by hand: its cost as is', () => {
    const linea = { cantidad: 1, precio: 9000, precio_costo: 6000, sin_costo_d: true, item_id: 2953, codigo: null, articulo: 'Envio tienda nube' };
    expect(lineaParaModalCosto(linea, { fecha: '2026-12-01' })).toMatchObject({ costo_pesos_sin_iva: 6000, sin_costo_d: true });
    expect(lineaParaModalCosto({ ...linea, item_id: null, articulo: 'Envio moto' }, { fecha: '2026-12-01', costo_d_factor: 1.065 })).toMatchObject({
      costo_pesos_sin_iva: 6000,
      sin_costo_d: true,
    });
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

  it('says when nobody knows the shipping cost yet', () => {
    expect(tituloCosto({ fuente_costo_envio: 'desconocido' })).toBe(
      'Envío: costo desconocido (todavía no hay etiqueta, cargo ni envíos previos a ese destino)',
    );
  });

  it('says a Tienda Nube coupon line is a discount without cost', () => {
    expect(tituloCosto({ item_id: 2956, precio_costo_pdf: null })).toBe(
      'Descuento cupón Tienda Nube: baja el valor de la factura y no tiene costo',
    );
    expect(tituloCosto({ item_id: 4709, precio_costo_pdf: null })).toBe(
      'Descuento cupón Tienda Nube: baja el valor de la factura y no tiene costo',
    );
  });
});

const lineaDe = (extra) => ({ item_id: 7001, precio: 1000, fuente_costo_envio: null, ...extra });

describe('envioDe', () => {
  it('tells the order whether its shipping cost is real, estimated, unknown or to recompute', () => {
    const op = (fuente) => ({ lineas: [lineaDe(), lineaDe({ item_id: 2953, fuente_costo_envio: fuente })] });
    expect(envioDe(op('real_enviopack'))).toEqual({
      texto: 'Envío real',
      tone: 'success',
      titulo: 'Envío: costo real (cargo EnvioPack)',
    });
    expect(envioDe(op('estimado_cp'))).toEqual({
      texto: 'Envío estimado',
      tone: 'info',
      titulo: 'Envío: costo estimado (envíos previos al mismo código postal)',
    });
    expect(envioDe(op('desconocido'))).toMatchObject({ texto: 'Envío sin costo', tone: 'warning' });
    expect(envioDe(op('pendiente'))).toMatchObject({ texto: 'Envío a recalcular', tone: 'warning' });
    expect(envioDe(op('manual'))).toEqual({
      texto: 'Envío manual',
      tone: 'neutral',
      titulo: 'Envío: costo cargado a mano, es el de todo el envío',
    });
  });

  it('says nothing for an order without a shipment source', () => {
    expect(envioDe({ lineas: [lineaDe(), lineaDe({ item_id: 460 })] })).toBeNull();
    expect(envioDe({ lineas: [] })).toBeNull();
    expect(envioDe({})).toBeNull();
  });
});

describe('cuponDe', () => {
  it('adds the Tienda Nube coupon lines of the order, never the payment discount', () => {
    const op = {
      lineas: [lineaDe(), lineaDe({ item_id: 2956, precio: -1500 }), lineaDe({ item_id: 4709, precio: -500 }), lineaDe({ item_id: 2954, precio: -900 })],
    };
    expect(cuponDe(op)).toBe(-2000);
  });

  it('is null for an order without a coupon', () => {
    expect(cuponDe({ lineas: [lineaDe(), lineaDe({ item_id: 2954, precio: -900 })] })).toBeNull();
    expect(cuponDe({})).toBeNull();
  });
});
