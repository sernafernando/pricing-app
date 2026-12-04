/**
 * The ML Side Panel extension's entry point and install guide (handoffs/extension-descarga-tarea.md S4, S7): a discreet
 * entry (just the version when installed and up to date), and a modal with the download of the latest version,
 * installed vs latest, and the numbered steps with screenshots, a copy button for chrome://extensions and the
 * troubleshooting. The installed version is what the extension's content script writes on <html>.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import api from '../../services/api';
import ExtensionEntry from './ExtensionEntry';
import ExtensionGuiaModal from './ExtensionGuiaModal';
import { useExtensionMlSidePanel, compararVersiones } from './useExtensionMlSidePanel';

function Pagina() {
  const extension = useExtensionMlSidePanel();
  const [abierta, setAbierta] = useState(false);
  return (
    <>
      <ExtensionEntry extension={extension} onAbrir={() => setAbierta(true)} />
      {abierta && <ExtensionGuiaModal extension={extension} onClose={() => setAbierta(false)} />}
    </>
  );
}

// ModalTesla has no dialog role: the guide is the modal under its title.
const findGuia = async () =>
  (await screen.findByRole('heading', { name: 'Extensión ML Side Panel' })).closest('.modal-tesla');

const instalar = (version) => {
  document.documentElement.dataset.mlPanel = '1';
  if (version) document.documentElement.dataset.mlPanelVersion = version;
};

let descargas;
beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url === '/extension/ml-sidepanel/version') return { data: { version: '0.8.5' } };
    if (url === '/extension/ml-sidepanel/descargar') {
      return { data: new Blob(['zip']), headers: { 'content-disposition': 'attachment; filename="ml-sidepanel-0.8.5.zip"' } };
    }
    throw new Error(`unexpected ${url}`);
  });
  descargas = [];
  URL.createObjectURL = vi.fn(() => 'blob:fake');
  URL.revokeObjectURL = vi.fn();
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function click() {
    descargas.push(this.download);
  });
});

afterEach(() => {
  delete document.documentElement.dataset.mlPanel;
  delete document.documentElement.dataset.mlPanelVersion;
  vi.restoreAllMocks();
});

describe('compararVersiones', () => {
  it.each([
    ['0.8.5', '0.8.4', 1],
    ['0.8.4', '0.8.5', -1],
    ['0.10', '0.9.9', 1],
    ['0.8', '0.8.0', 0],
    ['x', '0.8.0', null],
  ])('%s vs %s is %s', (a, b, esperado) => {
    expect(compararVersiones(a, b)).toBe(esperado);
  });
});

describe('the entry point', () => {
  it('not installed: the extension name, which opens the guide on "Instalar por primera vez"', async () => {
    const user = userEvent.setup();
    render(<Pagina />);

    await user.click(screen.getByRole('button', { name: 'Extensión ML Side Panel' }));

    const dialog = await findGuia();
    expect(within(dialog).getAllByRole('listitem')).toHaveLength(7);
    expect(dialog).toHaveTextContent('Instalada: no detectada en esta pestaña');
  });

  it('installed and up to date: only its version, no call to action', async () => {
    api.get.mockImplementation(async () => ({ data: { version: '0.8.4' } }));
    instalar('0.8.4');
    render(<Pagina />);

    const entry = await screen.findByRole('button', { name: 'Extensión ML Side Panel 0.8.4, al día' });
    expect(entry).toHaveTextContent(/^v0\.8\.4$/);
  });

  it('outdated: says a new version is out; the guide opens on "Actualizar" with installed vs latest', async () => {
    const user = userEvent.setup();
    instalar('0.8.4');
    render(<Pagina />);

    await user.click(await screen.findByRole('button', { name: 'Extensión ML Side Panel: hay una versión nueva (0.8.5)' }));

    const dialog = await findGuia();
    expect(dialog).toHaveTextContent('Instalada: 0.8.4 · Última: 0.8.5 · Hay una versión nueva');
    expect(within(dialog).getAllByRole('listitem')).toHaveLength(4);
    expect(dialog).toHaveTextContent('la misma carpeta de siempre');
  });

  it('a version before 0.8.4 (page marked, no version) counts as outdated', async () => {
    instalar(null);
    render(<Pagina />);

    expect(await screen.findByRole('button', { name: 'Extensión ML Side Panel: hay una versión nueva (0.8.5)' })).toBeInTheDocument();
  });

  it('an unreadable installed version is not called outdated', async () => {
    const user = userEvent.setup();
    instalar('0.8.4-beta');
    render(<Pagina />);

    // Once the latest version (0.8.5) is known, the unreadable one is still not "desactualizada".
    await user.click(await screen.findByRole('button', { name: 'Extensión ML Side Panel' }));
    const guia = await findGuia();
    await waitFor(() => expect(guia).toHaveTextContent('Última: 0.8.5'));
    // Neither outdated nor up to date: unknown (the entry keeps its plain name, the guide no verdict).
    expect(guia).not.toHaveTextContent('Hay una versión nueva');
    expect(guia).not.toHaveTextContent('Al día');
    expect(screen.getByRole('button', { name: 'Extensión ML Side Panel' })).toBeInTheDocument();
  });

  it('follows the content script when it marks the page after the first render', async () => {
    render(<Pagina />);
    await screen.findByRole('button', { name: 'Extensión ML Side Panel' });

    instalar('0.8.5');

    expect(await screen.findByRole('button', { name: 'Extensión ML Side Panel 0.8.5, al día' })).toBeInTheDocument();
  });
});

describe('the guide modal', () => {
  const abrir = async () => {
    const user = userEvent.setup();
    render(<Pagina />);
    await user.click(screen.getByRole('button', { name: 'Extensión ML Side Panel' }));
    return { user, dialog: await findGuia() };
  };

  it('downloads the latest version with its name', async () => {
    const { user, dialog } = await abrir();

    await user.click(await within(dialog).findByRole('button', { name: 'Descargar extensión (v0.8.5)' }));

    await waitFor(() => expect(descargas).toEqual(['ml-sidepanel-0.8.5.zip']));
    expect(api.get).toHaveBeenCalledWith('/extension/ml-sidepanel/descargar', { params: undefined, responseType: 'blob' });
  });

  it("a failed download says so and keeps the guide open", async () => {
    const { user, dialog } = await abrir();
    api.get.mockImplementation(async (url) => {
      if (url === '/extension/ml-sidepanel/descargar') throw new Error('network');
      return { data: { version: '0.8.5' } };
    });

    await user.click(await within(dialog).findByRole('button', { name: 'Descargar extensión (v0.8.5)' }));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent('No se pudo descargar la extensión');
  });

  it('the install steps carry the real chrome://extensions screenshots and a copy button for its address', async () => {
    const { user, dialog } = await abrir();
    // After userEvent.setup(), which installs its own clipboard.
    const writeText = vi.fn(async () => {});
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });

    expect(within(dialog).getByAltText('La página Extensiones de Chrome')).toBeInTheDocument();
    expect(
      within(dialog).getByAltText('Modo de desarrollador prendido, con el botón Cargar extensión sin empaquetar'),
    ).toBeInTheDocument();
    expect(dialog).toHaveTextContent('Cargar extensión sin empaquetar');
    expect(dialog).toHaveTextContent('Documentos\\ML Side Panel');

    await user.click(within(dialog).getByRole('button', { name: 'Copiar' }));

    expect(writeText).toHaveBeenCalledWith('chrome://extensions');
    expect(within(dialog).getByRole('button', { name: 'Copiado' })).toBeInTheDocument();
  });

  it('"Si algo falla" covers the panel not opening, an old version and Chrome\'s developer-mode warning', async () => {
    const { user, dialog } = await abrir();

    await user.click(within(dialog).getByRole('button', { name: 'Si algo falla' }));

    for (const problema of ['No abre el panel', 'Dice versión vieja', 'Chrome avisa por el modo de desarrollador']) {
      expect(within(dialog).getByText(problema)).toBeInTheDocument();
    }
  });

  it('without the server version the guide still works and says it is not available', async () => {
    api.get.mockImplementation(async () => {
      throw new Error('offline');
    });
    const { dialog } = await abrir();

    await waitFor(() => expect(dialog).toHaveTextContent('Última: no disponible'));
    expect(within(dialog).getByRole('button', { name: 'Descargar extensión' })).toBeEnabled();
  });
});
