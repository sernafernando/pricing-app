import { describe, it, expect } from 'vitest';
import { enDolares, monto, montoOtraMoneda } from './tiendaMoneda';

// Tienda shows Gremio and Sugerido in pesos or, with their toggle, in dollars at the day's dollar (Daniela D3e):
// one conversion for both, so the same pesos always give the same dollars.
describe('tiendaMoneda', () => {
  it('the same pesos give the same dollars for Sugerido and Gremio', () => {
    const sugerido = monto(40470, enDolares(true, 1000), 1000);
    const gremio = monto(40470, enDolares(true, 1000), 1000);
    expect(sugerido).toBe('U$S 40,47');
    expect(gremio).toBe(sugerido);
  });

  it('shows pesos with the toggle off', () => {
    expect(monto(40470, enDolares(false, 1000), 1000)).toBe('$ 40.470,00');
  });

  it('keeps pesos without a dollar, also when the dollar is 0', () => {
    expect(enDolares(true, null)).toBe(false);
    expect(enDolares(true, 0)).toBe(false);
    expect(monto(40470, enDolares(true, 0), 0)).toBe('$ 40.470,00');
  });

  it('a missing amount is a dash, never U$S 0,00 or $ 0,00', () => {
    expect(monto(null, true, 1000)).toBe('—');
    expect(monto(undefined, false, 1000)).toBe('—');
  });

  it('the other currency is the one the toggle is not showing, and nothing without a dollar', () => {
    expect(montoOtraMoneda(40470, true, 1000)).toBe('$ 40.470,00');
    expect(montoOtraMoneda(40470, false, 1000)).toBe('U$S 40,47');
    expect(montoOtraMoneda(40470, false, 0)).toBe(null);
    expect(montoOtraMoneda(null, false, 1000)).toBe(null);
  });
});
