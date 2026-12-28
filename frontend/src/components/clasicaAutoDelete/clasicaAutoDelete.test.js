import { describe, expect, it } from 'vitest';
import { deletionsUrl } from './clasicaAutoDelete';

const search = (codigo) => new URLSearchParams(deletionsUrl(codigo).split('?')[1]).get('buscar');

describe('deletionsUrl', () => {
  it('asks for the whole code', () => {
    expect(search('COD-9')).toBe('codigo:COD-9');
    expect(search('COD 9')).toBe('codigo:COD 9');
  });

  // The search trims the text and compares it with the stored code: such a code is never equal to its trimmed self.
  it('asks for a code that starts or ends with a space without the exact operator', () => {
    expect(search('COD-9 ')).toBe('COD-9');
    expect(search(' COD-9')).toBe('COD-9');
  });
});
