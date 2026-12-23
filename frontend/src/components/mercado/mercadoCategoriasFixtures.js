/**
 * Mocked answers of the Categorías API (handoffs/nubimetrics-categorias-contrato.md + buscar's changes 10/12 17:24) for
 * PR6's tests and screenshots. Invented figures; swap for buscar's captured shapes when PR5 lands.
 */
export const CATEGORIAS_ROUTER = {
  aproximado: true,
  desde_cache: false,
  consultado_at: '2026-12-10T14:00:00Z',
  categorias: [
    {
      id: 'MLA1648-MLA1700-MLA430901',
      nombre: 'Routers',
      ruta: 'Computación > Conectividad y Redes > Routers',
      vendedores: 1520,
      unidades: 41000,
      ticket_promedio: 52000,
      crecimiento_interanual: 0.08,
      crecimiento_anio: 0.05,
    },
    {
      id: 'MLA5725-MLA4589-MLA431000',
      nombre: 'Routers inalámbricos para auto',
      ruta: 'Accesorios para Vehículos > Electrónica > Routers inalámbricos para auto',
      vendedores: 40,
      unidades: 300,
      ticket_promedio: 89000,
      crecimiento_interanual: -0.12,
      crecimiento_anio: null,
    },
  ],
};

const fila = (posicion, nombre, unidades, extra = {}) => ({
  posicion,
  nombre,
  unidades,
  facturacion: unidades * 28000,
  es_catalogo: true,
  full: posicion % 2 === 1,
  tendencia: 'igual',
  crecimiento_unidades: 0.02,
  crecimiento_facturacion: 0.03,
  vendedores: 30 + posicion,
  publicaciones: 60 + posicion,
  participacion: unidades / 41000,
  ...extra,
});

export const RANKING_ROUTERS = {
  mes: '2026-11',
  mes_pedido: '2026-11',
  tema: 'catalog',
  tipo: 'si',
  total: 100,
  aproximado: true,
  desde_cache: false,
  consultado_at: '2026-12-10T14:01:00Z',
  filas: [
    fila(1, 'Extensor Demo WA850RE', 2200, {
      tendencia: 'sube',
      crecimiento_unidades: 0.12,
    }),
    fila(2, 'Extensor Demo RE200', 1900, { tendencia: 'baja', crecimiento_unidades: -0.04 }),
    fila(3, 'Mesh Demo Deco M4 (2 unidades)', 1500, { tendencia: null, crecimiento_unidades: null, full: false }),
    fila(4, 'Router Demo AX3000 con nombre bastante largo para la celda de la tabla', 980),
  ],
};
