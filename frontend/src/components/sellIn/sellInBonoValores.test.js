/**
 * sellInBonoValores — a brand bonus narrowed to one category (SISO S3, loaded from a tactical): the Bonos panel shows
 * it and keeps it on an edit, but does not offer it (L7 D3).
 */
import { describe, it, expect } from 'vitest';
import { BONO_VACIO, alcanceDeBono, bodyDeBono, bonoCompleto, valoresDeBono } from './sellInBonoValores';

const BONO = {
  alcance: 'marca',
  marca: 'TP-LINK',
  categoria: 'Routers',
  base: 'costo_venta',
  tipo: 'porcentaje',
  porcentaje: '3.0000',
  moneda: 'ARS',
  fecha_desde: '2026-11-01',
  fecha_hasta: '2026-11-30',
};

describe('a brand bonus with a category (SISO S3)', () => {
  it('reads "Marca TP-LINK · Routers"; a plain brand bonus still reads "Marca TP-LINK"', () => {
    expect(alcanceDeBono(BONO)).toBe('Marca TP-LINK · Routers');
    expect(alcanceDeBono({ ...BONO, categoria: null })).toBe('Marca TP-LINK');
  });

  it('an edit keeps its category, so the scope never widens to the whole brand', () => {
    const body = bodyDeBono(valoresDeBono(BONO));
    expect(body).toEqual(expect.objectContaining({ alcance: 'marca', marca: 'TP-LINK', categoria: 'Routers' }));
  });

  it('a category picked on a category bonus is not sent once the bonus becomes a brand one', () => {
    const body = bodyDeBono({ ...BONO_VACIO, alcance: 'marca', marca: 'HP', categoria: 'Routers' }, true);
    expect(body).not.toHaveProperty('categoria');
  });
});

describe('a per-unit invoice bonus whose products carry their own amounts (owner 2026-12-29)', () => {
  const bono = {
    alcance: 'factura', tipo: 'por_unidad', monto_unit: null, porcentaje: null, pedido_id: 5, pedido_numero: 'P-1', modelos: [],
    moneda: 'USD', fecha_desde: '2026-11-01', fecha_hasta: '2026-11-01', base: 'factura', descripcion: 'Rebate',
  };

  it('can be saved with no amount, which goes as null', () => {
    const valores = valoresDeBono(bono);
    expect(bonoCompleto(valores)).toBe(true);
    expect(bodyDeBono(valores).monto_unit).toBeNull();
  });

  it('asks for one as soon as it is anything else', () => {
    expect(bonoCompleto({ ...valoresDeBono(bono), tipo: 'porcentaje' })).toBe(false);
    expect(bonoCompleto({ ...valoresDeBono(bono), alcance: 'marca', marca: 'HP' })).toBe(false);
    expect(bonoCompleto(valoresDeBono({ ...bono, monto_unit: '2.00' }))).toBe(true);
  });
});
