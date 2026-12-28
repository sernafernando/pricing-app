/** The window that creates a manual shipment, in Preparación → Export and in a venta por fuera: its fields and its body. */
import { toLocalDateString } from './dateUtils';

export const emptyShipment = () => ({
  fecha_envio: toLocalDateString(),
  receiver_name: '',
  phone: '',
  street_name: '',
  street_number: '',
  zip_code: '',
  city_name: '',
  logistica_id: '',
  transporte_id: '',
  comment: '',
  deposito_mensaje: '',
});

const number = (value) => (value ? parseInt(value, 10) : null);
const text = (value) => String(value ?? '').trim();

/** "Calle Inventada 742" in its street and its number; everything is the street when it has no number at the end. */
export function splitStreet(address) {
  const match = text(address).match(/^(.+?)\s+(\d+)$/);
  return match ? { street_name: match[1], street_number: match[2] } : { street_name: text(address), street_number: '' };
}

export const isComplete = (form) => Boolean(form.fecha_envio && text(form.receiver_name) && text(form.zip_code));

export const shipmentBody = (form) => ({
  fecha_envio: form.fecha_envio,
  receiver_name: text(form.receiver_name),
  phone: text(form.phone) || null,
  street_name: text(form.street_name) || 'S/N',
  street_number: text(form.street_number) || 'S/N',
  zip_code: text(form.zip_code),
  city_name: text(form.city_name) || 'Sin ciudad',
  comment: text(form.comment) || null,
  deposito_mensaje: text(form.deposito_mensaje) || null,
  logistica_id: number(form.logistica_id),
  transporte_id: number(form.transporte_id),
});
