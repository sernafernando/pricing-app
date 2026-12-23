/**
 * CRM → Equipo (D4a PR 3 "Equipo", plan crm-d4-plan.md §9 + L5 + L6): a seller × day table read from the team listing
 * (`GET /crm/actividad?desde&hasta`), with the derived and manual counters, the unclassified and unanswered counts, the
 * median response time, and nuevos clientes / conversiones when the API sends them. Mocked API; invented sellers.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import api from '../services/api';
import CrmEquipo from './CrmEquipo';

vi.mock('../services/api', () => ({ default: { get: vi.fn() } }));

const derivados = {
  conversaciones: 0,
  contactos_efectivos: 0,
  prospectos_nuevos: 0,
  cotizaciones: 0,
  seguimientos: 0,
  incidentes: 0,
  sin_clasificar: 0,
  requerian_respuesta: 0,
  respondidas: 0,
  sin_responder: 0,
  mediana_respuesta_whatsapp_min: null,
  mediana_respuesta_mail_min: null,
};

const EQUIPO = {
  desde: '2026-12-07',
  hasta: '2026-12-10',
  vendedores: [
    {
      usuario_id: 1,
      nombre: 'Vendedora Ana',
      sm_id: 31,
      dias: [
        {
          ...derivados,
          fecha: '2026-12-09',
          estado: 'cargado',
          segmento: 'CORPO',
          reuniones: 2,
          emails: 5,
          llamadas: 7,
          conversaciones: 4,
          contactos_efectivos: 3,
          cotizaciones: 2,
          sin_clasificar: 1,
          sin_responder: 2,
          respondidas_mail: 3,
          cerradas_sin_respuesta: 1,
          mediana_respuesta_whatsapp_min: 12.5,
          mediana_respuesta_mail_min: 95,
        },
      ],
    },
    {
      usuario_id: 2,
      nombre: 'Vendedor Beto',
      sm_id: 32,
      dias: [{ ...derivados, fecha: '2026-12-08', estado: 'sin_cargar' }],
    },
  ],
};

let respuesta;
afterEach(() => vi.useRealTimers());
beforeEach(() => {
  vi.clearAllMocks();
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-10T15:00:00Z')); // Thursday noon in Buenos Aires
  respuesta = EQUIPO;
  api.get.mockImplementation(() => Promise.resolve({ data: respuesta }));
});

const nombre = (texto) => screen.findByRole('cell', { name: texto });
const fila = (texto) => screen.getByRole('cell', { name: texto }).closest('tr');
const celda = (tr, columna) => {
  const indice = screen.getAllByRole('columnheader').findIndex((th) => th.textContent === columna);
  return within(tr).getAllByRole('cell')[indice];
};

describe('CrmEquipo', () => {
  it('opens on this week, Monday to today, from the team listing', async () => {
    render(<CrmEquipo />);
    await nombre('Vendedora Ana');
    expect(api.get).toHaveBeenCalledWith('/crm/actividad', { params: { desde: '2026-12-07', hasta: '2026-12-10' } });
    expect(screen.getByLabelText('Desde')).toHaveValue('2026-12-07');
    expect(screen.getByLabelText('Hasta')).toHaveValue('2026-12-10');
  });

  it('shows one row per seller and day with the derived and manual counters', async () => {
    render(<CrmEquipo />);
    const ana = (await nombre('Vendedora Ana')).closest('tr');
    expect(celda(ana, 'Día')).toHaveTextContent('mié 09/12');
    expect(celda(ana, 'Segmento')).toHaveTextContent('CORPO');
    expect(celda(ana, 'Llamadas')).toHaveTextContent('7');
    expect(celda(ana, 'Respondidas por mail')).toHaveTextContent('3');
    expect(celda(ana, 'Cerradas sin respuesta')).toHaveTextContent('1');
    expect(celda(ana, 'Conversaciones')).toHaveTextContent('4');
    expect(celda(ana, 'Sin clasificar')).toHaveTextContent('1');
    expect(celda(ana, 'Sin responder')).toHaveTextContent('2');
    // crm-mail-tiempo-respuesta S1: WhatsApp and mail apart, never one mixed median.
    expect(screen.queryByRole('columnheader', { name: 'Mediana de respuesta' })).not.toBeInTheDocument();
    expect(celda(ana, 'Respuesta WhatsApp')).toHaveTextContent('12,5 min');
    expect(celda(ana, 'Respuesta mail')).toHaveTextContent('95 min');
    expect(celda(ana, 'Contacto efectivo')).toHaveTextContent('3');
    expect(celda(ana, 'Cotización')).toHaveTextContent('2');
    expect(celda(ana, 'Reuniones / visitas')).toHaveTextContent('2');
    expect(celda(ana, 'Emails')).toHaveTextContent('5');
  });

  it('marks a day not loaded and a seller without extension', async () => {
    render(<CrmEquipo />);
    const beto = (await nombre('Vendedor Beto')).closest('tr');
    expect(celda(beto, 'Segmento')).toHaveTextContent('Sin cargar');
    expect(celda(beto, 'Llamadas')).toHaveTextContent('Sin interno');
    expect(celda(beto, 'Respuesta WhatsApp')).toHaveTextContent('—');
    expect(celda(beto, 'Respuesta mail')).toHaveTextContent('—');
    expect(celda(beto, 'Reuniones / visitas')).toHaveTextContent('—');
  });

  it('shows the whole team per day with the mail replied outside Pricing as sin asignar', async () => {
    respuesta = {
      ...EQUIPO,
      equipo: [
        {
          fecha: '2026-12-09',
          llamadas: 9,
          mediana_respuesta_whatsapp_min: 12.5,
          mediana_respuesta_mail_min: 60,
          mail_respondidos_sin_asignar: 2,
          mediana_respuesta_mail_sin_asignar_min: 30,
        },
      ],
    };
    render(<CrmEquipo />);
    const total = (await nombre('Equipo (total)')).closest('tr');
    expect(celda(total, 'Día')).toHaveTextContent('mié 09/12');
    expect(celda(total, 'Respuesta WhatsApp')).toHaveTextContent('12,5 min');
    expect(celda(total, 'Llamadas')).toHaveTextContent('9');
    expect(total).toHaveTextContent('Llamadas: no incluye las del Grupo Ventas sin atribuir.');
    expect(celda(total, 'Conversaciones')).toHaveTextContent('—');
    expect(celda(total, 'Respuesta mail')).toHaveTextContent('60 min');
    expect(total).toHaveTextContent('Mail sin asignar (respondido fuera de Pricing): 2, mediana 30 min');
  });

  it('shows nuevos clientes and conversiones only when the API sends them', async () => {
    const { unmount } = render(<CrmEquipo />);
    await nombre('Vendedora Ana');
    expect(screen.queryByRole('columnheader', { name: 'Nuevos clientes' })).not.toBeInTheDocument();
    unmount();

    respuesta = {
      ...EQUIPO,
      vendedores: EQUIPO.vendedores.map((v) => ({
        ...v,
        dias: v.dias.map((d) => ({ ...d, nuevos_clientes: v.usuario_id === 1 ? 2 : 0, conversiones: v.usuario_id === 1 ? 1 : 0 })),
      })),
    };
    render(<CrmEquipo />);
    const ana = (await nombre('Vendedora Ana')).closest('tr');
    expect(celda(ana, 'Nuevos clientes')).toHaveTextContent('2');
    expect(celda(ana, 'Conversiones')).toHaveTextContent('1');
  });

  it('shows the sales group calls nobody is known to have answered apart, only for the whole team', async () => {
    api.get.mockResolvedValue({ data: { ...EQUIPO, sin_atribuir: [{ fecha: '2026-12-09', llamadas: 4 }] } });
    render(<CrmEquipo />);
    await nombre('Vendedora Ana');
    const grupo = fila('Grupo Ventas (sin atribuir)');
    expect(celda(grupo, 'Día')).toHaveTextContent('mié 09/12');
    expect(celda(grupo, 'Llamadas')).toHaveTextContent('4');
    fireEvent.change(screen.getByLabelText('Vendedor'), { target: { value: '2' } });
    expect(screen.queryByRole('cell', { name: 'Grupo Ventas (sin atribuir)' })).not.toBeInTheDocument();
  });

  it('filters one seller without asking the API again', async () => {
    render(<CrmEquipo />);
    await nombre('Vendedora Ana');
    fireEvent.change(screen.getByLabelText('Vendedor'), { target: { value: '2' } });
    expect(screen.queryByRole('cell', { name: 'Vendedora Ana' })).not.toBeInTheDocument();
    expect(fila('Vendedor Beto')).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledTimes(1);
  });

  it('reads the new range and never opens a future day', async () => {
    render(<CrmEquipo />);
    await nombre('Vendedora Ana');
    fireEvent.change(screen.getByLabelText('Desde'), { target: { value: '2026-12-01' } });
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/crm/actividad', { params: { desde: '2026-12-01', hasta: '2026-12-10' } }),
    );
    fireEvent.change(screen.getByLabelText('Hasta'), { target: { value: '2026-12-11' } });
    expect(screen.getByLabelText('Hasta')).toHaveValue('2026-12-10');
    expect(api.get).toHaveBeenCalledTimes(2);
  });

  it('never asks for a range that starts after it ends', async () => {
    render(<CrmEquipo />);
    await nombre('Vendedora Ana');
    fireEvent.change(screen.getByLabelText('Hasta'), { target: { value: '2026-12-05' } });
    expect(screen.getByLabelText('Hasta')).toHaveValue('2026-12-10');
    expect(api.get).toHaveBeenCalledTimes(1);
  });

  it('shows the API error', async () => {
    api.get.mockRejectedValueOnce({ response: { data: { detail: 'El rango no puede superar 93 días' } } });
    render(<CrmEquipo />);
    expect(await screen.findByRole('alert')).toHaveTextContent('El rango no puede superar 93 días');
  });

  it('says so when nobody has days in the range', async () => {
    respuesta = { ...EQUIPO, vendedores: [] };
    render(<CrmEquipo />);
    expect(await screen.findByText('No hay vendedores con días en este rango.')).toBeInTheDocument();
  });

  it('never asks for more than 93 days, the most the listing serves', async () => {
    render(<CrmEquipo />);
    await nombre('Vendedora Ana');
    expect(screen.getByLabelText('Desde')).toHaveAttribute('min', '2026-09-09');
    fireEvent.change(screen.getByLabelText('Desde'), { target: { value: '2026-09-08' } });
    expect(screen.getByLabelText('Desde')).toHaveValue('2026-12-07');
    fireEvent.change(screen.getByLabelText('Desde'), { target: { value: '2026-09-09' } });
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/crm/actividad', { params: { desde: '2026-09-09', hasta: '2026-12-10' } }),
    );
    expect(screen.getByLabelText('Hasta')).toHaveAttribute('max', '2026-12-10');
    expect(api.get).toHaveBeenCalledTimes(2);
  });

  it('flags what needs attention with a label, not only a color', async () => {
    render(<CrmEquipo />);
    const ana = (await nombre('Vendedora Ana')).closest('tr');
    expect(within(celda(ana, 'Sin clasificar')).getByLabelText('Requiere atención')).toBeInTheDocument();
    expect(within(celda(ana, 'Sin responder')).getByLabelText('Requiere atención')).toBeInTheDocument();
    const beto = fila('Vendedor Beto');
    expect(within(celda(beto, 'Sin clasificar')).queryByLabelText('Requiere atención')).not.toBeInTheDocument();
    expect(screen.getAllByRole('columnheader')[0]).toHaveAttribute('scope', 'col');
  });

  it('announces the reading while the range loads', async () => {
    let soltar;
    api.get.mockImplementationOnce(() => new Promise((ok) => (soltar = ok)));
    render(<CrmEquipo />);
    expect(screen.getByRole('status')).toHaveTextContent('Cargando…');
    soltar({ data: EQUIPO });
    await nombre('Vendedora Ana');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('drops the seller filter when that seller leaves the range', async () => {
    render(<CrmEquipo />);
    await nombre('Vendedora Ana');
    fireEvent.change(screen.getByLabelText('Vendedor'), { target: { value: '2' } });
    respuesta = { ...EQUIPO, vendedores: [EQUIPO.vendedores[0]] };
    fireEvent.change(screen.getByLabelText('Desde'), { target: { value: '2026-12-08' } });
    await nombre('Vendedora Ana');
    expect(screen.getByLabelText('Vendedor')).toHaveValue('');
  });
});
