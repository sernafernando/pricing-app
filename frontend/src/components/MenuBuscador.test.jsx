/**
 * Menu search (owner: "hay que hacer un buscador para el menú porque ya está complicado encontrar todo"): filters the
 * entries the user can see by label, section or keywords; Enter opens the first one, arrows move, Esc clears.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import MenuBuscador from './MenuBuscador';

const SECCIONES = [
  { id: 'operaciones', title: 'Operaciones', items: [{ label: 'Preparación', path: '/pedidos-preparacion' }, { label: 'WhatsApp', path: '/whatsapp' }] },
  { id: 'reportes', title: 'Reportes', items: [{ label: 'Métricas', path: '/metricas-ml' }, { label: 'Cálculos', path: '/calculos' }] },
];
const CLAVES = { '/whatsapp': ['chats'] };

function Ubicacion() {
  return <p data-testid="ubicacion">{useLocation().pathname}</p>;
}

function renderBuscador(props = {}) {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <MenuBuscador secciones={SECCIONES} claves={CLAVES} {...props} />
      <Routes>
        <Route path="*" element={<Ubicacion />} />
      </Routes>
    </MemoryRouter>,
  );
}

const caja = () => screen.getByRole('combobox', { name: 'Buscar en el menú' });
const escribir = (texto) => fireEvent.change(caja(), { target: { value: texto } });

describe('MenuBuscador', () => {
  it('lists the matching entries with their section, ignoring accents', () => {
    renderBuscador();
    escribir('metricas');
    const opciones = screen.getAllByRole('option');
    expect(opciones).toHaveLength(1);
    expect(opciones[0]).toHaveTextContent('Métricas');
    expect(opciones[0]).toHaveTextContent('Reportes');
  });

  it('finds an entry by its keywords', () => {
    renderBuscador();
    escribir('chats');
    expect(screen.getByRole('option', { name: /WhatsApp/ })).toBeInTheDocument();
  });

  it('Enter opens the first result and clears the box', () => {
    const onIr = vi.fn();
    renderBuscador({ onIr });
    escribir('c');
    fireEvent.keyDown(caja(), { key: 'Enter' });
    expect(screen.getByTestId('ubicacion')).toHaveTextContent('/calculos');
    expect(caja()).toHaveValue('');
    expect(onIr).toHaveBeenCalled();
  });

  it('arrows move the selection and Enter opens the selected one', () => {
    renderBuscador();
    escribir('a'); // Preparación, WhatsApp, Métricas, Cálculos: all contain "a"
    fireEvent.keyDown(caja(), { key: 'ArrowDown' });
    fireEvent.keyDown(caja(), { key: 'ArrowDown' });
    fireEvent.keyDown(caja(), { key: 'ArrowUp' });
    expect(screen.getAllByRole('option')[1]).toHaveAttribute('aria-selected', 'true');
    fireEvent.keyDown(caja(), { key: 'Enter' });
    expect(screen.getByTestId('ubicacion')).toHaveTextContent('/whatsapp');
  });

  it('Esc clears the text; with an empty box it asks to close', () => {
    const onCerrar = vi.fn();
    renderBuscador({ onCerrar });
    escribir('metr');
    fireEvent.keyDown(caja(), { key: 'Escape' });
    expect(caja()).toHaveValue('');
    expect(screen.queryAllByRole('option')).toHaveLength(0);
    expect(onCerrar).not.toHaveBeenCalled();
    fireEvent.keyDown(caja(), { key: 'Escape' });
    expect(onCerrar).toHaveBeenCalled();
  });

  it('says when nothing matches', () => {
    renderBuscador();
    escribir('zzz');
    expect(screen.getByText('No hay pantallas con "zzz".')).toBeInTheDocument();
  });

  it('a click on a result opens it', () => {
    renderBuscador();
    escribir('prep');
    fireEvent.click(screen.getByRole('option', { name: /Preparación/ }));
    expect(screen.getByTestId('ubicacion')).toHaveTextContent('/pedidos-preparacion');
  });
});
