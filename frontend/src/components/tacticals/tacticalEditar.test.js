/**
 * tacticalEditar: the Editar dialog's values and the body of `PATCH /tacticals/{id}` (tacticals F1): only the name,
 * the note, the end date and each line's caps, and only what changed.
 */
import { describe, it, expect } from 'vitest';
import { TACTICAL_BPS, TACTICAL_REBATE } from './tacticalsFixtures';
import { cambiosSeguros, cuerpoDeEdicion, problemaDeEdicion, valoresDeEdicion } from './tacticalEditar';

describe('valoresDeEdicion', () => {
  it("one row per line with its caps and the most any of its children already used", () => {
    const valores = valoresDeEdicion({ ...TACTICAL_BPS, nota: 'Por mail' });

    expect({ ...valores, lineas: undefined }).toEqual({ nombre: 'Tacticals BPS Noviembre Q1FY27', nota: 'Por mail', fechaHasta: '2026-11-30' });
    expect(valores.lineas).toEqual([
      { linea: 1, titulo: '2 productos, cada uno con su tope', topeUnidades: '90', topeMonto: '', usadas: 62, usados: [{ moneda: 'USD', monto: 12760 }], monedaTope: 'USD', admiteTopes: true },
      { linea: 2, titulo: '2 productos con un tope compartido', topeUnidades: '300', topeMonto: '3000', usadas: 132, usados: [{ moneda: 'USD', monto: 1584 }], monedaTope: 'USD', admiteTopes: true },
    ]);
  });

  it("a cap is typed in the tactical's currency, not in the currency a % line used (vpfdiseno #2394)", () => {
    // An ARS tactical's uncapped % over USD-costed products reads what it used in USD (S1), but a cap typed in the
    // dialog is stored in ARS (`moneda_de_costo`): the field says ARS.
    const linea = { ...TACTICAL_REBATE.lineas[0], moneda: 'USD', montos_usados: [{ moneda: 'USD', monto: '38.43' }] };

    expect(valoresDeEdicion({ ...TACTICAL_REBATE, lineas: [linea] }).lineas[0].monedaTope).toBe('ARS');
  });

  it("a USD tactical's uncapped % line stored in ARS takes its cap in USD, the currency a capped % is stored in", () => {
    const linea = { ...TACTICAL_REBATE.lineas[0], moneda: 'ARS', tope_monto: null };

    expect(valoresDeEdicion({ ...TACTICAL_REBATE, moneda: 'USD', tc_modo: 'al_cobro', lineas: [linea] }).lineas[0].monedaTope).toBe('USD');
  });

  it('a % cost line over USD and ARS products keeps what it used in each currency (sell in incident S1)', () => {
    const linea = {
      ...TACTICAL_REBATE.lineas[0],
      montos_usados: [
        { moneda: 'ARS', monto: '9668.48' },
        { moneda: 'USD', monto: '38.43' },
      ],
      monto_usado: '9668.48',
    };

    expect(valoresDeEdicion({ ...TACTICAL_REBATE, lineas: [linea] }).lineas[0].usados).toEqual([
      { moneda: 'ARS', monto: 9668.48 },
      { moneda: 'USD', monto: 38.43 },
    ]);
  });

  it('a product line that comes without its products still opens', () => {
    const tactical = { ...TACTICAL_REBATE, lineas: [{ ...TACTICAL_REBATE.lineas[0], alcance: 'productos', productos: null }] };

    expect(valoresDeEdicion(tactical).lineas[0].titulo).toBe('0 productos');
  });

  it('a monto total line takes no caps', () => {
    const tactical = { ...TACTICAL_REBATE, lineas: [{ ...TACTICAL_REBATE.lineas[0], modo_monto: 'monto_total' }] };

    expect(valoresDeEdicion(tactical).lineas[0]).toMatchObject({ titulo: 'Marca HP', admiteTopes: false });
  });
});

describe('cuerpoDeEdicion', () => {
  it('sends only what changed; an emptied cap goes as null, which removes it', () => {
    const valores = valoresDeEdicion(TACTICAL_BPS);
    valores.nombre = 'Tacticals BPS Diciembre';
    valores.fechaHasta = '2026-12-31';
    valores.lineas[0].topeUnidades = '120';
    valores.lineas[1].topeMonto = '';

    expect(cuerpoDeEdicion(TACTICAL_BPS, valores)).toEqual({
      nombre: 'Tacticals BPS Diciembre',
      fecha_hasta: '2026-12-31',
      lineas: [
        { linea: 1, tope_unidades: 120 },
        { linea: 2, tope_monto: null },
      ],
    });
    expect(cuerpoDeEdicion(TACTICAL_BPS, valoresDeEdicion(TACTICAL_BPS))).toEqual({});
  });

  it('reads amounts as the screen types them (es-AR)', () => {
    const valores = valoresDeEdicion(TACTICAL_BPS);
    valores.lineas[1].topeMonto = '3.500,50';
    valores.nota = '  ';

    expect(cuerpoDeEdicion({ ...TACTICAL_BPS, nota: 'Vieja' }, valores)).toEqual({
      nota: null,
      lineas: [{ linea: 2, tope_monto: 3500.5 }],
    });
  });
});

describe('problemaDeEdicion', () => {
  it('stops an empty name, a missing end date and a cap that is not a whole number', () => {
    const ok = valoresDeEdicion(TACTICAL_BPS);
    expect(problemaDeEdicion(ok)).toBeNull();
    expect(problemaDeEdicion({ ...ok, nombre: ' ' })).toBe('El nombre no puede quedar vacío.');
    expect(problemaDeEdicion({ ...ok, fechaHasta: '' })).toBe('Elegí la fecha hasta.');
    const mal = { ...ok, lineas: [{ ...ok.lineas[0], topeUnidades: '1,5' }, ok.lineas[1]] };
    expect(problemaDeEdicion(mal)).toBe('La línea 1 tiene un tope de unidades que no es un número entero.');
    const ilegible = { ...ok, lineas: [ok.lineas[0], { ...ok.lineas[1], topeMonto: 'abc' }] };
    expect(problemaDeEdicion(ilegible)).toBe('La línea 2 tiene un tope de monto que no es un número.');
  });
});

describe('an invoice tactical (factura sin fecha S4)', () => {
  it('has no end date to check or send', () => {
    const tactical = { ...TACTICAL_REBATE, fecha_hasta: '2026-03-10', por_factura: true };
    const valores = { ...valoresDeEdicion(tactical), fechaHasta: '' };

    expect(problemaDeEdicion(valores, true)).toBeNull();
    expect(problemaDeEdicion(valores)).toBe('Elegí la fecha hasta.');
    expect(cuerpoDeEdicion(tactical, { ...valoresDeEdicion(tactical), nombre: 'Otro' })).toEqual({ nombre: 'Otro' });
  });
});

describe('cambiosSeguros (a collected tactical in the full form, owner 18/12)', () => {
  const cuerpo = (cambios = {}, lineas = [{}, {}]) => ({
    tipo: 'sell_out',
    nombre: 'BPS',
    nota: null,
    fecha_desde: '2026-11-01',
    fecha_hasta: '2026-11-30',
    moneda: 'USD',
    lineas: lineas.map((l, i) => ({ alcance: 'marca', marca: 'HP', valor: 10 + i, tope_unidades: 100, tope_monto: null, ...l })),
    ...cambios,
  });

  it('sends only the safe fields that changed, each line by its number', () => {
    const despues = cuerpo({ nombre: 'BPS Nov', nota: 'ok', fecha_hasta: '2026-12-15' }, [{}, { tope_unidades: null, tope_monto: 500 }]);
    expect(cambiosSeguros(cuerpo(), despues)).toEqual({
      nombre: 'BPS Nov',
      nota: 'ok',
      fecha_hasta: '2026-12-15',
      lineas: [{ linea: 2, tope_unidades: null, tope_monto: 500 }],
    });
  });

  it('nothing changed is an empty body', () => {
    expect(cambiosSeguros(cuerpo(), cuerpo())).toEqual({});
  });

  it.each([
    ['a value', cuerpo({}, [{}, { valor: 99 }])],
    ['a start date', cuerpo({ fecha_desde: '2026-11-02' })],
    ['the currency', cuerpo({ moneda: 'ARS' })],
    ['a line more', cuerpo({}, [{}, {}, {}])],
    ['a line less', cuerpo({}, [{}])],
  ])('any other change (%s) is null', (_, despues) => {
    expect(cambiosSeguros(cuerpo(), despues)).toBeNull();
  });
});
