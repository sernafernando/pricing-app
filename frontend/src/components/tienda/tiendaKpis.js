/**
 * Tienda's indicators (`GET /stats-dinamicos`) and the quick filter each one applies: one definition for the old
 * view's StatCards and the new view's KPI strip (tienda-a-pubml S10), so both show the same numbers and filter the
 * same way. Each card is StatCard's props plus `id` and `titulo` (its name without the emoji, for the strip).
 *
 * @param {object|null} stats The page's stats.
 * @param {{ limpiar: () => void, aplicar: (filtros: object) => void }} acciones Clear every filter / apply a stat's.
 */
export function kpisTienda(stats, { limpiar, aplicar }) {
  const n = (valor) => valor?.toLocaleString('es-AR') || 0;
  return [
    {
      id: 'total',
      titulo: 'Total productos',
      label: '📦 Total Productos',
      value: n(stats?.total_productos),
      onClick: limpiar,
    },
    {
      id: 'stock_precio',
      titulo: 'Stock & Precio',
      label: '📊 Stock & Precio',
      subItems: [
        { label: 'Con Stock:', value: n(stats?.con_stock), color: 'green', onClick: () => aplicar({ stock: 'con_stock' }) },
        { label: 'Con Precio:', value: n(stats?.con_precio), color: 'blue', onClick: () => aplicar({ precio: 'con_precio' }) },
        {
          label: 'Stock sin $:',
          value: n(stats?.con_stock_sin_precio),
          color: 'red',
          onClick: () => aplicar({ stock: 'con_stock', precio: 'sin_precio' }),
        },
      ],
    },
    {
      id: 'nuevos',
      titulo: 'Nuevos (7 días)',
      label: '✨ Nuevos (7 días)',
      subItems: [
        { label: 'Total:', value: n(stats?.nuevos_ultimos_7_dias), color: 'blue', onClick: () => aplicar({ nuevos: 'ultimos_7_dias' }) },
        {
          label: 'Sin Precio:',
          value: n(stats?.nuevos_sin_precio),
          color: 'red',
          onClick: () => aplicar({ nuevos: 'ultimos_7_dias', precio: 'sin_precio' }),
        },
      ],
    },
    {
      id: 'sin_mla',
      titulo: 'Sin MLA',
      label: 'Sin MLA',
      subItems: [
        { label: 'Total:', value: n(stats?.sin_mla_no_banlist), color: 'orange', onClick: () => aplicar({ mla: 'sin_mla' }) },
        {
          label: 'Con Stock:',
          value: n(stats?.sin_mla_con_stock),
          color: 'green',
          onClick: () => aplicar({ mla: 'sin_mla', stock: 'con_stock' }),
        },
        {
          label: 'Sin Stock:',
          value: n(stats?.sin_mla_sin_stock),
          color: 'blue',
          onClick: () => aplicar({ mla: 'sin_mla', stock: 'sin_stock' }),
        },
        {
          label: 'Nuevos:',
          value: n(stats?.sin_mla_nuevos),
          color: 'blue',
          onClick: () => aplicar({ mla: 'sin_mla', nuevos: 'ultimos_7_dias' }),
        },
      ],
    },
    {
      id: 'oferta_sin_rebate',
      titulo: 'Oferta sin Rebate',
      label: '💎 Oferta sin Rebate',
      value: n(stats?.mejor_oferta_sin_rebate),
      color: 'purple',
      onClick: () => aplicar({ oferta: 'con_oferta', rebate: 'sin_rebate' }),
    },
    {
      id: 'markup_negativo',
      titulo: 'Markup negativo',
      label: '📉 Markup Negativo',
      // These four read the raw number (no thousands separator), as the card always did.
      subItems: [
        { label: 'Clásica:', value: stats?.markup_negativo_clasica || 0, color: 'red', onClick: () => aplicar({ markupClasica: 'negativo' }) },
        { label: 'Rebate:', value: stats?.markup_negativo_rebate || 0, color: 'red', onClick: () => aplicar({ markupRebate: 'negativo' }) },
        { label: 'Oferta:', value: stats?.markup_negativo_oferta || 0, color: 'red', onClick: () => aplicar({ markupOferta: 'negativo' }) },
        { label: 'Web:', value: stats?.markup_negativo_web || 0, color: 'red', onClick: () => aplicar({ markupWebTransf: 'negativo' }) },
      ],
    },
  ];
}
