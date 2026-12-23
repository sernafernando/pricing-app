/**
 * The reader's pane and the browser's history: narrow, opening a mail adds one entry and every way of closing it takes
 * that entry away; wide, the history is left alone.
 */
import { afterEach, describe, it, expect, vi } from 'vitest';
import { useState } from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { createMemoryRouter, RouterProvider, useLocation } from 'react-router-dom';
import PanelLector from './PanelLector';

const original = window.matchMedia;
afterEach(() => {
  window.matchMedia = original;
});

function Pantalla() {
  const [mail, setMail] = useState(null);
  const { state } = useLocation();
  return (
    <>
      <p>estado: {JSON.stringify(state)}</p>
      <button type="button" onClick={() => setMail('uno')}>
        abrir
      </button>
      <PanelLector abierto={Boolean(mail)} onVolver={() => setMail(null)}>
        {mail && (
          <article>
            {mail}
            <button type="button" onClick={() => setMail('dos')}>
              otro del hilo
            </button>
            <button type="button" onClick={() => setMail(null)}>
              cerrar
            </button>
          </article>
        )}
      </PanelLector>
    </>
  );
}

const montar = (angosto, entrada = '/mail?filtro=no_leidos') => {
  window.matchMedia = vi.fn(() => ({ matches: angosto, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
  const router = createMemoryRouter([{ path: '/', element: <p>Inicio</p> }, { path: '/mail', element: <Pantalla /> }], {
    initialEntries: ['/', entrada],
    initialIndex: 1,
  });
  const navegar = vi.spyOn(router, 'navigate');
  render(<RouterProvider router={router} />);
  return { router, navegar };
};
const abrir = () => {
  screen.getByText('abrir').focus();
  fireEvent.click(screen.getByText('abrir'));
};

describe('narrow', () => {
  it("the browser's back closes the mail and stays in Mail; the next one leaves", async () => {
    const { router } = montar(true);
    abrir();
    await waitFor(() => expect(router.state.location.state?.lector).toBe(true));
    expect(router.state.location.search).toBe('?filtro=no_leidos');
    fireEvent.click(screen.getByText('otro del hilo')); // the same entry, whatever is read in it
    router.navigate(-1);
    await waitFor(() => expect(screen.queryByRole('article')).not.toBeInTheDocument());
    expect(router.state.location.pathname).toBe('/mail');
    router.navigate(-1);
    expect(await screen.findByText('Inicio')).toBeInTheDocument();
  });

  it.each(['Volver a la lista', 'cerrar'])('"%s" takes the entry away and gives the focus back', async (boton) => {
    const { router } = montar(true);
    abrir();
    await waitFor(() => expect(router.state.location.state?.lector).toBe(true));
    expect(screen.getByRole('button', { name: 'Volver a la lista' })).toHaveFocus();
    fireEvent.click(screen.getByRole('button', { name: boton }));
    await waitFor(() => expect(router.state.location.state?.lector).toBeUndefined());
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
    expect(screen.getByText('abrir')).toHaveFocus();
    router.navigate(-1);
    expect(await screen.findByText('Inicio')).toBeInTheDocument();
  });

  it('a reload with a mail open comes back to the list, which opens mail as always', async () => {
    const { router } = montar(true, { pathname: '/mail', state: { lector: true } });
    await screen.findByText('estado: null'); // on screen, not only in the router
    abrir();
    await waitFor(() => expect(router.state.location.state?.lector).toBe(true));
    expect(screen.getByRole('article')).toBeInTheDocument();
  });
});

it('wide: no back button and the history is left alone', () => {
  const { navegar } = montar(false);
  abrir();
  expect(screen.getByRole('article')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Volver a la lista' })).not.toBeInTheDocument();
  expect(navegar).not.toHaveBeenCalled();
});
