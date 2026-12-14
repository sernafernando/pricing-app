/**
 * Zebra Browser Print integration.
 *
 * Zebra Browser Print is Zebra's local agent: it runs on the packing PC and sends ZPL to the USB Zebra printers. It
 * listens on http://127.0.0.1:9100 and https://127.0.0.1:9101; an https page (Pricing in production) must use the
 * https port, as Zebra's own JS SDK does.
 *
 * - `listarImpresoras()`: the printers the agent sees, or why it cannot be used:
 *   - `ok`: the agent answered;
 *   - `no_disponible`: nothing answered (not installed, not running, or its localhost certificate not accepted);
 *   - `permiso`: the agent is there but holds the request: the first time a site uses it, Browser Print asks the
 *     operator to allow that site, and answers only after they accept.
 * - `printZpl(zpl, nombre, { reintentable })`: sends the ZPL to the printer chosen on this PC (or the first one). When
 *   it cannot, it downloads the .zpl as before. With `reintentable`, a pending permission or a refused send is
 *   returned instead (`method: 'none'`) so the screen can ask to accept the popup and retry, or offer the download:
 *   a print is never lost.
 */

const HTTP_URL = 'http://127.0.0.1:9100';
const HTTPS_URL = 'https://127.0.0.1:9101';
// The page where Chrome accepts the agent's localhost certificate, once per PC (same host as HTTPS_URL).
export const ZEBRA_SSL_URL = `${HTTPS_URL}/ssl_support`;
export const ZEBRA_DESCARGA_URL = 'https://www.zebra.com/us/en/support-downloads/software/printer-software/browser-print.html';
const DISCOVER_TIMEOUT = 4000;
const WRITE_TIMEOUT = 10000;
const IMPRESORA_KEY = 'zebra.impresora';

const baseUrl = () => (window.location.protocol === 'https:' ? HTTPS_URL : HTTP_URL);

async function fetchConTimeout(url, init, ms) {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), ms);
  try {
    return await fetch(url, { ...init, signal: controller.signal });
  } finally {
    clearTimeout(timeoutId);
  }
}

/** The printer uid chosen on this PC, or null. */
export const impresoraGuardada = () => {
  try {
    return localStorage.getItem(IMPRESORA_KEY);
  } catch {
    return null;
  }
};

/** Remember the printer of this PC. */
export const guardarImpresora = (uid) => {
  try {
    if (uid) localStorage.setItem(IMPRESORA_KEY, uid);
    else localStorage.removeItem(IMPRESORA_KEY);
  } catch {
    // Private mode: the first printer is used every time.
  }
};

/**
 * The printers the agent sees.
 *
 * @returns {Promise<{estado: 'ok'|'no_disponible'|'permiso', impresoras: object[]}>}
 */
export const listarImpresoras = async () => {
  try {
    const response = await fetchConTimeout(`${baseUrl()}/available`, {}, DISCOVER_TIMEOUT);
    // The agent answers but refuses the site: the operator has to allow it. Any other error: the agent is not usable.
    if (response.status === 401 || response.status === 403) return { estado: 'permiso', impresoras: [] };
    if (!response.ok) return { estado: 'no_disponible', impresoras: [] };
    const data = await response.json();
    // Browser Print answers { printer: [...] } (older builds: { deviceList: [...] }).
    const impresoras = (data.printer || data.deviceList || []).filter((d) => !d.deviceType || d.deviceType === 'printer');
    return { estado: 'ok', impresoras };
  } catch (err) {
    // A timeout is the agent holding the request while its "allow this site" popup waits.
    if (err?.name === 'AbortError') return { estado: 'permiso', impresoras: [] };
    return { estado: 'no_disponible', impresoras: [] };
  }
};

const elegir = (impresoras) => {
  const uid = impresoraGuardada();
  return impresoras.find((p) => p.uid === uid) ?? impresoras[0] ?? null;
};

/** Send ZPL to one printer the way Zebra's SDK does: POST /write with `{device, data}`. */
const sendToZebra = async (zpl, printer) => {
  try {
    const response = await fetchConTimeout(
      `${baseUrl()}/write`,
      { method: 'POST', headers: { 'Content-Type': 'text/plain' }, body: JSON.stringify({ device: printer, data: zpl }) },
      WRITE_TIMEOUT,
    );
    return response.ok;
  } catch {
    return false;
  }
};

/**
 * Download the ZPL as a .zpl file.
 *
 * @param {string} zpl - ZPL content
 * @param {string} nombre - file name suffix (shipping id or batch)
 */
export const descargarZpl = (zpl, nombre) => {
  const blob = new Blob([zpl], { type: 'text/plain' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `etiqueta_${nombre}.zpl`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
};

/**
 * Print ZPL: straight to the Zebra through Browser Print, or a .zpl download.
 *
 * @param {string} zpl - ZPL content
 * @param {string} nombre - file name suffix if it is downloaded
 * @param {{reintentable?: boolean}} opciones - with `reintentable`, a pending permission or a refused send is
 *   returned (`method: 'none'`) instead of downloading
 * @returns {Promise<{method: 'zebra'|'download'|'none', success: boolean, estado: string, impresora?: string}>}
 */
export const printZpl = async (zpl, nombre, { reintentable = false } = {}) => {
  const { estado, impresoras } = await listarImpresoras();
  let motivo = estado;
  if (estado === 'ok') {
    const printer = elegir(impresoras);
    if (printer && (await sendToZebra(zpl, printer))) {
      return { method: 'zebra', success: true, estado: 'ok', impresora: printer.name };
    }
    motivo = printer ? 'error_envio' : 'no_disponible';
  }
  if (reintentable && (motivo === 'permiso' || motivo === 'error_envio')) {
    return { method: 'none', success: false, estado: motivo };
  }
  descargarZpl(zpl, nombre);
  return { method: 'download', success: true, estado: motivo };
};
