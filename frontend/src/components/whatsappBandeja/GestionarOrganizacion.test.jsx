/**
 * The folders and flags manager (owner L7.1 "cada vendedor arma las suyas", L7.3 "poné unas default y el resto se las
 * crean", L8 "los admins y daniela pueden crear las etiquetas globales"): my folders (create, rename, reorder,
 * delete) and flags (personal for anyone; global ones created, changed or deleted only with
 * whatsapp.etiquetas_globales). The changes are the `useOrganizacion` hook's, mocked here. Invented names.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import GestionarOrganizacion from './GestionarOrganizacion';

const URGENTE = { id: 1, nombre: 'Urgente', color: 'rojo', global: true };
const MAYORISTA = { id: 9, nombre: 'Mayorista', color: 'verde', global: false };
const CARPETAS = [
  { id: 10, nombre: 'Clientes grandes', orden: 1 },
  { id: 20, nombre: 'Licitaciones', orden: 2 },
];

let org;
let onClose;

function montar({ puedeGlobales = false } = {}) {
  return render(<GestionarOrganizacion org={org} puedeGlobales={puedeGlobales} onClose={onClose} />);
}

const seccion = (nombre) => screen.getByRole('region', { name: nombre });

beforeEach(() => {
  onClose = vi.fn();
  const ok = () => vi.fn().mockResolvedValue({ data: {} });
  org = {
    carpetas: CARPETAS,
    etiquetas: [URGENTE, MAYORISTA],
    crearCarpeta: ok(),
    renombrarCarpeta: ok(),
    borrarCarpeta: ok(),
    moverCarpeta: ok(),
    crearEtiqueta: ok(),
    editarEtiqueta: ok(),
    borrarEtiqueta: ok(),
  };
});

describe('GestionarOrganizacion: folders', () => {
  it('lists my folders in my order and creates a new one', async () => {
    const user = userEvent.setup();
    montar();
    expect(screen.getByRole('heading', { name: 'Carpetas y etiquetas' })).toBeInTheDocument();
    const carpetas = seccion('Mis carpetas');
    expect(within(carpetas).getAllByRole('listitem').map((li) => li.querySelector('[data-nombre]').textContent)).toEqual([
      'Clientes grandes',
      'Licitaciones',
    ]);
    const nombre = within(carpetas).getByRole('textbox', { name: 'Nueva carpeta' });
    expect(nombre).toHaveAttribute('maxLength', '40');
    await user.type(nombre, '  Distribuidores ');
    await user.click(within(carpetas).getByRole('button', { name: 'Crear carpeta' }));
    expect(org.crearCarpeta).toHaveBeenCalledWith('Distribuidores');
    expect(nombre).toHaveValue('');
  });

  it('refuses a name I already use, ignoring case, without asking the API', async () => {
    const user = userEvent.setup();
    montar();
    const carpetas = seccion('Mis carpetas');
    await user.type(within(carpetas).getByRole('textbox', { name: 'Nueva carpeta' }), 'licitaciones');
    await user.click(within(carpetas).getByRole('button', { name: 'Crear carpeta' }));
    expect(within(carpetas).getByRole('alert')).toHaveTextContent('Ya tenés una carpeta con ese nombre');
    expect(org.crearCarpeta).not.toHaveBeenCalled();
  });

  it('renames a folder', async () => {
    const user = userEvent.setup();
    montar();
    await user.click(screen.getByRole('button', { name: 'Renombrar Licitaciones' }));
    const campo = screen.getByRole('textbox', { name: 'Nombre de Licitaciones' });
    await user.clear(campo);
    await user.type(campo, 'Licitaciones 2027');
    await user.click(screen.getByRole('button', { name: 'Guardar Licitaciones' }));
    expect(org.renombrarCarpeta).toHaveBeenCalledWith(20, 'Licitaciones 2027');
  });

  it('moves a folder up or down; the ends cannot go further', async () => {
    const user = userEvent.setup();
    montar();
    expect(screen.getByRole('button', { name: 'Subir Clientes grandes' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Bajar Licitaciones' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Subir Licitaciones' }));
    expect(org.moverCarpeta).toHaveBeenCalledWith(20, -1);
  });

  it('asks before deleting a folder and says its chats go back to the inbox', async () => {
    const user = userEvent.setup();
    montar();
    await user.click(screen.getByRole('button', { name: 'Borrar Clientes grandes' }));
    expect(org.borrarCarpeta).not.toHaveBeenCalled();
    const aviso = screen.getByText(/Sus chats vuelven a la Bandeja de entrada/);
    expect(aviso).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Confirmar borrar Clientes grandes' }));
    expect(org.borrarCarpeta).toHaveBeenCalledWith(10);
  });

  it("shows the API's reason when it refuses", async () => {
    org.crearCarpeta = vi.fn().mockRejectedValue({ response: { status: 409, data: { detail: 'Ya existe una carpeta con ese nombre' } } });
    const user = userEvent.setup();
    montar();
    const carpetas = seccion('Mis carpetas');
    await user.type(within(carpetas).getByRole('textbox', { name: 'Nueva carpeta' }), 'Otra');
    await user.click(within(carpetas).getByRole('button', { name: 'Crear carpeta' }));
    expect(await within(carpetas).findByRole('alert')).toHaveTextContent('Ya existe una carpeta con ese nombre');
  });
});

describe('GestionarOrganizacion: flags', () => {
  it('without the global permission: creates personal flags, sees the global ones but cannot change them', async () => {
    const user = userEvent.setup();
    montar();
    const etiquetas = seccion('Etiquetas');
    expect(within(etiquetas).queryByRole('checkbox', { name: /Global/ })).not.toBeInTheDocument();
    expect(within(etiquetas).queryByRole('button', { name: 'Editar Urgente' })).not.toBeInTheDocument();
    expect(within(etiquetas).queryByRole('button', { name: 'Borrar Urgente' })).not.toBeInTheDocument();
    expect(within(etiquetas).getByRole('button', { name: 'Editar Mayorista' })).toBeInTheDocument();
    expect(within(etiquetas).getByText(/Las globales las crean quienes tienen el permiso/)).toBeInTheDocument();

    await user.type(within(etiquetas).getByRole('textbox', { name: 'Nueva etiqueta' }), 'Zona sur');
    await user.selectOptions(within(etiquetas).getByRole('combobox', { name: 'Color' }), 'Verde');
    await user.click(within(etiquetas).getByRole('button', { name: 'Crear etiqueta' }));
    expect(org.crearEtiqueta).toHaveBeenCalledWith('Zona sur', 'verde', false);
  });

  it('with whatsapp.etiquetas_globales: creates a global flag and changes or deletes the global ones', async () => {
    const user = userEvent.setup();
    montar({ puedeGlobales: true });
    const etiquetas = seccion('Etiquetas');
    await user.type(within(etiquetas).getByRole('textbox', { name: 'Nueva etiqueta' }), 'Reclamo');
    await user.click(within(etiquetas).getByRole('checkbox', { name: 'Global: la ven todos' }));
    await user.click(within(etiquetas).getByRole('button', { name: 'Crear etiqueta' }));
    expect(org.crearEtiqueta).toHaveBeenCalledWith('Reclamo', 'azul', true);

    await user.click(within(etiquetas).getByRole('button', { name: 'Borrar Urgente' }));
    expect(within(etiquetas).getByText(/Se quita de todos los chats, para todos/)).toBeInTheDocument();
    await user.click(within(etiquetas).getByRole('button', { name: 'Confirmar borrar Urgente' }));
    expect(org.borrarEtiqueta).toHaveBeenCalledWith(1);
  });

  it('checks a repeated name only among flags of the same kind', async () => {
    const user = userEvent.setup();
    montar({ puedeGlobales: true });
    const etiquetas = seccion('Etiquetas');
    await user.type(within(etiquetas).getByRole('textbox', { name: 'Nueva etiqueta' }), 'urgente');
    await user.click(within(etiquetas).getByRole('button', { name: 'Crear etiqueta' }));
    // A personal "urgente" next to the global "Urgente" is allowed.
    expect(org.crearEtiqueta).toHaveBeenCalledWith('urgente', 'azul', false);

    await user.type(within(etiquetas).getByRole('textbox', { name: 'Nueva etiqueta' }), 'URGENTE');
    await user.click(within(etiquetas).getByRole('checkbox', { name: 'Global: la ven todos' }));
    await user.click(within(etiquetas).getByRole('button', { name: 'Crear etiqueta' }));
    expect(within(etiquetas).getByRole('alert')).toHaveTextContent('Ya hay una etiqueta global con ese nombre');
    expect(org.crearEtiqueta).toHaveBeenCalledTimes(1);
  });

  it("edits a flag's name and color", async () => {
    const user = userEvent.setup();
    montar();
    await user.click(screen.getByRole('button', { name: 'Editar Mayorista' }));
    const campo = screen.getByRole('textbox', { name: 'Nombre de Mayorista' });
    await user.clear(campo);
    await user.type(campo, 'Mayoristas');
    await user.selectOptions(screen.getByRole('combobox', { name: 'Color de Mayorista' }), 'Violeta');
    await user.click(screen.getByRole('button', { name: 'Guardar Mayorista' }));
    expect(org.editarEtiqueta).toHaveBeenCalledWith(9, { nombre: 'Mayoristas', color: 'violeta' });
  });

  it('closes only from its buttons', async () => {
    const user = userEvent.setup();
    montar();
    await user.click(screen.getByRole('button', { name: 'Cerrar' }));
    expect(onClose).toHaveBeenCalled();
  });
});
