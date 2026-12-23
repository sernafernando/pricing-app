/** CRM → Mail composer: a reply comes prefilled; send goes to /mail/enviar; a draft is saved and then sent by its id. */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, fireEvent, waitFor } from '@testing-library/react';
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
// Types into the message editor (TipTap) at the end, as plain text.
const escribir = (texto) => {
  const editor = screen.getByLabelText('Mensaje').editor;
  act(() => editor.chain().focus('end').insertContent(texto).run());
  return editor;
};
const enNegrita = () => {
  const editor = screen.getByLabelText('Mensaje').editor;
  act(() => editor.commands.selectAll());
  fireEvent.click(screen.getByRole('button', { name: 'Negrita' }));
};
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
    expect(screen.getByRole('button', { name: 'cliente@example.org' })).toBeInTheDocument();
    escribir('Sí, hay stock.');
    fireEvent.click(screen.getByRole('button', { name: /Enviar/ }));
    // Without formatting the send is the same plain-text JSON as always: no `cuerpo_html`.
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/mail/enviar', {
        buzon_id: 1,
        para: ['cliente@example.org'],
        cc: [],
        bcc: [],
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
        bcc: [],
        asunto: '',
        cuerpo: '',
      }),
    );
    fireEvent.click(screen.getByRole('button', { name: /Enviar/ }));
    await waitFor(() => expect(api.post).toHaveBeenLastCalledWith('/mail/enviar', { borrador_id: 3 }));
    expect(api.put).toHaveBeenCalledWith('/mail/borradores/3', {
      para: ['a@example.org', 'b@example.org'],
      cc: [],
      bcc: [],
      asunto: '',
      cuerpo: '',
    });
    expect(await screen.findByRole('status')).toHaveTextContent('no se pudo guardar la copia en Enviados');
  });

  it('CCO goes apart, in the send and in the draft, and a draft reopens with Para, CC and CCO', async () => {
    api.post.mockResolvedValue({ data: { id: 3, copia_en_enviados: true } });
    api.put.mockResolvedValue({ data: { id: 3 } });
    const inicial = { buzon_id: 1, borrador_id: 3, para: ['a@example.org'], cc: ['b@example.org'], bcc: ['c@example.org'] };
    render(<Redactar buzones={BUZONES} inicial={inicial} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
    expect(screen.getAllByRole('list').map((l) => [l.getAttribute('aria-label'), l.textContent])).toEqual([
      ['Direcciones en Para', 'a@example.org'],
      ['Direcciones en CC', 'b@example.org'],
      ['Direcciones en CCO', 'c@example.org'],
    ]);
    fireEvent.change(screen.getByLabelText('CCO'), { target: { value: 'd@example.org' } }); // not closed yet: it counts
    fireEvent.click(screen.getByRole('button', { name: /Guardar borrador/ }));
    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith(
        '/mail/borradores/3',
        expect.objectContaining({ para: ['a@example.org'], cc: ['b@example.org'], bcc: ['c@example.org', 'd@example.org'] }),
      ),
    );
  });

  it('an invalid address blocks sending and saving, and says which one and where', async () => {
    api.post.mockResolvedValue({ data: { copia_en_enviados: true } });
    render(<Redactar buzones={BUZONES} inicial={RESPUESTA} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
    fireEvent.change(screen.getByLabelText('CCO'), { target: { value: 'juan@,' } });
    fireEvent.click(screen.getByRole('button', { name: /Enviar/ }));
    expect(screen.getByRole('alert')).toHaveTextContent('Corregí o quitá esta dirección de CCO: juan@');
    fireEvent.click(screen.getByRole('button', { name: /Guardar borrador/ }));
    expect(api.post).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Quitar juan@' }));
    fireEvent.click(screen.getByRole('button', { name: /Enviar/ }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/mail/enviar', expect.objectContaining({ bcc: [] })));
  });

  it('more than 10 addresses in a field are said before sending', () => {
    render(<Redactar buzones={BUZONES} inicial={RESPUESTA} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
    const once = Array.from({ length: 11 }, (_, i) => `c${i}@example.org`).join(', ');
    fireEvent.change(screen.getByLabelText('CC'), { target: { value: `${once},` } });
    fireEvent.click(screen.getByRole('button', { name: /Enviar/ }));
    expect(screen.getByRole('alert')).toHaveTextContent('CC acepta hasta 10 direcciones y tiene 11');
    expect(api.post).not.toHaveBeenCalled();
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

  describe('formatting', () => {
    beforeEach(() => api.post.mockResolvedValue({ data: { copia_en_enviados: true } }));

    it('a formatted reply sends the HTML and its plain text, and says the draft keeps only text', async () => {
      render(<Redactar buzones={BUZONES} inicial={RESPUESTA} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
      expect(screen.getByRole('toolbar', { name: 'Formato del mensaje' })).toBeInTheDocument();
      expect(screen.queryByText(/El formato no se guarda en el borrador/)).not.toBeInTheDocument();
      escribir('Sí, hay stock.');
      enNegrita();
      expect(screen.getByText(/El formato no se guarda en el borrador/)).toBeInTheDocument();
      const datos = await enviarCon();
      expect(datos).toEqual({
        buzon_id: 1,
        para: ['cliente@example.org'],
        cc: [],
        bcc: [],
        asunto: 'Re: Consulta',
        cuerpo: 'Sí, hay stock.',
        cuerpo_html: '<p><strong>Sí, hay stock.</strong></p>',
        en_respuesta_a: 11,
      });
    });

    it('saving a formatted draft stores only the plain text', async () => {
      api.post.mockResolvedValue({ data: { id: 3 } });
      render(<Redactar buzones={BUZONES} inicial={{ buzon_id: 1, para: ['a@example.org'] }} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
      escribir('Hola');
      enNegrita();
      fireEvent.click(screen.getByRole('button', { name: /Guardar borrador/ }));
      await waitFor(() =>
        expect(api.post).toHaveBeenCalledWith('/mail/borradores', {
          buzon_id: 1,
          para: ['a@example.org'],
          cc: [],
          bcc: [],
          asunto: '',
          cuerpo: 'Hola',
        }),
      );
    });

    it('a reopened draft opens with its text and, formatted, is saved as text then sent with its HTML', async () => {
      api.put.mockResolvedValue({ data: { id: 3 } });
      render(
        <Redactar
          buzones={BUZONES}
          inicial={{ buzon_id: 1, borrador_id: 3, para: ['a@example.org'], cuerpo: 'Hola\n\nchau' }}
          onCerrar={vi.fn()}
          onEnviado={vi.fn()}
        />,
      );
      expect(screen.getByLabelText('Mensaje').querySelectorAll('p')).toHaveLength(3);
      enNegrita();
      const datos = await enviarCon();
      expect(datos).toEqual({ borrador_id: 3, cuerpo_html: '<p><strong>Hola</strong></p><p></p><p><strong>chau</strong></p>' });
      expect(api.put).toHaveBeenCalledWith('/mail/borradores/3', expect.objectContaining({ cuerpo: 'Hola\n\nchau' }));
      expect(api.put.mock.calls[0][1]).not.toHaveProperty('cuerpo_html');
    });

    it('a formatted mail with files sends the HTML inside `datos`', async () => {
      render(<Redactar buzones={BUZONES} inicial={RESPUESTA} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
      escribir('Lista');
      enNegrita();
      fireEvent.change(screen.getByLabelText('Adjuntar archivos'), {
        target: { files: [new File(['x'], 'lista.pdf', { type: 'application/pdf' })] },
      });
      fireEvent.click(screen.getByRole('button', { name: /Enviar/ }));
      await waitFor(() => expect(api.post).toHaveBeenCalledWith('/mail/enviar-con-adjuntos', expect.any(FormData)));
      const fd = api.post.mock.calls.find(([url]) => url === '/mail/enviar-con-adjuntos')[1];
      expect(JSON.parse(fd.get('datos'))).toMatchObject({ cuerpo: 'Lista', cuerpo_html: '<p><strong>Lista</strong></p>' });
    });
  });

  describe('attachments', () => {
    const archivo = (nombre, tamano = 4) => {
      const f = new File(['x'.repeat(Math.min(tamano, 16))], nombre, { type: 'application/pdf' });
      Object.defineProperty(f, 'size', { value: tamano });
      return f;
    };
    const adjuntar = (...archivos) => fireEvent.change(screen.getByLabelText('Adjuntar archivos'), { target: { files: archivos } });
    const envioConAdjuntos = async () => {
      await waitFor(() => expect(api.post).toHaveBeenCalledWith('/mail/enviar-con-adjuntos', expect.any(FormData)));
      const fd = api.post.mock.calls.find(([url]) => url === '/mail/enviar-con-adjuntos')[1];
      return { datos: JSON.parse(fd.get('datos')), nombres: fd.getAll('archivos').map((f) => f.name) };
    };

    it('a reply with files goes as multipart, the same data plus the files', async () => {
      api.post.mockResolvedValue({ data: { copia_en_enviados: true } });
      const onEnviado = vi.fn();
      render(<Redactar buzones={BUZONES} inicial={RESPUESTA} onCerrar={vi.fn()} onEnviado={onEnviado} />);
      expect(screen.getByText(/Hasta 10 archivos y 10 MB en total/)).toBeInTheDocument();
      adjuntar(archivo('lista.pdf'), archivo('foto.jpg'));
      expect(screen.getByText('lista.pdf')).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: /Enviar/ }));
      expect(await envioConAdjuntos()).toEqual({
        datos: { buzon_id: 1, para: ['cliente@example.org'], cc: [], bcc: [], asunto: 'Re: Consulta', cuerpo: '', en_respuesta_a: 11 },
        nombres: ['lista.pdf', 'foto.jpg'],
      });
      expect(api.post).not.toHaveBeenCalledWith('/mail/enviar', expect.anything());
      await waitFor(() => expect(onEnviado).toHaveBeenCalled());
    });

    it('a removed file is not sent', async () => {
      api.post.mockResolvedValue({ data: { copia_en_enviados: true } });
      render(<Redactar buzones={BUZONES} inicial={RESPUESTA} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
      adjuntar(archivo('lista.pdf'), archivo('foto.jpg'));
      fireEvent.click(screen.getByRole('button', { name: 'Quitar lista.pdf' }));
      expect(screen.queryByText('lista.pdf')).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: /Enviar/ }));
      expect((await envioConAdjuntos()).nombres).toEqual(['foto.jpg']);
    });

    it('a selection past 10 files is refused whole, said, and nothing changes', () => {
      render(<Redactar buzones={BUZONES} inicial={RESPUESTA} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
      adjuntar(archivo('primero.pdf'));
      adjuntar(...Array.from({ length: 10 }, (_, i) => archivo(`a${i}.pdf`)));
      expect(screen.getByRole('alert')).toHaveTextContent('Podés adjuntar hasta 10 archivos por mail');
      expect(screen.getByText('primero.pdf')).toBeInTheDocument();
      expect(screen.queryByText('a0.pdf')).not.toBeInTheDocument();
    });

    it('a selection past 10 MB in total is refused whole, said, and nothing changes', () => {
      render(<Redactar buzones={BUZONES} inicial={RESPUESTA} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
      adjuntar(archivo('a.pdf', 6 * 1024 * 1024));
      adjuntar(archivo('b.pdf', 4 * 1024 * 1024 + 1));
      expect(screen.getByRole('alert')).toHaveTextContent('Los adjuntos superan los 10 MB en total');
      expect(screen.queryByText('b.pdf')).not.toBeInTheDocument();
      adjuntar(archivo('c.pdf', 4 * 1024 * 1024));
      expect(screen.getByText('c.pdf')).toBeInTheDocument();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('with files the draft cannot be saved and it says why', () => {
      render(<Redactar buzones={BUZONES} inicial={{ buzon_id: 1 }} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
      expect(screen.getByRole('button', { name: /Guardar borrador/ })).toBeEnabled();
      adjuntar(archivo('lista.pdf'));
      expect(screen.getByRole('button', { name: /Guardar borrador/ })).toBeDisabled();
      expect(screen.getByText(/Los adjuntos no se guardan en el borrador/)).toBeInTheDocument();
    });

    it('a reopened draft is saved and then sent by its id with the files', async () => {
      api.post.mockResolvedValue({ data: { copia_en_enviados: true } });
      api.put.mockResolvedValue({ data: { id: 3 } });
      render(
        <Redactar buzones={BUZONES} inicial={{ buzon_id: 1, borrador_id: 3, para: ['a@example.org'] }} onCerrar={vi.fn()} onEnviado={vi.fn()} />,
      );
      adjuntar(archivo('lista.pdf'));
      fireEvent.click(screen.getByRole('button', { name: /Enviar/ }));
      expect(await envioConAdjuntos()).toEqual({ datos: { borrador_id: 3 }, nombres: ['lista.pdf'] });
      expect(api.put).toHaveBeenCalledWith('/mail/borradores/3', expect.objectContaining({ para: ['a@example.org'] }));
    });

    it('while sending, the files cannot change', async () => {
      api.post.mockReturnValue(new Promise(() => {}));
      render(<Redactar buzones={BUZONES} inicial={RESPUESTA} onCerrar={vi.fn()} onEnviado={vi.fn()} />);
      adjuntar(archivo('lista.pdf'));
      fireEvent.click(screen.getByRole('button', { name: /Enviar/ }));
      await waitFor(() => expect(screen.getByLabelText('Adjuntar archivos')).toBeDisabled());
      expect(screen.getByRole('button', { name: 'Quitar lista.pdf' })).toBeDisabled();
    });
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
