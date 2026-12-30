/** "Contactado por mail" / "Listo (no requiere respuesta)" in the WhatsApp conversation, shared with Mi día. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import CierreChat from './CierreChat';

vi.mock('../../services/api', () => ({ default: { put: vi.fn() } }));

const SIN_RESPONDER = { chat_id: 7, sin_responder_desde: '2026-12-10T12:00:00Z', cerrable: true, cierre: null };

beforeEach(() => {
  vi.clearAllMocks();
  api.put.mockResolvedValue({ data: {} });
});

describe('CierreChat', () => {
  it('closes an unanswered chat by mail and reloads it', async () => {
    const onCambio = vi.fn();
    render(<CierreChat chat={SIN_RESPONDER} onCambio={onCambio} />);
    await userEvent.click(screen.getByRole('button', { name: 'Contactado por mail' }));
    expect(api.put).toHaveBeenCalledWith('/whatsapp/chats/7/cierre', { tipo: 'contactado_mail' });
    await waitFor(() => expect(onCambio).toHaveBeenCalled());
  });

  it('marks it Listo', async () => {
    render(<CierreChat chat={SIN_RESPONDER} onCambio={vi.fn()} />);
    await userEvent.click(screen.getByRole('button', { name: 'Listo (no requiere respuesta)' }));
    expect(api.put).toHaveBeenCalledWith('/whatsapp/chats/7/cierre', { tipo: 'no_correspondia' });
  });

  it('offers both before the hour passes, as soon as the customer wrote last', () => {
    render(<CierreChat chat={{ chat_id: 7, sin_responder_desde: null, cerrable: true, cierre: null }} onCambio={vi.fn()} />);
    expect(screen.getByRole('button', { name: 'Contactado por mail' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Listo (no requiere respuesta)' })).toBeInTheDocument();
  });

  it('shows the mark of a closed chat and undoes it', async () => {
    render(<CierreChat chat={{ chat_id: 7, sin_responder_desde: null, cerrable: false, cierre: 'no_correspondia' }} onCambio={vi.fn()} />);
    expect(screen.getByText('Listo (no requiere respuesta)')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Deshacer' }));
    expect(api.put).toHaveBeenCalledWith('/whatsapp/chats/7/cierre', { tipo: null });
  });

  it('shows nothing on an answered chat', () => {
    const { container } = render(<CierreChat chat={{ chat_id: 7, sin_responder_desde: null, cerrable: false, cierre: null }} onCambio={vi.fn()} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('says why when the mark is refused', async () => {
    api.put.mockRejectedValue({ response: { data: { detail: 'Solo se cierra un chat sin responder' } } });
    render(<CierreChat chat={SIN_RESPONDER} onCambio={vi.fn()} />);
    await userEvent.click(screen.getByRole('button', { name: 'Contactado por mail' }));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
  });
});
