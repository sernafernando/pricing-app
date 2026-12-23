/**
 * A customer's Anura calls in the customer detail of the Clientes view (anura-etapa1 S3): the last contact by call or
 * WhatsApp with the days since, and each call (date and time, incoming or outgoing, answered, duration, internal
 * account, recorded). Read from `/ml-metricas/board/clientes/llamadas`.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import api from '../../services/api';
import ClienteLlamadas from './ClienteLlamadas';

vi.mock('../../services/api', () => ({ default: { get: vi.fn() } }));
const perms = vi.hoisted(() => ({ granted: [] }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => perms.granted.includes(code) }),
}));

const URL = '/ml-metricas/board/clientes/llamadas';

const RESPUESTA = {
  llamadas: [
    { anura_id: 7, fecha: '2026-12-02T13:05:00Z', entrante: true, atendida: true, duracion_seg: 125, quien: 'Interno 201', grabada: true, suelta: false },
    { anura_id: 6, fecha: '2026-12-01T19:30:00Z', entrante: false, atendida: false, duracion_seg: 0, quien: 'Ventas1', grabada: false, suelta: true },
  ],
  ultimo_contacto: '2026-12-02T13:05:00Z',
  ultimo_contacto_canal: 'llamada',
  dias_sin_contacto: 1,
};

beforeEach(() => {
  vi.mocked(api.get).mockReset();
  perms.granted = [];
});

afterEach(() => {
  vi.restoreAllMocks(); // the window.URL spies of the recording tests
});

describe('ClienteLlamadas', () => {
  it('asks the customer calls with the view canal only', async () => {
    vi.mocked(api.get).mockResolvedValue({ data: RESPUESTA });
    render(<ClienteLlamadas cliente="c:100" nombre="Cliente Uno" canal="fuera" />);

    await screen.findByRole('table', { name: 'Llamadas de Cliente Uno' });
    expect(api.get).toHaveBeenCalledWith(URL, { params: { canal: 'fuera', cliente: 'c:100' } });
  });

  it('shows the last contact, the days without contact and every call', async () => {
    vi.mocked(api.get).mockResolvedValue({ data: RESPUESTA });
    render(<ClienteLlamadas cliente="c:100" nombre="Cliente Uno" canal="fuera" />);

    const tabla = await screen.findByRole('table', { name: 'Llamadas de Cliente Uno' });
    expect(screen.getByText('Último contacto')).toBeInTheDocument();
    expect(screen.getByText(/02\/12\/2026.*por llamada/)).toBeInTheDocument();
    expect(screen.getByText('1 día sin contacto')).toBeInTheDocument();

    const filas = within(tabla).getAllByRole('row').slice(1);
    expect(within(filas[0]).getByText('02/12/2026 10:05')).toBeInTheDocument();
    expect(within(filas[0]).getByText('Entrante')).toBeInTheDocument();
    expect(within(filas[0]).getByText('2:05')).toBeInTheDocument();
    expect(within(filas[0]).getByText('Interno 201')).toBeInTheDocument();
    expect(within(filas[0]).getAllByText('Sí')).toHaveLength(2);
    expect(within(filas[1]).getByText('Saliente (tramo sin unir)')).toBeInTheDocument();
    expect(within(filas[1]).getAllByText('No')).toHaveLength(2);
    expect(within(filas[1]).getByText('Ventas1')).toBeInTheDocument();
  });

  it('says WhatsApp when the last contact was a chat, and when there is none', async () => {
    vi.mocked(api.get).mockResolvedValueOnce({
      data: { llamadas: [], ultimo_contacto: '2026-11-28T15:00:00Z', ultimo_contacto_canal: 'whatsapp', dias_sin_contacto: 5 },
    });
    const { unmount } = render(<ClienteLlamadas cliente="c:100" nombre="Cliente Uno" canal="fuera" />);
    expect(await screen.findByText(/28\/11\/2026.*por WhatsApp/)).toBeInTheDocument();
    expect(screen.getByText('5 días sin contacto')).toBeInTheDocument();
    expect(screen.getByText('Sin llamadas registradas.')).toBeInTheDocument();
    unmount();

    vi.mocked(api.get).mockResolvedValueOnce({
      data: { llamadas: [], ultimo_contacto: null, ultimo_contacto_canal: null, dias_sin_contacto: null },
    });
    render(<ClienteLlamadas cliente="c:100" nombre="Cliente Uno" canal="fuera" />);
    expect(await screen.findByText('Sin contacto registrado')).toBeInTheDocument();
  });

  it('offers no play button without clientes.escuchar_llamadas', async () => {
    vi.mocked(api.get).mockResolvedValue({ data: RESPUESTA });
    render(<ClienteLlamadas cliente="c:100" nombre="Cliente Uno" canal="fuera" />);
    await screen.findByRole('table', { name: 'Llamadas de Cliente Uno' });
    expect(screen.queryByRole('button', { name: /Escuchar/ })).not.toBeInTheDocument();
  });

  it('plays a recorded call through Pricing and frees the audio when it closes', async () => {
    perms.granted = ['clientes.escuchar_llamadas'];
    const blob = new Blob(['ID3'], { type: 'audio/mpeg' });
    const crear = vi.spyOn(window.URL, 'createObjectURL').mockReturnValue('blob:grabacion-7');
    const liberar = vi.spyOn(window.URL, 'revokeObjectURL').mockImplementation(() => {});
    vi.mocked(api.get).mockResolvedValueOnce({ data: RESPUESTA }).mockResolvedValueOnce({ data: blob });
    const { unmount } = render(<ClienteLlamadas cliente="c:100" nombre="Cliente Uno" canal="fuera" />);

    const tabla = await screen.findByRole('table', { name: 'Llamadas de Cliente Uno' });
    const [grabada, sinGrabar] = within(tabla).getAllByRole('row').slice(1);
    expect(within(sinGrabar).queryByRole('button')).not.toBeInTheDocument();
    fireEvent.click(within(grabada).getByRole('button', { name: 'Escuchar la grabación del 02/12/2026 10:05' }));

    const audio = await screen.findByLabelText('Grabación del 02/12/2026 10:05');
    expect(audio.tagName).toBe('AUDIO');
    expect(audio).toHaveAttribute('src', 'blob:grabacion-7');
    expect(api.get).toHaveBeenLastCalledWith(`${URL}/7/grabacion`, {
      params: { canal: 'fuera', cliente: 'c:100' },
      responseType: 'blob',
    });
    expect(crear).toHaveBeenCalledWith(blob);

    unmount();
    expect(liberar).toHaveBeenCalledWith('blob:grabacion-7');
  });

  it('says when a recording could not be played', async () => {
    perms.granted = ['clientes.escuchar_llamadas'];
    vi.mocked(api.get).mockResolvedValueOnce({ data: RESPUESTA }).mockRejectedValueOnce(new Error('502'));
    render(<ClienteLlamadas cliente="c:100" nombre="Cliente Uno" canal="fuera" />);

    fireEvent.click(await screen.findByRole('button', { name: /Escuchar la grabación/ }));

    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo reproducir la grabación.');
    expect(screen.getByRole('table', { name: 'Llamadas de Cliente Uno' })).toBeInTheDocument();
  });

  it('says when the calls could not be loaded', async () => {
    vi.mocked(api.get).mockRejectedValue(new Error('500'));
    render(<ClienteLlamadas cliente="c:100" nombre="Cliente Uno" canal="fuera" />);
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudieron cargar las llamadas del cliente.');
  });
});
