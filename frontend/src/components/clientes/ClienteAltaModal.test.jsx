/**
 * cargador-clientes S2, S3, S9a, S10: the shared "Nuevo cliente" modal. The document comes first and an existing
 * customer is shown instead of creating a duplicate; name is required; DNI defaults to Consumidor Final; shipping
 * requires calle, localidad, CP and provincia; the POST body is the S10 contract. Fictional demo data.
 *
 * The seller (gbp-ws-vendedores S1): a creator with a seller of their own and without clientes.asignar_vendedor sees
 * theirs read-only; anyone else picks one of the sellers with a GBP web-service user, by default their own.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../../services/api';
import ClienteAltaModal from './ClienteAltaModal';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));

const OPCIONES = {
  tipos_documento: ['DNI', 'CUIT', 'CUIL'],
  condiciones_fiscales: [
    { fc_id: 1, fc_desc: 'Responsable Inscripto' },
    { fc_id: 2, fc_desc: 'Consumidor Final' },
    { fc_id: 3, fc_desc: 'Monotributo' },
  ],
  provincias: [
    { state_id: 1, state_desc: 'Buenos Aires' },
    { state_id: 5, state_desc: 'Córdoba' },
  ],
  condicion_fiscal_dni: 2,
  habilitada: true,
  vendedores: [
    { sm_id: 10, nombre: 'Ana Otra' },
    { sm_id: 7, nombre: 'Vendedora Prueba' },
  ],
  vendedor: { sm_id: 7, nombre: 'Vendedora Prueba' },
  vendedor_editable: false,
};

let opciones;
let existentes;
let padron;

const errorHttp = (status, data) => Object.assign(new Error(`HTTP ${status}`), { response: { status, data } });

beforeEach(() => {
  opciones = { ...OPCIONES };
  existentes = [];
  padron = { personas: [], motivo: 'ARCA no tiene datos para ese DNI. Cargalos a mano.' };
  api.get.mockReset().mockImplementation((url, config) => {
    if (url === '/clientes/alta/opciones') return Promise.resolve({ data: opciones });
    if (url === '/clientes/alta/buscar') {
      const documento = String(config?.params?.documento ?? '').replace(/\D/g, '');
      return Promise.resolve({ data: { documento, existentes } });
    }
    if (url === '/clientes/alta/padron') {
      if (padron instanceof Error) return Promise.reject(padron);
      return Promise.resolve({ data: { documento: config?.params?.documento, ...padron } });
    }
    return Promise.reject(new Error(`unexpected GET ${url}`));
  });
  api.post.mockReset().mockResolvedValue({
    status: 201,
    data: { cust_id: 90001, nombre: 'Ana Prueba', documento: '30111222', odoo_estado: 'creado' },
  });
});

const renderModal = (props = {}) => {
  const onClose = vi.fn();
  const onCreated = vi.fn();
  render(
    <MemoryRouter>
      <ClienteAltaModal isOpen onClose={onClose} onCreated={onCreated} {...props} />
    </MemoryRouter>,
  );
  return { onClose, onCreated };
};

const buscar = async (user, documento = '30.111.222', tipo = 'DNI') => {
  await user.selectOptions(await screen.findByLabelText('Tipo de documento'), tipo);
  await user.type(screen.getByLabelText('Número de documento'), documento);
  await user.click(screen.getByRole('button', { name: 'Buscar' }));
};

describe('ClienteAltaModal', () => {
  it('searches the document before showing the rest of the form', async () => {
    const user = userEvent.setup();
    renderModal();
    expect(await screen.findByRole('heading', { name: 'Nuevo cliente' })).toBeInTheDocument();
    expect(await screen.findByLabelText('Número de documento')).toBeInTheDocument();
    expect(screen.queryByLabelText('Nombre')).toBeNull();

    await buscar(user);

    expect(api.get).toHaveBeenCalledWith('/clientes/alta/buscar', { params: { documento: '30.111.222' } });
    expect(await screen.findByLabelText('Nombre')).toBeInTheDocument();
  });

  it('shows an existing customer with a link to the card and never offers to create a duplicate', async () => {
    existentes = [{ cust_id: 4512, nombre: 'Ferretería Sur', documento: '30111222' }];
    const user = userEvent.setup();
    renderModal();
    await buscar(user);

    const fila = await screen.findByRole('listitem');
    expect(within(fila).getByText(/Ferretería Sur/)).toBeInTheDocument();
    expect(within(fila).getByText(/4512/)).toBeInTheDocument();
    expect(within(fila).getByRole('link', { name: 'Ver ficha' })).toHaveAttribute('href', '/clientes?cliente=4512');
    expect(screen.queryByLabelText('Nombre')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Crear cliente' })).toBeNull();
    // Without onElegido the placement does not offer to pick it.
    expect(screen.queryByRole('button', { name: 'Usar este cliente' })).toBeNull();
  });

  it('offers "Usar este cliente" when the placement can pick an existing customer', async () => {
    existentes = [{ cust_id: 4512, nombre: 'Ferretería Sur', documento: '30111222' }];
    const onElegido = vi.fn();
    const user = userEvent.setup();
    renderModal({ onElegido });
    await buscar(user);

    await user.click(await screen.findByRole('button', { name: 'Usar este cliente' }));
    expect(onElegido).toHaveBeenCalledWith(existentes[0]);
  });

  it('defaults the fiscal condition to Consumidor Final for a DNI', async () => {
    const user = userEvent.setup();
    renderModal();
    await buscar(user);
    expect(await screen.findByLabelText('Condición fiscal')).toHaveValue('2');
  });

  it('does not default the fiscal condition for a CUIT', async () => {
    const user = userEvent.setup();
    renderModal();
    await buscar(user, '30-71111111-5', 'CUIT');
    expect(await screen.findByLabelText('Condición fiscal')).toHaveValue('');
  });

  it('requires the name', async () => {
    const user = userEvent.setup();
    renderModal();
    await buscar(user);
    await user.click(await screen.findByRole('button', { name: 'Crear cliente' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('El nombre es obligatorio');
    expect(api.post).not.toHaveBeenCalled();
  });

  it('requires calle, localidad, CP and provincia for shipping', async () => {
    const user = userEvent.setup();
    renderModal();
    await buscar(user);
    await user.type(await screen.findByLabelText('Nombre'), 'Ana Prueba');
    await user.click(screen.getByLabelText('Para envío'));
    await user.type(screen.getByLabelText('Calle y número'), 'Av. Siempreviva 742');
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Para envío, calle, localidad, CP y provincia son obligatorios');
    expect(api.post).not.toHaveBeenCalled();
  });

  it('creates without address when it is not for shipping, with the S10 body', async () => {
    const user = userEvent.setup();
    renderModal();
    await buscar(user);
    await user.type(await screen.findByLabelText('Nombre'), '  Ana Prueba ');
    await user.type(screen.getByLabelText('Teléfono'), '11 5555-0000');
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));

    expect(api.post).toHaveBeenCalledWith('/clientes/alta', {
      documento_tipo: 'DNI',
      documento: '30111222',
      nombre: 'Ana Prueba',
      condicion_fiscal_id: 2,
      para_envio: false,
      direccion: null,
      localidad: null,
      codigo_postal: null,
      provincia_id: null,
      telefono: '11 5555-0000',
      email: null,
      sm_id: 7,
    });
  });

  it('sends the shipping address when it is for shipping', async () => {
    const user = userEvent.setup();
    renderModal();
    await buscar(user, '20-30111222-7', 'CUIT');
    await user.type(await screen.findByLabelText('Nombre'), 'Ana Prueba');
    await user.selectOptions(screen.getByLabelText('Condición fiscal'), '3');
    await user.type(screen.getByLabelText('Email'), 'ana@example.com');
    await user.click(screen.getByLabelText('Para envío'));
    await user.type(screen.getByLabelText('Calle y número'), 'Av. Siempreviva 742');
    await user.type(screen.getByLabelText('Localidad'), 'Springfield');
    await user.type(screen.getByLabelText('Código postal'), '1000');
    await user.selectOptions(screen.getByLabelText('Provincia'), '5');
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));

    expect(api.post).toHaveBeenCalledWith('/clientes/alta', {
      documento_tipo: 'CUIT',
      documento: '20301112227',
      nombre: 'Ana Prueba',
      condicion_fiscal_id: 3,
      para_envio: true,
      direccion: 'Av. Siempreviva 742',
      localidad: 'Springfield',
      codigo_postal: '1000',
      provincia_id: 5,
      telefono: null,
      email: 'ana@example.com',
      sm_id: 7,
    });
  });

  it('shows the new number, the card link and calls onCreated on success', async () => {
    const user = userEvent.setup();
    const { onCreated } = renderModal();
    await buscar(user);
    await user.type(await screen.findByLabelText('Nombre'), 'Ana Prueba');
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));

    expect(await screen.findByText(/N° 90001/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Ver ficha' })).toHaveAttribute('href', '/clientes?cliente=90001');
    expect(screen.queryByText(/Odoo/)).toBeNull();
    expect(onCreated).toHaveBeenCalledWith(expect.objectContaining({ cust_id: 90001 }));
  });

  it('notes that Odoo completes automatically when odoo_estado is pendiente', async () => {
    api.post.mockResolvedValue({
      status: 201,
      data: { cust_id: 90002, nombre: 'Ana Prueba', documento: '30111222', odoo_estado: 'pendiente' },
    });
    const user = userEvent.setup();
    renderModal();
    await buscar(user);
    await user.type(await screen.findByLabelText('Nombre'), 'Ana Prueba');
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));

    expect(await screen.findByText(/N° 90002/)).toBeInTheDocument();
    expect(screen.getByText(/Odoo se completa automáticamente/)).toBeInTheDocument();
  });

  it('shows the existing customers when the creation answers 409 documento_existente', async () => {
    api.post.mockRejectedValue(
      errorHttp(409, {
        codigo: 'documento_existente',
        detail: 'Ya existe un cliente con ese documento',
        existentes: [{ cust_id: 4512, nombre: 'Ferretería Sur', documento: '30111222' }],
      }),
    );
    const user = userEvent.setup();
    renderModal();
    await buscar(user);
    await user.type(await screen.findByLabelText('Nombre'), 'Ana Prueba');
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));

    expect(await screen.findByText('Ya existe un cliente con ese documento')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Ver ficha' })).toHaveAttribute('href', '/clientes?cliente=4512');
    expect(screen.queryByRole('button', { name: 'Crear cliente' })).toBeNull();
  });

  it('shows the GBP rejection message on a 502', async () => {
    api.post.mockRejectedValue(errorHttp(502, { codigo: 'gbp_rechazo', detail: 'GBP rechazó el alta: documento inválido' }));
    const user = userEvent.setup();
    renderModal();
    await buscar(user);
    await user.type(await screen.findByLabelText('Nombre'), 'Ana Prueba');
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('GBP rechazó el alta: documento inválido');
  });

  it('shows the uncertain-creation message on a 503 gbp_incierto', async () => {
    const detail = 'No se pudo confirmar el alta en GBP. Esperá unos minutos y buscá el documento antes de reintentar.';
    api.post.mockRejectedValue(errorHttp(503, { codigo: 'gbp_incierto', detail }));
    const user = userEvent.setup();
    renderModal();
    await buscar(user);
    await user.type(await screen.findByLabelText('Nombre'), 'Ana Prueba');
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(detail);
  });

  it('disables the creation when it is not enabled yet', async () => {
    opciones = { ...OPCIONES, habilitada: false };
    const user = userEvent.setup();
    renderModal();
    await buscar(user);
    await user.type(await screen.findByLabelText('Nombre'), 'Ana Prueba');

    expect(screen.getByText(/todavía no está habilitada/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Crear cliente' })).toBeDisabled();
  });

  it('prefills the phone and name from the placement', async () => {
    const user = userEvent.setup();
    renderModal({ inicial: { telefono: '+54 9 11 5555-0000', nombre: 'Ana' } });
    await buscar(user);

    expect(await screen.findByLabelText('Nombre')).toHaveValue('Ana');
    expect(screen.getByLabelText('Teléfono')).toHaveValue('+54 9 11 5555-0000');
  });
});

describe('ClienteAltaModal seller (gbp-ws-vendedores)', () => {
  const alFormulario = async (user) => {
    renderModal();
    await buscar(user);
    await user.type(await screen.findByLabelText('Nombre'), 'Ana Prueba');
  };

  it('shows a forced own seller read-only and sends it', async () => {
    const user = userEvent.setup();
    await alFormulario(user);

    const vendedor = screen.getByLabelText('Vendedor');
    expect(vendedor).toHaveValue('Vendedora Prueba');
    expect(vendedor).toHaveAttribute('readonly');
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));

    expect(api.post).toHaveBeenCalledWith('/clientes/alta', expect.objectContaining({ sm_id: 7 }));
  });

  it('lets a creator who may assign pick any seller, defaulting to their own', async () => {
    opciones = { ...OPCIONES, vendedor_editable: true };
    const user = userEvent.setup();
    await alFormulario(user);

    const vendedor = screen.getByLabelText('Vendedor');
    expect(vendedor).toHaveValue('7');
    expect(within(vendedor).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Seleccionar...',
      'Ana Otra',
      'Vendedora Prueba',
    ]);
    await user.selectOptions(vendedor, '10');
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));

    expect(api.post).toHaveBeenCalledWith('/clientes/alta', expect.objectContaining({ sm_id: 10 }));
  });

  it('requires a seller when the creator has none', async () => {
    opciones = { ...OPCIONES, vendedor: null, vendedor_editable: true };
    const user = userEvent.setup();
    await alFormulario(user);

    expect(screen.getByLabelText('Vendedor')).toHaveValue('');
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Elegí el vendedor');
    expect(api.post).not.toHaveBeenCalled();
  });

  it('a forced own seller that is not in the list can still create (GBP gets "Pricing", the seller stays in Pricing)', async () => {
    opciones = { ...OPCIONES, vendedor: { sm_id: 9, nombre: 'Vendedor Fuera De La Lista' } };
    const user = userEvent.setup();
    await alFormulario(user);

    expect(screen.getByLabelText('Vendedor')).toHaveValue('Vendedor Fuera De La Lista');
    expect(screen.queryByText(/usuario de GBP/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Crear cliente' })).toBeEnabled();
  });
});

// Owner 21/12: a DNI is Consumidor Final, never looked up for its tax condition; ARCA A13 only prefills the identity
// ("si consultás A13 pero no A5 en DNI?"). Fictional demo data.
describe('ClienteAltaModal DNI prefill from ARCA A13', () => {
  const JUAN = {
    cuit: '20301112226',
    nombre: 'PEREZ JUAN',
    direccion: 'CALLE INVENTADA 742',
    localidad: 'VILLA INVENTADA',
    codigo_postal: '1406',
    provincia_id: 5,
  };
  const JUANA = { ...JUAN, cuit: '27301112220', nombre: 'PEREZ JUANA', direccion: 'OTRA CALLE 1', provincia_id: 1 };
  const padronLlamado = () => api.get.mock.calls.filter(([url]) => url === '/clientes/alta/padron');

  it('looks the DNI up in ARCA and prefills name and address, keeping Consumidor Final', async () => {
    padron = { personas: [JUAN], motivo: null };
    const user = userEvent.setup();
    renderModal();
    await buscar(user);

    expect(await screen.findByLabelText('Nombre')).toHaveValue('PEREZ JUAN');
    expect(padronLlamado()).toEqual([['/clientes/alta/padron', { params: { documento: '30111222' } }]]);
    expect(screen.getByLabelText('Calle y número')).toHaveValue('CALLE INVENTADA 742');
    expect(screen.getByLabelText('Localidad')).toHaveValue('VILLA INVENTADA');
    expect(screen.getByLabelText('Código postal')).toHaveValue('1406');
    expect(screen.getByLabelText('Provincia')).toHaveValue('5');
    expect(screen.getByLabelText('Condición fiscal')).toHaveValue('2');
    expect(screen.getByText(/Datos de ARCA/)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));
    expect(api.post).toHaveBeenCalledWith(
      '/clientes/alta',
      expect.objectContaining({
        documento_tipo: 'DNI',
        nombre: 'PEREZ JUAN',
        condicion_fiscal_id: 2,
        direccion: 'CALLE INVENTADA 742',
        localidad: 'VILLA INVENTADA',
        codigo_postal: '1406',
        provincia_id: 5,
      }),
    );
  });

  it('lets the user pick when the DNI has several CUITs', async () => {
    padron = { personas: [JUAN, JUANA], motivo: null };
    const user = userEvent.setup();
    renderModal();
    await buscar(user);

    expect(await screen.findByText(/Hay varias personas con ese DNI/)).toBeInTheDocument();
    expect(screen.getByLabelText('Nombre')).toHaveValue('');

    await user.click(screen.getByRole('button', { name: /PEREZ JUANA/ }));

    expect(screen.getByLabelText('Nombre')).toHaveValue('PEREZ JUANA');
    expect(screen.getByLabelText('Calle y número')).toHaveValue('OTRA CALLE 1');
    expect(screen.getByLabelText('Provincia')).toHaveValue('1');
    expect(screen.getByLabelText('Condición fiscal')).toHaveValue('2');
  });

  it('keeps Consumidor Final and manual entry when ARCA has nothing', async () => {
    const user = userEvent.setup();
    renderModal();
    await buscar(user);

    expect(await screen.findByText('ARCA no tiene datos para ese DNI. Cargalos a mano.')).toBeInTheDocument();
    expect(screen.getByLabelText('Nombre')).toHaveValue('');
    expect(screen.getByLabelText('Condición fiscal')).toHaveValue('2');
  });

  it('keeps Consumidor Final and manual entry when the ARCA lookup fails', async () => {
    padron = errorHttp(500, { detail: 'boom' });
    const user = userEvent.setup();
    renderModal();
    await buscar(user);

    expect(await screen.findByText('No se pudo consultar ARCA. Cargá los datos a mano.')).toBeInTheDocument();
    expect(screen.getByLabelText('Condición fiscal')).toHaveValue('2');
    await user.type(screen.getByLabelText('Nombre'), 'Ana Prueba');
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));
    expect(api.post).toHaveBeenCalledWith('/clientes/alta', expect.objectContaining({ nombre: 'Ana Prueba', condicion_fiscal_id: 2 }));
  });

  it('never looks up a CUIT', async () => {
    const user = userEvent.setup();
    renderModal();
    await buscar(user, '30-71111111-5', 'CUIT');

    expect(await screen.findByLabelText('Nombre')).toBeInTheDocument();
    expect(padronLlamado()).toEqual([]);
  });

  it('keeps a condition changed by hand after the prefill', async () => {
    padron = { personas: [JUAN], motivo: null };
    const user = userEvent.setup();
    renderModal();
    await buscar(user);
    expect(await screen.findByLabelText('Nombre')).toHaveValue('PEREZ JUAN');

    await user.selectOptions(screen.getByLabelText('Condición fiscal'), '3');
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));

    expect(api.post).toHaveBeenCalledWith('/clientes/alta', expect.objectContaining({ condicion_fiscal_id: 3 }));
  });

  it('keeps a name the placement already gave', async () => {
    padron = { personas: [JUAN], motivo: null };
    const user = userEvent.setup();
    renderModal({ inicial: { nombre: 'Ana' } });
    await buscar(user);

    expect(await screen.findByLabelText('Calle y número')).toHaveValue('CALLE INVENTADA 742');
    expect(screen.getByLabelText('Nombre')).toHaveValue('Ana');
  });
});
