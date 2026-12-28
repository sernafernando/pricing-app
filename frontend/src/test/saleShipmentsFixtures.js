/** Invented answers of `GET /ventas-fuera-pedidos/{id}/envios`, one for each state of the Envío box. */
export const SHIPMENT = {
  shipping_id: 'MAN_20261228113005_1',
  fecha_envio: '2026-12-29',
  receiver_name: 'Comercio Demo SA',
  phone: '11 5555-0100',
  street_name: 'Calle Inventada',
  street_number: '742',
  zip_code: '1000',
  city_name: 'Ciudad Demo',
  logistica_id: 1,
  logistica: 'Logística Demo Norte',
  transporte_id: null,
  transporte: null,
  comment: '',
  deposito_mensaje: '',
  status: 'ready_to_ship',
  flag: null,
  flag_reason: null,
  scanned_at: null,
  can_correct: true,
  previous_customer: null,
  cost: '3500.00',
  cost_source: 'real_flex',
};
const answer = (shipments, changes = {}) => ({
  enabled: true,
  can_load: true,
  shipments,
  prefill: {
    receiver_name: 'Comercio Demo SA',
    phone: '11 5555-0100',
    street_name: 'Calle Inventada',
    street_number: '742',
    zip_code: '1000',
    city_name: 'Ciudad Demo',
  },
  logisticas: [
    { id: 1, nombre: 'Logística Demo Norte' },
    { id: 2, nombre: 'Logística Demo Sur' },
  ],
  transportes: [{ id: 5, nombre: 'Transporte Ejemplo', direccion: 'Av. Demo 1200', telefono: '11 5555-0200', horario: '8 a 17' }],
  markup: null,
  ...changes,
});
const CLOSED = { can_load: false, prefill: null, logisticas: [], transportes: [] };

export const SHIPMENTS = {
  none: answer([]),
  off: answer([], { ...CLOSED, enabled: false }),
  noPermission: answer([], CLOSED),
  loaded: answer([SHIPMENT], { markup: '10.89' }),
  otherCustomer: answer([{ ...SHIPMENT, previous_customer: 'Comercio Demo SA' }], { markup: '10.89' }),
  cancelled: answer(
    [{ ...SHIPMENT, can_correct: false, flag: 'envio_cancelado', flag_reason: 'Se anuló la venta N° 41: Se arrepintió' }],
    CLOSED,
  ),
  onItsWay: answer([{ ...SHIPMENT, can_correct: false, status: 'shipped', scanned_at: '2026-12-29T12:14:00Z' }], CLOSED),
};
