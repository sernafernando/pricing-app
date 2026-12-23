// Texts of the "Estado de WhatsApp" panel (pages/WhatsappEstado.jsx), apart so the page only exports its component.

const WAHA = {
  WORKING: 'Conectada',
  STARTING: 'Iniciando',
  STOPPED: 'Detenida',
  SCAN_QR_CODE: 'Falta escanear el QR',
  FAILED: 'Con error',
};

const SONDEO = {
  webhook: 'Webhook: lee cada 30 min',
  cada_5_min: 'Sin webhook: lee cada 5 min',
  apagada: 'No se lee',
};

/** WAHA's session status in words, or why it is unknown. */
export const textoWaha = (waha) => (waha?.error ? waha.error : waha?.estado ? WAHA[waha.estado] ?? waha.estado : 'Sin dato');

export const textoSondeo = (sondeo) => SONDEO[sondeo] ?? sondeo;

/** Whether a webhook event came in the last 30 minutes: the API never gives its time (a familiar chat's event counts too). */
export const textoWebhook = (reciente) => (reciente ? 'Llegó en los últimos 30 min' : 'Nada en los últimos 30 min');
