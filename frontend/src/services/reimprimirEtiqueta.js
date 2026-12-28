import api from './api';
import { printZpl } from './zebraPrint';

/**
 * Prints the MercadoLibre label of one shipment, from Envíos Flex or Checkeo Colecta (`url`): our kept copy, or the one
 * MercadoLibre gives when there is none. Returns the notice to show; without a label it throws with the reason.
 */
export async function reimprimirEtiqueta(url, shippingId) {
  const { data } = await api.get(url);
  if (!data.ok) throw new Error(data.error || 'No se pudo obtener la etiqueta');
  const enZebra = (await printZpl(data.zpl, shippingId)).method === 'zebra';
  const destino = enZebra ? 'enviada a la impresora' : 'descargada (Zebra no disponible)';
  const origen = data.copia ? ' Es la copia guardada.' : '';
  return { message: `Etiqueta ${shippingId} ${destino}.${origen}`, type: enZebra ? 'success' : 'warning' };
}
