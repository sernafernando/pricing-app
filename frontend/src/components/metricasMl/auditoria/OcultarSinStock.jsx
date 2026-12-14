import { SwitchChip } from '../../kit';

/** "Ocultar sin stock" (metricas-auditoria S6: "Falta un filtro para ocultar lo que no tiene stock"): an on/off chip;
 * the audit sends it to the server (`ocultar_sin_stock`), which filters every row, total and KPI by it. */
export default function OcultarSinStock({ value, onChange }) {
  return <SwitchChip label="Ocultar sin stock" checked={Boolean(value)} onChange={onChange} />;
}
