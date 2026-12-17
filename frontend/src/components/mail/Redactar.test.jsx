/** CRM → Mail composer: a reply comes prefilled; send goes to /mail/enviar; a draft is saved and then sent by its id. */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import Redactar from './Redactar';
import api from '../../services/api';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));

const BUZONES = [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }];
const RESPUESTA = { buzon_id: 1, para: ['cliente@example.org'], asunto: 'Re: Consulta', en_respuesta_a: 11 };

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockReturnValue(new Promise(() => {})); // the signature options never arrive: the mail goes as before
});

const PROPIA = { logo_url: 'https://example.com/logo.png', contenido: '<p>Ana</p>' };
const DE_CASILLA = { logo_url: null, contenido: '<p>Ventas</p>' };
const opciones = (cambios = {}) => ({
  data: { general: true, propia: PROPIA, buzon: DE_CASILLA, predeterminada: 'propia', ...cambios },
});
const enviarCon = async () => {
  fireEvent.click(screen.getByRole('button', { name: /Enviar/ }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/mail/enviar', expect.any(Object)));
  return api.post.mock.calls.find(([url]) => url === '/mail/enviar')[1];
};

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

  describe('signature', () => {
    beforeEach(() => api.post.mockResolvedValue({ data: { copia_en_enviados: true } }));

    it('a new mail from a general mailbox carries my signature, and it can be the mailbox\'s or none', async () => {
      api.get.mockResolvedValue(opciones());
      render(<Redactar buzones={BUZONES} inicial={RESPUESTA} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
      const firma = await screen.findByLabelText('Firma');
      expect(api.get).toHaveBeenCalledWith('/mail/firmas/opciones', { params: { buzon_id: 1 } });
      expect(firma).toHaveValue('propia');
      expect([...firma.options].map((o) => o.textContent)).toEqual(['Mi firma', 'Firma de la casilla', 'Sin firma']);
      expect(screen.getByAltText('Logo de la firma')).toHaveAttribute('src', PROPIA.logo_url);
      fireEvent.change(firma, { target: { value: 'buzon' } });
      expect(screen.queryByAltText('Logo de la firma')).not.toBeInTheDocument();
      expect((await enviarCon()).firma).toEqual(DE_CASILLA);
    });

    it('sends my signature by default', async () => {
      api.get.mockResolvedValue(opciones());
      render(<Redactar buzones={BUZONES} inicial={RESPUESTA} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
      await screen.findByLabelText('Firma');
      expect((await enviarCon()).firma).toEqual(PROPIA);
    });

    it('removed before sending, the mail goes without one', async () => {
      api.get.mockResolvedValue(opciones());
      render(<Redactar buzones={BUZONES} inicial={RESPUESTA} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
      fireEvent.change(await screen.findByLabelText('Firma'), { target: { value: 'ninguna' } });
      expect(screen.queryByLabelText('Texto de la firma')).not.toBeInTheDocument();
      expect((await enviarCon()).firma).toBeNull();
    });

    it('from a personal mailbox only my own is offered', async () => {
      api.get.mockResolvedValue(opciones({ general: false, buzon: null }));
      render(<Redactar buzones={BUZONES} inicial={{ buzon_id: 1 }} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
      const firma = await screen.findByLabelText('Firma');
      expect([...firma.options].map((o) => o.textContent)).toEqual(['Mi firma', 'Sin firma']);
    });

    it('a draft opens with the signature it was saved with and saves it again', async () => {
      api.get.mockResolvedValue(opciones());
      api.put.mockResolvedValue({ data: { id: 3 } });
      const guardada = { logo_url: null, contenido: '<p>Editada</p>' };
      render(
        <Redactar
          buzones={BUZONES}
          inicial={{ buzon_id: 1, borrador_id: 3, para: ['a@example.org'], firma: guardada }}
          onCerrar={vi.fn()}
          onEnviado={vi.fn()}
        />,
      );
      expect(await screen.findByLabelText('Texto de la firma')).toHaveTextContent('Editada');
      const firma = screen.getByLabelText('Firma');
      expect(firma).toHaveValue('borrador');
      expect([...firma.options].map((o) => o.textContent)).toEqual([
        'Firma del borrador',
        'Mi firma',
        'Firma de la casilla',
        'Sin firma',
      ]);
      fireEvent.click(screen.getByRole('button', { name: /Guardar borrador/ }));
      await waitFor(() =>
        expect(api.put).toHaveBeenCalledWith('/mail/borradores/3', expect.objectContaining({ firma: guardada })),
      );
    });

    it('a draft saved with the mailbox\'s signature reopens on it, and mine is one choice away', async () => {
      api.get.mockResolvedValue(opciones());
      render(
        <Redactar
          buzones={BUZONES}
          inicial={{ buzon_id: 1, borrador_id: 3, para: ['a@example.org'], firma: DE_CASILLA }}
          onCerrar={vi.fn()}
          onEnviado={vi.fn()}
        />,
      );
      const firma = await screen.findByLabelText('Firma');
      expect(firma).toHaveValue('buzon');
      fireEvent.change(firma, { target: { value: 'propia' } });
      api.put.mockResolvedValue({ data: { id: 3 } });
      fireEvent.click(screen.getByRole('button', { name: /Enviar/ }));
      // A draft is sent by its id after saving it: the chosen signature travels in that save.
      await waitFor(() =>
        expect(api.put).toHaveBeenCalledWith('/mail/borradores/3', expect.objectContaining({ firma: PROPIA })),
      );
      await waitFor(() => expect(api.post).toHaveBeenCalledWith('/mail/enviar', { borrador_id: 3 }));
    });

    it('a draft saved without a signature stays without one', async () => {
      api.get.mockResolvedValue(opciones());
      render(
        <Redactar
          buzones={BUZONES}
          inicial={{ buzon_id: 1, borrador_id: 3, para: ['a@example.org'], firma: null }}
          onCerrar={vi.fn()}
          onEnviado={vi.fn()}
        />,
      );
      expect(await screen.findByLabelText('Firma')).toHaveValue('ninguna');
    });
  });
});
