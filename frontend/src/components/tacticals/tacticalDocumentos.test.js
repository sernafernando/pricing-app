import { describe, expect, it } from 'vitest';
import { formatTamano, mensajeDeSubida, problemaDeArchivo } from './tacticalDocumentos';

const archivo = (name, size = 100) => ({ name, size });

describe('problemaDeArchivo', () => {
  it.each(['nc.pdf', 'a.JPG', 'b.jpeg', 'c.png', 'd.webp'])('takes %s', (nombre) => {
    expect(problemaDeArchivo(archivo(nombre))).toBeNull();
  });

  it.each(['planilla.xlsx', 'nota.docx', 'pagina.html', 'logo.svg', 'sin-extension'])('refuses %s naming it', (nombre) => {
    expect(problemaDeArchivo(archivo(nombre))).toBe(`«${nombre}» no es una imagen (JPG, PNG, WebP) ni un PDF.`);
  });

  it('refuses a file over 10 MB; exactly 10 MB goes', () => {
    expect(problemaDeArchivo(archivo('grande.pdf', 10 * 1024 * 1024 + 1))).toBe('«grande.pdf» pesa más de 10 MB.');
    expect(problemaDeArchivo(archivo('justo.pdf', 10 * 1024 * 1024))).toBeNull();
  });
});

describe('mensajeDeSubida', () => {
  it('says a 413 is a size problem, naming the file', () => {
    expect(mensajeDeSubida({ response: { status: 413, data: '<html>413</html>' } }, 'nc.pdf')).toBe(
      '«nc.pdf» es demasiado grande para subirlo (máximo 10 MB).',
    );
  });

  it("shows the server's message, else a generic one naming the file", () => {
    const rechazo = { response: { status: 422, data: { error: { message: '«nc.pdf» no es una imagen (JPG, PNG, WebP) ni un PDF' } } } };
    expect(mensajeDeSubida(rechazo, 'nc.pdf')).toBe('«nc.pdf» no es una imagen (JPG, PNG, WebP) ni un PDF');
    expect(mensajeDeSubida(new Error('Network Error'), 'nc.pdf')).toBe('No se pudo subir «nc.pdf».');
  });
});

describe('formatTamano', () => {
  it('reads bytes, KB and MB in es-AR', () => {
    expect(formatTamano(820)).toBe('820 B');
    expect(formatTamano(14_541)).toBe('14,2 KB');
    expect(formatTamano(1_363_149)).toBe('1,3 MB');
  });
});
