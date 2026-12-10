/**
 * What `GET /api/nubimetrics/mercado` answers for "hex s" + MIKROTIK (from Nubimetrics' answer captured on 09/12,
 * backend tests/fixtures/nubimetrics; seller aliases are Nubimetrics' own pseudonyms) and what
 * `GET /api/nubimetrics/estado` answers. Shared by the unit and visual tests.
 */
const pub = (titulo, vendedor, unidades, precio, modelo, gtin, catalogo) => ({
  titulo,
  unidades,
  unidades_por_dia: Math.round((unidades / 38) * 100) / 100,
  unidades_acumuladas: null,
  precio,
  vendedor,
  catalogo,
  full: false,
  envio_gratis: true,
  marca: 'MIKROTIK',
  modelo,
  sku: null,
  gtin,
  categoria: 'Routers',
  categoria_path: null,
  creada: null,
});

export const MERCADO_HEX_S = {
  desde: '2026-11-01',
  hasta: '2026-12-08',
  dias: 38,
  total_publicaciones: 98,
  publicaciones: [
    pub('Mikrotik Router Hex S (2025) E60iugs 1p', 'GNU.ALQUITRAN.INFELIZ', 27, 134000, 'E60IUGSHEXS2025', '4752224009753', false),
    pub('Router Mikrotik Rb5009ug+s+in 7 Gbe 1 Puerto 10g Sfp+', 'GORRION.COBRE.INCONCEBIBLE', 24, 431188.02, 'RB5009UGSIN', '4752224007148', true),
    pub('Router Mikrotik Hex S 5 Puertos Gigabit 1 Sfp Con Poe', 'EPERLANO.MAGENTA.FATIGOSO', 22, 127750, 'E60IUGSHEXS2025', null, true),
    pub('Router Mikrotik Hex S 5 Puertos Gigabit 1 Sfp 2.5g Con Poe', 'SECRETARIO.JADE.RADICAL', 21, 146800, 'E60IUGSHEXS2025', '0691044647308', true),
    pub('Router Mikrotik Hex S 5 Puertos Gigabit Sfp', 'EPERLANO.MAGENTA.FATIGOSO', 18, 130140.69, 'E60IUGSHEXS2025', null, false),
  ],
  modelos: [
    {
      modelo: 'E60IUGSHEXS2025',
      publicaciones: 4,
      vendedores: 3,
      unidades: 88,
      unidades_por_dia: 2.32,
      precio_min: 127750,
      precio_max: 146800,
      precio_mediana: 132070.35,
      gtins: ['0691044647308', '4752224009753'],
      // Demo: one of our products (same EAN or model as its ficha); the backend reads it live.
      nuestro: { item_id: 455, codigo: '691044647308', descripcion: 'ROUTER MIKROTIK HEX S' },
    },
    {
      modelo: 'RB5009UGSIN',
      publicaciones: 1,
      vendedores: 1,
      unidades: 24,
      unidades_por_dia: 0.63,
      precio_min: 431188.02,
      precio_max: 431188.02,
      precio_mediana: 431188.02,
      gtins: ['4752224007148'],
      nuestro: null,
    },
  ],
  obtenido_en: '2026-12-09T15:00:00Z',
  aproximado: true,
};

const dia = (fecha, llamadas, fallidas = 0) => ({ fecha, llamadas, fallidas });

export const ESTADO_PRENDIDO = {
  activo: true,
  motivo_apagado: null,
  configurado: true,
  llamadas_por_dia: 100,
  llamadas_por_hora: 15,
  consultas_por_usuario_hora: 10,
  limite_aprendido: null,
  usadas_hoy: 9,
  usadas_esta_hora: 3,
  uso: [
    dia('2026-12-09', 9),
    dia('2026-12-08', 21, 1),
    dia('2026-12-07', 0),
    dia('2026-12-06', 4),
    dia('2026-12-05', 12),
    dia('2026-12-04', 0),
    dia('2026-12-03', 0),
  ],
};

export const ESTADO_APAGADO = {
  ...ESTADO_PRENDIDO,
  activo: false,
  motivo_apagado: 'Nubimetrics limitó las consultas: Rate limit exceeded: 60/hour. Retry after 120s.',
  llamadas_por_hora: 15,
  limite_aprendido: '60/hour',
};
