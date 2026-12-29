/** Invented purchases for "Seriar productos", as `GET /serial-units/purchases` answers. */
const line = (pod_id, item_id, code, name, arrived, serials) => ({
  oc_comp_id: 1,
  oc_bra_id: 1,
  oc_poh_id: 50,
  pod_id,
  item_id,
  pedido_id: 7,
  code,
  name,
  arrived,
  pending: arrived - serials.length,
  units: serials.map((serial, index) => ({ id: pod_id * 100 + index + 1, serial })),
});

export const monitor = (...serials) => line(1, 501, '7790000000017', 'Monitor demo 24" IPS', 6, serials);
export const memory = (...serials) => line(2, 502, '7790000000024', 'Memoria demo 8 GB', 4, serials);
export const disk = (...serials) => line(3, 503, '7790000000031', 'Disco demo 480 GB', 1, serials);

export function purchase(lines = [monitor('SN-1', 'SN-2'), memory(), disk('SSD-55210')]) {
  return {
    id: 7,
    number: 'P-1204',
    supplier: 'Proveedor Demo SRL',
    arrived_on: '2026-12-28',
    state: 'recibido',
    products: lines.length,
    missing: lines.reduce((sum, one) => sum + one.pending, 0),
    lines,
  };
}

const { lines: _lines, ...summary } = purchase([monitor('SN-1', 'SN-2'), memory()]);
export const purchases = {
  enabled: true,
  purchases: [summary, { ...summary, id: 8, number: 'P-1198', supplier: 'Otro Proveedor SA', state: 'con_faltantes', products: 1, missing: 1 }],
};
