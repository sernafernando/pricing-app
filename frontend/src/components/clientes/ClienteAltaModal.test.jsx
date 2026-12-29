/**
 * cargador-clientes S2, S3, S9a, S10: the shared "Nuevo cliente" modal. The document comes first and an existing
 * customer is shown instead of creating a duplicate; name is required; DNI defaults to Consumidor Final; shipping
 * requires calle, localidad, CP and provincia; the POST body is the S10 contract. Fictional demo data.
 *
 * The seller (gbp-ws-vendedores S1): a creator with a seller of their own and without clientes.asignar_vendedor sees
 * theirs read-only; anyone else picks one of the sellers with a GBP web-service user, by default their own.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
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
  largos: { nombre: 100, direccion: 500, localidad: 255, codigo_postal: 20, telefono: 100 },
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
let altaPendiente;

const errorHttp = (status, data) => Object.assign(new Error(`HTTP ${status}`), { response: { status, data } });

beforeEach(() => {
  opciones = { ...OPCIONES };
  existentes = [];
  altaPendiente = false;
  padron = { personas: [], motivo: 'ARCA no tiene datos para ese DNI. Cargalos a mano.' };
  api.get.mockReset().mockImplementation((url, config) => {
    if (url === '/clientes/alta/opciones') return Promise.resolve({ data: opciones });
    if (url === '/clientes/alta/buscar') {
      const documento = String(config?.params?.documento ?? '').replace(/\D/g, '');
      return Promise.resolve({ data: { documento, existentes, alta_pendiente: altaPendiente } });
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

  describe('without a valid Odoo key', () => {
    const message = 'Para crear clientes necesitás tu clave de Odoo. Ahora no tenés una activa.';

    it('says it when it opens and does not go on to the form', async () => {
      opciones = { ...OPCIONES, access_problem: { problem: 'no_key', message } };
      const user = userEvent.setup();
      renderModal();
      expect(await screen.findByText(message)).toBeInTheDocument();
      await buscar(user);
      expect(await screen.findByRole('alert')).toHaveTextContent('Ese documento no tiene cliente');
      expect(screen.queryByLabelText('Nombre')).not.toBeInTheDocument();
    });

    it('gets the key there and goes on', async () => {
      opciones = { ...OPCIONES, access_problem: { problem: 'no_key', message } };
      const user = userEvent.setup();
      renderModal();
      await user.click(await screen.findByRole('button', { name: 'Activar mi clave' }));
      expect(api.post).toHaveBeenCalledWith('/clientes/alta/odoo-key');
      await waitFor(() => expect(screen.queryByText(message)).not.toBeInTheDocument());
      await buscar(user);
      expect(await screen.findByLabelText('Nombre')).toBeInTheDocument();
    });

    it('says why when the key could not be issued', async () => {
      opciones = { ...OPCIONES, access_problem: { problem: 'no_key', message } };
      api.post.mockRejectedValue(errorHttp(503, { codigo: 'clave_odoo_no_emitida', detail: 'Probá en unos minutos.' }));
      const user = userEvent.setup();
      renderModal();
      await user.click(await screen.findByRole('button', { name: 'Activar mi clave' }));
      expect(await screen.findByRole('alert')).toHaveTextContent('Probá en unos minutos.');
      expect(screen.getByText(message)).toBeInTheDocument();
    });

    it('offers no button to who lacks the permission', async () => {
      opciones = { ...OPCIONES, access_problem: { problem: 'no_permission', message: 'Pedile el permiso.' } };
      renderModal();
      expect(await screen.findByText('Pedile el permiso.')).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Activar mi clave' })).not.toBeInTheDocument();
    });

    it('keeps what was typed when the key stops working before saving', async () => {
      const user = userEvent.setup();
      renderModal();
      await buscar(user);
      await user.type(await screen.findByLabelText('Nombre'), 'Ana Prueba');
      api.post.mockRejectedValueOnce(errorHttp(403, { codigo: 'sin_clave_odoo', detail: message, problem: 'no_key' }));
      await user.click(screen.getByRole('button', { name: 'Crear cliente' }));
      expect(await screen.findByText(message)).toBeInTheDocument();
      expect(screen.getByLabelText('Nombre')).toHaveValue('Ana Prueba');
      await user.click(screen.getByRole('button', { name: 'Activar mi clave' }));
      await waitFor(() => expect(screen.getByRole('button', { name: 'Crear cliente' })).toBeEnabled());
    });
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

  it('looks a CUIT up too: its legal name, never a fiscal condition', async () => {
    padron = { personas: [{ ...JUAN, cuit: '30711111115', nombre: 'INVENTADA SRL' }], motivo: null };
    const user = userEvent.setup();
    renderModal();
    await buscar(user, '30-71111111-5', 'CUIT');

    expect(await screen.findByLabelText('Nombre')).toHaveValue('INVENTADA SRL');
    expect(padronLlamado()).toEqual([['/clientes/alta/padron', { params: { documento: '30711111115' } }]]);
    expect(screen.getByLabelText('Condición fiscal')).toHaveValue('');
    expect(screen.getByText(/Elegí la condición fiscal/)).toBeInTheDocument();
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

  it('replaces the suggested name the placement gave with the one ARCA has', async () => {
    padron = { personas: [JUAN], motivo: null };
    const user = userEvent.setup();
    renderModal({ inicial: { nombre: 'Juancito' } });
    await buscar(user);

    expect(await screen.findByLabelText('Calle y número')).toHaveValue('CALLE INVENTADA 742');
    expect(screen.getByLabelText('Nombre')).toHaveValue('PEREZ JUAN');
  });

  it('keeps the suggested name, told as such, when ARCA has nothing', async () => {
    const user = userEvent.setup();
    renderModal({ inicial: { nombre: 'Juancito' } });
    await buscar(user);

    expect(await screen.findByLabelText('Nombre')).toHaveValue('Juancito');
    expect(screen.getByText(/nombre de WhatsApp/i)).toBeInTheDocument();
    await user.type(screen.getByLabelText('Nombre'), ' Prueba');
    expect(screen.queryByText(/nombre de WhatsApp/i)).toBeNull();
  });

  // Review A1: another document is another person.
  const cambiarA = async (user, documento, tipo) => {
    await user.click(screen.getByRole('button', { name: 'Cambiar documento' }));
    await user.clear(screen.getByLabelText('Número de documento'));
    await buscar(user, documento, tipo);
    await screen.findByLabelText('Nombre');
  };

  it('another document clears what ARCA filled for the previous person', async () => {
    padron = { personas: [JUAN], motivo: null };
    const user = userEvent.setup();
    renderModal({ inicial: { nombre: 'Juancito', telefono: '11 0000' } });
    await buscar(user);
    expect(await screen.findByLabelText('Calle y número')).toHaveValue('CALLE INVENTADA 742');

    padron = { personas: [], motivo: 'ARCA no tiene datos para ese CUIT/CUIL. Cargalos a mano.' };
    await cambiarA(user, '30-71111111-5', 'CUIT');

    expect(screen.getByLabelText('Nombre')).toHaveValue('Juancito');
    for (const campo of ['Calle y número', 'Localidad', 'Código postal', 'Provincia', 'Condición fiscal']) {
      expect(screen.getByLabelText(campo)).toHaveValue('');
    }
    expect(screen.getByLabelText('Teléfono')).toHaveValue('11 0000');
  });

  it('another document takes its own ARCA data and keeps what was typed by hand', async () => {
    padron = { personas: [JUAN], motivo: null };
    const user = userEvent.setup();
    renderModal();
    await buscar(user);
    await user.clear(await screen.findByLabelText('Localidad'));
    await user.type(screen.getByLabelText('Localidad'), 'Escrita a mano');

    padron = { personas: [{ cuit: '30711111115', nombre: 'INVENTADA SRL', direccion: 'AV OTRA 1' }], motivo: null };
    await cambiarA(user, '30711111115', 'CUIT');

    await waitFor(() => expect(screen.getByLabelText('Nombre')).toHaveValue('INVENTADA SRL'));
    expect(screen.getByLabelText('Calle y número')).toHaveValue('AV OTRA 1');
    expect(screen.getByLabelText('Código postal')).toHaveValue('');
    expect(screen.getByLabelText('Localidad')).toHaveValue('Escrita a mano');
  });

  it('picking another of the persons of a DNI leaves nothing of the first one', async () => {
    padron = { personas: [JUAN, { cuit: '27301112220', nombre: 'PEREZ JUANA' }], motivo: null };
    const user = userEvent.setup();
    renderModal();
    await buscar(user);
    await user.click(await screen.findByRole('button', { name: /PEREZ JUAN ·/ }));
    expect(screen.getByLabelText('Localidad')).toHaveValue('VILLA INVENTADA');
    await user.click(screen.getByRole('button', { name: /PEREZ JUANA/ }));
    expect(screen.getByLabelText('Nombre')).toHaveValue('PEREZ JUANA');
    expect(screen.getByLabelText('Localidad')).toHaveValue('');
    expect(screen.getByLabelText('Condición fiscal')).toHaveValue('2');
  });

  it('never replaces a name typed by hand with the ARCA one', async () => {
    const user = userEvent.setup();
    renderModal({ inicial: { nombre: 'Juancito' } });
    await buscar(user);
    await user.type(await screen.findByLabelText('Nombre'), ' Prueba');
    await user.click(screen.getByRole('button', { name: 'Cambiar documento' }));
    padron = { personas: [JUAN], motivo: null };
    await user.click(screen.getByRole('button', { name: 'Buscar' }));

    expect(await screen.findByLabelText('Calle y número')).toHaveValue('CALLE INVENTADA 742');
    expect(screen.getByLabelText('Nombre')).toHaveValue('Juancito Prueba');
  });
});

describe('ClienteAltaModal: the seller of the placement', () => {
  it('is preselected when the creator may choose it', async () => {
    opciones = { ...OPCIONES, vendedor_editable: true };
    const user = userEvent.setup();
    renderModal({ inicial: { vendedor: 10 } });
    await buscar(user);
    expect(await screen.findByLabelText('Vendedor')).toHaveValue('10');
  });

  it.each([
    ['the creator may not choose it', { vendedor_editable: false }, 10, 'Vendedora Prueba'],
    ['it is not one of the sellers', { vendedor_editable: true }, 99, '7'],
  ])('gives way to the default when %s', async (_caso, cambios, vendedor, valor) => {
    opciones = { ...OPCIONES, ...cambios };
    const user = userEvent.setup();
    renderModal({ inicial: { vendedor } });
    await buscar(user);
    expect(await screen.findByLabelText('Vendedor')).toHaveValue(valor);
  });
});

describe('ClienteAltaModal: lengths', () => {
  it.each([
    ['Código postal', '1'.repeat(21), 'El código postal puede tener hasta 20 caracteres.'],
    ['Teléfono', '1'.repeat(101), 'El teléfono puede tener hasta 100 caracteres.'],
    ['Calle y número', 'x'.repeat(501), 'La dirección puede tener hasta 500 caracteres.'],
    ['Localidad', 'x'.repeat(256), 'La localidad puede tener hasta 255 caracteres.'],
  ])('refuses a too long %s before calling the backend', async (campo, valor, mensaje) => {
    const user = userEvent.setup();
    renderModal({ inicial: { nombre: 'Ana Prueba' } });
    await buscar(user);
    await user.click(await screen.findByLabelText(campo));
    await user.paste(valor);
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));

    expect(screen.getByRole('alert')).toHaveTextContent(mensaje);
    expect(api.post).not.toHaveBeenCalled();
  });

  it('does not count the spaces around the value', async () => {
    const user = userEvent.setup();
    renderModal({ inicial: { nombre: 'Ana Prueba' } });
    await buscar(user);
    await user.click(await screen.findByLabelText('Código postal'));
    await user.paste(` ${'1'.repeat(20)} `);
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));

    expect(api.post).toHaveBeenCalledWith('/clientes/alta', expect.objectContaining({ codigo_postal: '1'.repeat(20) }));
  });
});

describe('ClienteAltaModal: a create to be confirmed in GBP', () => {
  const REVISAR = '/clientes/alta/pendiente/revisar';
  const RESOLVER = '/clientes/alta/pendiente/resolver';
  const CLIENTE = { cust_id: 90001, nombre: 'Ana Prueba', documento: '30111222', odoo_estado: 'pendiente' };
  let revision;

  beforeEach(() => {
    revision = { documento: '30111222', coincidencias: [], puede_liberar: true, minutos_para_liberar: 0 };
    api.post.mockImplementation((url, cuerpo) => {
      if (url === REVISAR) return Promise.resolve({ data: revision });
      if (url === RESOLVER) {
        const vincular = cuerpo.accion === 'vincular';
        return Promise.resolve({
          data: vincular ? { resultado: 'vinculado', cliente: CLIENTE } : { resultado: 'liberado', cliente: null },
        });
      }
      return Promise.reject(new Error(`unexpected POST ${url}`));
    });
  });

  it('the search shows it instead of the form, and the chosen GBP customer is linked', async () => {
    altaPendiente = true;
    revision = {
      ...revision,
      puede_liberar: false,
      coincidencias: [
        { cust_id: 90001, nombre: 'ANA PRUEBA', en_pricing: false },
        { cust_id: 90002, nombre: 'ANA P', en_pricing: true },
      ],
    };
    const user = userEvent.setup();
    const { onCreated } = renderModal();
    await buscar(user);

    expect(await screen.findByText(/sin confirmar en GBP/)).toBeInTheDocument();
    expect(screen.queryByLabelText('Nombre')).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Revisar en GBP' }));

    expect(api.post).toHaveBeenCalledWith(REVISAR, { documento: '30111222' });
    expect(await screen.findByText(/ya está en Pricing/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Liberar documento' })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Vincular N° 90001' }));

    expect(api.post).toHaveBeenCalledWith(RESOLVER, { documento: '30111222', accion: 'vincular', cust_id: 90001 });
    expect(await screen.findByText(/Cliente vinculado/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Ver ficha' })).toHaveAttribute('href', '/clientes?cliente=90001');
    expect(onCreated).toHaveBeenCalledWith(CLIENTE);
  });

  it('releasing goes on to the form', async () => {
    altaPendiente = true;
    const user = userEvent.setup();
    renderModal();
    await buscar(user);
    await user.click(await screen.findByRole('button', { name: 'Revisar en GBP' }));
    altaPendiente = false;
    await user.click(await screen.findByRole('button', { name: 'Liberar documento' }));

    expect(api.post).toHaveBeenCalledWith(RESOLVER, { documento: '30111222', accion: 'liberar' });
    expect(await screen.findByLabelText('Nombre')).toBeInTheDocument();
  });

  it('cannot release while GBP may still be creating it', async () => {
    altaPendiente = true;
    revision = { ...revision, puede_liberar: false, minutos_para_liberar: 12 };
    const user = userEvent.setup();
    renderModal();
    await buscar(user);
    await user.click(await screen.findByRole('button', { name: 'Revisar en GBP' }));

    expect(await screen.findByText(/Se puede liberar en 12 min/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Liberar documento' })).toBeNull();
  });

  it('never offers to release a customer GBP gave a number to', async () => {
    altaPendiente = true;
    revision = { ...revision, puede_liberar: false, cust_id_gbp: 90001 };
    const user = userEvent.setup();
    renderModal();
    await buscar(user);
    await user.click(await screen.findByRole('button', { name: 'Revisar en GBP' }));

    expect(await screen.findByText(/GBP creó este cliente con el N° 90001/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Liberar|Vincular/ })).toBeNull();
  });

  it('shows the reason and offers nothing when GBP does not answer', async () => {
    altaPendiente = true;
    api.post.mockRejectedValue(errorHttp(503, { codigo: 'gbp_sin_lectura', detail: 'GBP no respondió bien' }));
    const user = userEvent.setup();
    renderModal();
    await buscar(user);
    await user.click(await screen.findByRole('button', { name: 'Revisar en GBP' }));

    expect(await screen.findByText('GBP no respondió bien')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Liberar|Vincular/ })).toBeNull();
  });

  it.each([
    [500, 'registro_local_fallido'],
    [503, 'gbp_incierto'],
    [409, 'alta_por_confirmar'],
  ])('a create answering %s %s shows it and cannot be sent again', async (status, codigo) => {
    api.post.mockRejectedValue(errorHttp(status, { codigo, detail: 'Se creó en GBP con el número 90001' }));
    const user = userEvent.setup();
    renderModal({ inicial: { nombre: 'Ana Prueba' } });
    await buscar(user);
    await user.click(await screen.findByRole('button', { name: 'Crear cliente' }));

    expect(await screen.findByText('Se creó en GBP con el número 90001')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Revisar en GBP' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Crear cliente' })).toBeNull();
  });

  it('the document cannot change while GBP is being asked', async () => {
    altaPendiente = true;
    let responder;
    api.post.mockImplementation(() => new Promise((resolve) => (responder = resolve)));
    const user = userEvent.setup();
    renderModal();
    await buscar(user);
    await user.click(await screen.findByRole('button', { name: 'Revisar en GBP' }));

    expect(screen.getByLabelText('Número de documento')).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Buscar' })).toBeDisabled();
    responder({ data: revision });
    expect(await screen.findByRole('button', { name: 'Liberar documento' })).toBeInTheDocument();
    expect(screen.getByLabelText('Número de documento')).toBeEnabled();
  });

  it('typing another document hides it', async () => {
    altaPendiente = true;
    const user = userEvent.setup();
    renderModal();
    await buscar(user);
    await screen.findByRole('button', { name: 'Revisar en GBP' });
    await user.type(screen.getByLabelText('Número de documento'), '9');

    expect(screen.queryByRole('button', { name: 'Revisar en GBP' })).toBeNull();
  });
});
