import { describe, expect, it } from 'vitest';
import { formatTamano, problemaDeDocumentos } from './tacticalDocumentos';

const archivo = (name, size = 100) => ({ name, size });

describe('problemaDeDocumentos', () => {
  it('takes images and PDFs, whatever the extension case', () => {
    expect(problemaDeDocumentos([archivo('nc.pdf'), archivo('a.JPG'), archivo('b.jpeg'), archivo('c.png'), archivo('d.webp')])).toBeNull();
  });

  it.each([
    ['planilla.xlsx'],
    ['nota.docx'],
    ['pagina.html'],
    ['logo.svg'],
    ['sin-extension'],
  ])('refuses %s naming it', (nombre) => {
    expect(problemaDeDocumentos([archivo('nc.pdf'), archivo(nombre)])).toBe(`«${nombre}» no es una imagen (JPG, PNG, WebP) ni un PDF.`);
  });

  it('refuses a file over 10 MB and more than 10 at once', () => {
    expect(problemaDeDocumentos([archivo('grande.pdf', 10 * 1024 * 1024 + 1)])).toBe('«grande.pdf» pesa más de 10 MB.');
    expect(problemaDeDocumentos(Array.from({ length: 11 }, (_, i) => archivo(`${i}.pdf`)))).toBe('Se suben hasta 10 archivos a la vez.');
  });
});

describe('formatTamano', () => {
  it('reads bytes, KB and MB in es-AR', () => {
    expect(formatTamano(820)).toBe('820 B');
    expect(formatTamano(14_541)).toBe('14,2 KB');
    expect(formatTamano(1_363_149)).toBe('1,3 MB');
  });
});
