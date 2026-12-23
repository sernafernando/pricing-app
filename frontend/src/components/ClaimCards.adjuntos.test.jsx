/**
 * Claim and order message attachments load through the backend's signed, short-lived URLs (`attachment_urls`): the
 * <img> sends no login, so the page never builds an unsigned proxy URL itself.
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../services/api';
import ClaimCards from './ClaimCards';

const SIGNED_CLAIM = '/api/seriales/ml-claim-attachment?claim_id=5123&filename=foto.jpg&exp=1&sig=abc';
const SIGNED_ORDER = '/api/seriales/ml-attachment?id=99_doc.pdf&exp=1&sig=def';

afterEach(() => vi.restoreAllMocks());

describe('ClaimCards attachments', () => {
  it('use the signed URL of each attachment and show unsigned ones as unavailable', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/seriales/claims/5123/messages') {
        return {
          data: [
            {
              id: 1,
              claim_id: 5123,
              message: 'hola',
              attachments: [{ filename: 'foto.jpg', original_filename: 'Foto' }, { filename: '../x.jpg' }],
              attachment_urls: { 'foto.jpg': SIGNED_CLAIM },
            },
          ],
        };
      }
      if (url === '/seriales/orders/777/messages') {
        return { data: [{ message_id: 'm1', text: 'doc', attachments: ['99_doc.pdf'], attachment_urls: { '99_doc.pdf': SIGNED_ORDER } }] };
      }
      throw new Error(url);
    });
    render(<ClaimCards claims={[{ claim_id: 5123, resource_id: 777, status: 'opened', messages_total: 2 }]} />);

    await userEvent.click(screen.getByRole('button', { name: 'Ver 2 mensajes' }));

    expect(await screen.findByAltText('Foto')).toHaveAttribute('src', SIGNED_CLAIM);
    expect(screen.getByRole('link', { name: /doc\.pdf/ })).toHaveAttribute('href', SIGNED_ORDER);
    expect(screen.getByText('Adjunto no disponible')).toBeInTheDocument();
  });
});
