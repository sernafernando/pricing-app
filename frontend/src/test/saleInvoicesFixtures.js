/** Invented answers of `GET /ventas-fuera-pedidos/{id}/documentos`, one for each state of the Factura box. */
const RECEIVER = {
  nombre: 'Comercio Demo SA',
  documento_tipo: 'CUIT',
  documento: '30000000007',
  condicion_iva: 'Responsable Inscripto',
};
const DOCUMENT = {
  id: 71,
  clase: 'factura',
  origen_id: null,
  estado: 'enviando',
  ambiente: null, // until ARCA answers
  sin_respuesta: false,
  necesita_persona: false,
  error: null,
  letra: null,
  numero: null,
  fecha: null,
  cae: null,
  cae_vence: null,
  neto: null,
  importe_iva: null,
  total: null,
  tiene_pdf: false,
  puede_acreditar: false,
  puede_resolver: false,
  can_ask_again: false,
  nota: null,
  resuelto_por: null,
  creado_por: 'Operador Demo',
  creado_el: '2026-12-24T10:05:00-03:00',
};
const ISSUED = {
  ...DOCUMENT,
  estado: 'emitido',
  ambiente: 'homologation',
  letra: 'A',
  numero: '00001-00000007',
  fecha: '2026-12-24',
  cae: '76510000000001',
  cae_vence: '2027-01-03',
  neto: '1301.50',
  importe_iva: '168.32',
  total: '1469.82',
  tiene_pdf: true,
};
const NOTE = { ...ISSUED, id: 72, clase: 'nota_credito', origen_id: 71, numero: '00001-00000002', cae: '76510000000002' };
const answer = (documentos, changes = {}) => ({
  ambiente: 'homologation',
  puede_facturar: false,
  sale_state: 'confirmado',
  needs_decision: false,
  can_cancel: true,
  motivos: [],
  receptor: RECEIVER,
  total: '1469.82',
  documentos,
  ...changes,
});

export const REASONS = [
  { texto: 'Comercio Demo SA no tiene condición de IVA', cust_id: 501, item_id: null },
  { texto: 'Mouse inalámbrico demo todavía no está en Odoo', cust_id: null, item_id: 7002 },
];

export const INVOICES = {
  ready: answer([], { puede_facturar: true, sale_state: 'borrador' }),
  blocked: answer([], { motivos: REASONS, sale_state: 'borrador' }),
  sending: answer([DOCUMENT]),
  noAnswer: answer([{ ...DOCUMENT, sin_respuesta: true }]),
  toSolve: answer([{ ...DOCUMENT, sin_respuesta: true, necesita_persona: true, puede_resolver: true, can_ask_again: true }]),
  toTakeOver: answer([{ ...DOCUMENT, sin_respuesta: true, necesita_persona: true, can_ask_again: true }]),
  closed: answer(
    [{ ...DOCUMENT, estado: 'cerrado', nota: 'No está en ARCA: la busqué por importe y fecha.', resuelto_por: 'Admin Demo' }],
    { puede_facturar: true },
  ),
  needsPerson: answer([{ ...DOCUMENT, sin_respuesta: true, necesita_persona: true }]),
  refused: answer(
    [{ ...DOCUMENT, estado: 'rechazado', error: 'ARCA: 10015 - El CUIT del receptor no figura en el padrón.' }],
    { puede_facturar: true },
  ),
  issued: answer([{ ...ISSUED, puede_acreditar: true }], { can_cancel: false }),
  credited: answer([ISSUED, NOTE], { needs_decision: true }),
  // Opened again after its credit note, to correct its data.
  reopened: answer([ISSUED, NOTE], { sale_state: 'borrador', puede_facturar: true }),
  cancelled: answer([ISSUED, NOTE], { sale_state: 'anulado', can_cancel: false }),
};

/** The invoice of a sale as the list of sales carries it (`pedidos[].factura`). */
export const LIST_INVOICE = {
  estado: 'emitido',
  sin_respuesta: false,
  necesita_persona: false,
  ambiente: 'homologation',
  letra: 'A',
  numero: '00001-00000007',
  acreditada: false,
};
