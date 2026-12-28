/**
 * The ficha's "Imágenes" tab (abm-variantes-e-imagenes): the base's photo with its marked screen, the processor's logo,
 * and one image per product of the family; what cannot be built says why and stays out of the zip.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import FichaImagenes from './FichaImagenes';
import { enTurno } from './imagenes';
import { productoImagenesAPI } from '../../services/api';

vi.mock('../../services/api', () => ({
  default: { get: vi.fn() },
  productoImagenesAPI: { leer: vi.fn(), subirFoto: vi.fn(), subirLogo: vi.fn(), volverAlLogoDeFabrica: vi.fn(), marcarPantalla: vi.fn(), foto: vi.fn(), imagen: vi.fn(), zip: vi.fn() },
}));

const COD = '199272074984';
const ESQUINAS = [[200, 100], [1000, 100], [1000, 600], [200, 600]];
const SPECS = {};

const imagen = (item_id, sufijo, over = {}) => ({
  item_id,
  codigo: sufijo ? `${COD}-${sufijo}` : COD,
  sufijo,
  ram_gb: 16,
  disco_gb: 512,
  so_nombre: 'FreeDOS',
  so_edicion: null,
  problema: null,
  cargar_en: null,
  version: `v${item_id}`,
  ...over,
});
const OB = imagen(103, 'OB', { ram_gb: null, disco_gb: null, so_nombre: null, version: null, cargar_en: 103, problema: 'No se entiende «OB». Faltan RAM, disco y sistema' });

const datos = (over = {}) => ({
  item_id: 100,
  codigo: COD,
  foto: { ancho: 1200, alto: 900, esquinas: ESQUINAS, pantalla: 'negra', version: 'f1' },
  linea: 'Ryzen 5',
  procesador: 'AMD Ryzen 5',
  pantalla: '14" WUXGA',
  logo: 'fabrica',
  logo_fabrica: true,
  falta: null,
  listas: 2,
  imagenes: [imagen(100, null), OB, imagen(101, '1TWH', { disco_gb: 1024, so_nombre: 'Windows', so_edicion: 'Home' })],
  can_edit: true,
  ...over,
});

const blob = { data: new Blob(['x']) };
const archivo = () => new File(['x'], 'foto.png', { type: 'image/png' });
const abrir = async (over = {}, props = {}) => {
  productoImagenesAPI.leer.mockResolvedValue({ data: datos(over) });
  render(<FichaImagenes itemId={100} specs={SPECS} {...props} />);
  await screen.findByRole('heading', { name: /Imágenes/ });
  return userEvent.setup();
};

beforeEach(() => {
  vi.resetAllMocks();
  productoImagenesAPI.foto.mockResolvedValue(blob);
  productoImagenesAPI.imagen.mockResolvedValue(blob);
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() }));
});
afterEach(() => vi.unstubAllGlobals());

describe('Imágenes: the built images', () => {
  it('shows each one with its code and data, and marks the one that lacks facts', async () => {
    const onAbrir = vi.fn();
    const user = await abrir({}, { onAbrir });

    expect(screen.getByText('2 de 3')).toBeInTheDocument();
    expect(await screen.findByAltText(`Imagen de ${COD}-1TWH`)).toBeInTheDocument();
    expect(screen.getByText('16 GB · 1 TB · Windows Home')).toBeInTheDocument();
    expect(productoImagenesAPI.imagen).toHaveBeenCalledTimes(2);
    expect(productoImagenesAPI.imagen).toHaveBeenCalledWith(100, 101, 'v101', expect.anything());

    const rara = screen.getByText(OB.problema).closest('li');
    expect(within(rara).getByText('No va en el zip')).toBeInTheDocument();
    await user.click(within(rara).getByRole('button', { name: `Cargar a mano ${COD}-OB` }));
    expect(onAbrir).toHaveBeenCalledWith(103);
  });

  it('downloads the zip with the ready ones, and says why when it fails', async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    const user = await abrir();
    productoImagenesAPI.zip.mockResolvedValueOnce({ ...blob, headers: { 'content-disposition': `attachment; filename="${COD}-imagenes.zip"` } });
    await user.click(screen.getByRole('button', { name: 'Descargar zip (2)' }));
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(click.mock.contexts[0].download).toBe(`${COD}-imagenes.zip`);

    productoImagenesAPI.zip.mockRejectedValueOnce({
      response: { data: { text: async () => JSON.stringify({ error: { message: 'No está el archivo en el servidor. Subilo de nuevo' } }) } },
    });
    await user.click(await screen.findByRole('button', { name: 'Descargar zip (2)' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('No está el archivo en el servidor. Subilo de nuevo');
    click.mockRestore();
  });

  it('asks for the images a few at a time and never for one that is no longer needed', async () => {
    const sueltas = [];
    const pedir = vi.fn(() => new Promise((resolve) => sueltas.push(resolve)));
    const vivo = new AbortController().signal;
    const cancelado = new AbortController();
    const turnos = [vivo, vivo, vivo, cancelado.signal, vivo].map((signal) => enTurno(pedir, signal).catch(() => 'cancelado'));
    cancelado.abort();
    await waitFor(() => expect(pedir).toHaveBeenCalledTimes(3));
    sueltas[0]('a');
    await waitFor(() => expect(pedir).toHaveBeenCalledTimes(4));
    sueltas.slice(1).forEach((soltar) => soltar('b'));
    expect(await Promise.all(turnos)).toEqual(['a', 'b', 'b', 'cancelado', 'b']);
  });
});

describe('Imágenes: the photo, the screen and the logo', () => {
  it('starts asking for the photo, then for its screen', async () => {
    const user = await abrir({ foto: null, falta: 'foto', listas: 0, imagenes: [imagen(100, null, { version: null })] });
    expect(screen.getByText('Falta la foto de la base')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Descargar zip (0)' })).toBeDisabled();

    productoImagenesAPI.subirFoto.mockResolvedValue({
      data: datos({ foto: { ancho: 1200, alto: 1000, esquinas: null, pantalla: 'negra', version: 'f2' }, falta: 'esquinas', listas: 0, imagenes: [imagen(100, null, { version: null })] }),
    });
    const file = archivo();
    await user.upload(screen.getByLabelText('Archivo: Subir foto'), file);
    expect(productoImagenesAPI.subirFoto).toHaveBeenCalledWith(100, file);
    expect(await screen.findByText('Falta marcar la pantalla')).toBeInTheDocument();

    // A photo nobody marked can be saved as proposed.
    productoImagenesAPI.marcarPantalla.mockResolvedValue({ data: datos() });
    await screen.findByAltText('Foto de la base');
    await user.click(screen.getByRole('button', { name: 'Guardar pantalla' }));
    expect(productoImagenesAPI.marcarPantalla).toHaveBeenCalledWith(100, { esquinas: [[180, 80], [1020, 80], [1020, 550], [180, 550]], pantalla: 'negra', version: 'f2' });
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Guardar pantalla' })).not.toBeInTheDocument());
  });

  it('a corner is dragged or moved with the arrows, inside the photo, and saved with what the screen shows', async () => {
    const user = await abrir();
    const punto = await screen.findByRole('button', { name: 'Esquina de arriba a la izquierda' });
    expect(screen.queryByRole('button', { name: 'Guardar pantalla' })).not.toBeInTheDocument();
    punto.closest('svg').getBoundingClientRect = () => ({ left: 10, top: 20, width: 600, height: 450 });

    fireEvent.pointerDown(punto, { button: 0, pointerId: 1 });
    fireEvent.pointerMove(punto, { clientX: 120, clientY: 0, pointerId: 1 });
    fireEvent.pointerUp(punto, { pointerId: 1 });
    fireEvent.pointerMove(punto, { clientX: 400, clientY: 400, pointerId: 1 });
    punto.focus();
    await user.keyboard('{ArrowRight}{Shift>}{ArrowDown}{/Shift}');
    await user.selectOptions(screen.getByLabelText('En la foto, la pantalla está'), 'windows');

    productoImagenesAPI.marcarPantalla.mockResolvedValue({ data: datos() });
    await user.click(screen.getByRole('button', { name: 'Guardar pantalla' }));
    expect(productoImagenesAPI.marcarPantalla).toHaveBeenCalledWith(100, { esquinas: [[221, 10], ...ESQUINAS.slice(1)], pantalla: 'windows', version: 'f1' });
  });

  it('a refused save says why and keeps what was marked', async () => {
    const user = await abrir();
    (await screen.findByRole('button', { name: 'Esquina de abajo a la derecha' })).focus();
    await user.keyboard('{ArrowUp}');
    productoImagenesAPI.marcarPantalla.mockRejectedValue({ response: { data: { error: { message: 'Los 4 puntos tienen que marcar la pantalla, sin cruzarse' } } } });
    await user.click(screen.getByRole('button', { name: 'Guardar pantalla' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Los 4 puntos tienen que marcar la pantalla, sin cruzarse');
    expect(screen.getByRole('button', { name: 'Guardar pantalla' })).toBeEnabled();
  });

  it('a missing logo is uploaded there, for the processor line on screen', async () => {
    const sinLogo = imagen(100, null, { version: null, problema: 'Falta el logo de Ryzen 5' });
    const user = await abrir({ logo: null, logo_fabrica: false, listas: 0, imagenes: [sinLogo] });
    expect(screen.getByText('Falta el logo de Ryzen 5')).toBeInTheDocument();
    productoImagenesAPI.subirLogo.mockResolvedValue({ data: datos() });
    const file = archivo();
    await user.upload(screen.getByLabelText('Archivo: Subir logo'), file);
    expect(productoImagenesAPI.subirLogo).toHaveBeenCalledWith(100, 'Ryzen 5', file);
    expect(await screen.findByRole('button', { name: 'Cambiar logo' })).toBeInTheDocument();
  });

  it('says where the logo comes from, and goes back to the factory one', async () => {
    const user = await abrir({ logo: 'manual' });
    expect(screen.getByText('Subido a mano')).toBeInTheDocument();
    productoImagenesAPI.volverAlLogoDeFabrica.mockResolvedValue({ data: datos() });
    await user.click(screen.getByRole('button', { name: 'Volver al de fábrica' }));
    expect(productoImagenesAPI.volverAlLogoDeFabrica).toHaveBeenCalledWith(100, 'Ryzen 5');
    expect(await screen.findByText('De fábrica')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Volver al de fábrica' })).not.toBeInTheDocument();
  });

  it('a logo by hand with no factory one offers no way back', async () => {
    await abrir({ logo: 'manual', logo_fabrica: false });
    expect(screen.getByRole('button', { name: 'Cambiar logo' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Volver al de fábrica' })).not.toBeInTheDocument();
  });

  it('without the permission to edit, it only shows and downloads', async () => {
    await abrir({ can_edit: false });
    await screen.findByAltText('Foto de la base');
    expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Descargar zip (2)']);
    expect(screen.getByLabelText('En la foto, la pantalla está')).toBeDisabled();
  });

  it('says it when the images cannot be read', async () => {
    productoImagenesAPI.leer.mockRejectedValue(new Error('red'));
    render(<FichaImagenes itemId={100} specs={SPECS} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudieron cargar las imágenes. Probá de nuevo.');
  });
});
