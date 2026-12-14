/** CRM → Mail composer: a reply comes prefilled; send goes to /mail/enviar; a draft is saved and then sent by its id. */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import Redactar from './Redactar';
import api from '../../services/api';

vi.mock('../../services/api', () => ({ default: { post: vi.fn(), put: vi.fn() } }));

const BUZONES = [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }];
const RESPUESTA = { buzon_id: 1, para: ['cliente@example.org'], asunto: 'Re: Consulta', en_respuesta_a: 11 };

beforeEach(() => vi.clearAllMocks());

describe('Redactar', () => {
  it('sends a prefilled reply', async () => {
    api.post.mockResolvedValue({ data: { message_id: '<x@example.com>', copia_en_enviados: true } });
    const onEnviado = vi.fn();
    render(<Redactar buzones={BUZONES} inicial={RESPUESTA} onCerrar={vi.fn()} onEnviado={onEnviado} />);
    expect(screen.getByLabelText('Para')).toHaveValue('cliente@example.org');
    fireEvent.change(screen.getByLabelText('Mensaje'), { target: { value: 'Sí, hay stock.' } });
    fireEvent.click(screen.getByRole('button', { name: /Enviar/ }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/mail/enviar', {
        buzon_id: 1,
        para: ['cliente@example.org'],
        cc: [],
        asunto: 'Re: Consulta',
        cuerpo: 'Sí, hay stock.',
        en_respuesta_a: 11,
      }),
    );
    expect(onEnviado).toHaveBeenCalled();
  });

  it('saves a draft and sends it later by its id', async () => {
    api.post.mockImplementation((url) =>
      Promise.resolve({ data: url === '/mail/borradores' ? { id: 3 } : { copia_en_enviados: false } }),
    );
    api.put.mockResolvedValue({ data: { id: 3 } });
    render(<Redactar buzones={BUZONES} inicial={{ buzon_id: 1 }} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
    fireEvent.change(screen.getByLabelText('Para'), { target: { value: 'a@example.org, b@example.org' } });
    fireEvent.click(screen.getByRole('button', { name: /Guardar borrador/ }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/mail/borradores', {
        buzon_id: 1,
        para: ['a@example.org', 'b@example.org'],
        cc: [],
        asunto: '',
        cuerpo: '',
      }),
    );
    fireEvent.click(screen.getByRole('button', { name: /Enviar/ }));
    await waitFor(() => expect(api.post).toHaveBeenLastCalledWith('/mail/enviar', { borrador_id: 3 }));
    expect(api.put).toHaveBeenCalledWith('/mail/borradores/3', {
      para: ['a@example.org', 'b@example.org'],
      cc: [],
      asunto: '',
      cuerpo: '',
    });
    expect(await screen.findByRole('status')).toHaveTextContent('no se pudo guardar la copia en Enviados');
  });

  it('after sending, offers to mark the customer\'s unanswered WhatsApp as contacted by mail, one click', async () => {
    api.post.mockResolvedValue({
      data: {
        copia_en_enviados: true,
        whatsapp_sin_responder: [{ chat_id: 77, fecha: '2026-12-14', contacto: 'Cliente SA' }],
      },
    });
    api.put.mockResolvedValue({ data: { tipo: 'contactado_mail' } });
    render(<Redactar buzones={BUZONES} inicial={RESPUESTA} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /Enviar/ }));
    expect(await screen.findByText(/Este cliente tiene un WhatsApp sin responder/)).toBeInTheDocument();
    expect(api.put).not.toHaveBeenCalled(); // never automatic
    fireEvent.click(screen.getByRole('button', { name: /Marcar como Contactado por mail/ }));
    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/crm/actividad/2026-12-14/items/whatsapp/77', { tipo: 'contactado_mail' }),
    );
    expect(await screen.findByText(/Marcado como Contactado por mail/)).toBeInTheDocument();
  });

  it('without the send permission it only saves drafts', () => {
    render(<Redactar buzones={BUZONES} inicial={{ buzon_id: 1 }} onCerrar={vi.fn()} onEnviado={vi.fn()} puedeEnviar={false} />);
    expect(screen.queryByRole('button', { name: /Enviar/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Guardar borrador/ })).toBeInTheDocument();
  });

  it('shows the API error', async () => {
    api.post.mockRejectedValue({ response: { data: { error: { message: 'El servidor de mail no aceptó el envío: 550' } } } });
    render(<Redactar buzones={BUZONES} inicial={RESPUESTA} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /Enviar/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('no aceptó el envío: 550');
  });
});
