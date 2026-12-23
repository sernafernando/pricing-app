/**
 * The reader's pane and the browser's history: narrow, opening a mail adds one entry and every way of closing it takes
 * that entry away; wide, the history is left alone.
 */
import { afterEach, describe, it, expect, vi } from 'vitest';
import { useState } from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { createMemoryRouter, RouterProvider, useLocation } from 'react-router-dom';
import PanelLector from './PanelLector';

const original = window.matchMedia;
afterEach(() => {
  window.matchMedia = original;
});

function Pantalla() {
  const [mail, setMail] = useState(null);
  const [filtros, setFiltros] = useState({ q: '' });
  const { state } = useLocation();
  return (
    <>
      <p>estado: {JSON.stringify(state)}</p>
      <button type="button" onClick={() => setMail('uno')}>
        abrir
      </button>
      <input aria-label="Buscar" value={filtros.q} onChange={(e) => setFiltros({ q: e.target.value })} />
      <PanelLector abierto={Boolean(mail)} filtros={filtros} onVolver={() => setMail(null)}>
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

const montar = (angosto, ...entradas) => {
  const avisos = new Set();
  window.matchMedia = vi.fn(() => ({ matches: angosto, addEventListener: (_, f) => avisos.add(f), removeEventListener: (_, f) => avisos.delete(f) }));
  const pantalla = (nuevo) => {
    angosto = nuevo;
    act(() => avisos.forEach((f) => f()));
  };
  const router = createMemoryRouter([{ path: '/', element: <p>Inicio</p> }, { path: '/mail', element: <Pantalla /> }], {
    initialEntries: ['/', '/mail?filtro=no_leidos', ...entradas],
  });
  const navegar = vi.spyOn(router, 'navigate');
  render(<RouterProvider router={router} />);
  return { router, navegar, pantalla };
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

  it('a reload with a mail open comes back to the list, without a second entry of it', async () => {
    const { router } = montar(true, { pathname: '/mail', state: { lector: true } });
    await screen.findByText('estado: null');
    expect(router.state.location.search).toBe('?filtro=no_leidos');
    abrir();
    await waitFor(() => expect(router.state.location.state?.lector).toBe(true));
    expect(screen.getByRole('article')).toBeInTheDocument();
  });

  it('a mail opened right after closing another stays open', async () => {
    const { router, navegar } = montar(true);
    abrir();
    await screen.findByText('estado: {"lector":true}');
    fireEvent.click(screen.getByText('cerrar'));
    abrir(); // the entry of the first one is still going away
    await waitFor(() => expect(navegar).toHaveBeenCalledTimes(3)); // in, out, and in again for the second
    await screen.findByText('estado: {"lector":true}');
    expect(screen.getByRole('article')).toBeInTheDocument();
    router.navigate(-1);
    await waitFor(() => expect(screen.queryByRole('article')).not.toBeInTheDocument());
  });
});

it('searching closes the mail that covers the result, and only then', async () => {
  const { pantalla } = montar(false);
  const buscar = screen.getByLabelText('Buscar');
  abrir();
  buscar.focus();
  fireEvent.change(buscar, { target: { value: 'a' } });
  expect(screen.getByRole('article')).toBeInTheDocument(); // side by side: it stays
  pantalla(true);
  await screen.findByText('estado: {"lector":true}');
  expect(buscar).toHaveFocus(); // narrowing the window does not take the keyboard away
  fireEvent.change(buscar, { target: { value: 'ab' } });
  expect(screen.queryByRole('article')).not.toBeInTheDocument();
  expect(buscar).toHaveFocus();
  await screen.findByText('estado: null');
});

it('a window narrowed or widened with a mail open keeps it open, and closing leaves no entry behind', async () => {
  const { router, pantalla } = montar(false);
  abrir();
  pantalla(true);
  await screen.findByText('estado: {"lector":true}');
  expect(screen.getByRole('button', { name: 'Volver a la lista' })).toBeInTheDocument();
  pantalla(false);
  expect(screen.queryByRole('button', { name: 'Volver a la lista' })).not.toBeInTheDocument();
  expect(screen.getByRole('article')).toBeInTheDocument();
  fireEvent.click(screen.getByText('cerrar'));
  await screen.findByText('estado: null');
  router.navigate(-1);
  expect(await screen.findByText('Inicio')).toBeInTheDocument();
});

it('wide: no back button and the history is left alone', () => {
  const { navegar } = montar(false);
  abrir();
  expect(screen.getByRole('article')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Volver a la lista' })).not.toBeInTheDocument();
  expect(navegar).not.toHaveBeenCalled();
});
