import { useState } from 'react';
import { vinculacionesTNAPI } from '../../services/vinculacionesTNAPI';
import AccionDialog from './AccionDialog';
import VinculosTabla from './VinculosTabla';
import { candidatosDe, itemTexto } from './vinculacionesFormat';

const api = vinculacionesTNAPI;
const subtitulo = (fila) => `${fila.producto_nombre ?? `Producto ${fila.tn_product_id}`} · variante ${fila.tn_variant_id}`;

/**
 * Dudas: GBP's link disagrees with the EAN/SKU, is ambiguous, or disagrees with a manual correction. With
 * `tn.vinculaciones.corregir`: "Confirmar GBP" (optional reason), "Cambiar a…" and "No vincular" (reason required).
 */
export default function DudasTab({ version, puedeCorregir, onHecho }) {
  const [accion, setAccion] = useState(null);

  const confirmar = (fila) =>
    setAccion({
      titulo: 'Confirmar el vínculo de GBP',
      subtitulo: subtitulo(fila),
      texto: `La variante queda vinculada a ${itemTexto(fila.gbp_item)} y pasa a Vinculados OK.`,
      boton: 'Confirmar',
      motivoRequerido: false,
      ejecutar: async ({ motivo }) => {
        await api.confirmarGbp(fila.tn_variant_id, motivo);
        return 'Vínculo confirmado.';
      },
    });

  const cambiar = (fila) =>
    setAccion({
      titulo: 'Cambiar el ítem vinculado',
      subtitulo: subtitulo(fila),
      texto: 'Elegí el ítem correcto. Los valores de hoy de Tienda Nube quedan como punto de partida: no se envía nada al cambiar.',
      boton: 'Cambiar',
      conItem: true,
      candidatos: candidatosDe([fila]),
      ejecutar: async ({ motivo, itemId }) => {
        await api.cambiar(fila.tn_variant_id, itemId, motivo);
        return 'Vínculo cambiado.';
      },
    });

  const noVincular = (fila) =>
    setAccion({
      titulo: 'No vincular esta variante',
      subtitulo: subtitulo(fila),
      texto: 'La variante queda sin ítem: Pricing no le envía nada a Tienda Nube y sale del piloto.',
      boton: 'No vincular',
      peligro: true,
      ejecutar: async ({ motivo }) => {
        await api.noVincular(fila.tn_variant_id, motivo);
        return 'Variante marcada No vincular.';
      },
    });

  const renderAcciones = puedeCorregir
    ? (fila) => (
        <>
          {fila.gbp_item && (
            <button
              type="button"
              className="btn-tesla outline sm"
              aria-label={`Confirmar GBP en la variante ${fila.tn_variant_id}`}
              onClick={() => confirmar(fila)}
            >
              Confirmar GBP
            </button>
          )}
          <button
            type="button"
            className="btn-tesla outline sm"
            aria-label={`Cambiar a… en la variante ${fila.tn_variant_id}`}
            onClick={() => cambiar(fila)}
          >
            Cambiar a…
          </button>
          <button
            type="button"
            className="btn-tesla ghost sm"
            aria-label={`No vincular la variante ${fila.tn_variant_id}`}
            onClick={() => noVincular(fila)}
          >
            No vincular
          </button>
        </>
      )
    : undefined;

  return (
    <>
      <VinculosTabla estado="duda" ariaLabel="Dudas" version={version} renderAcciones={renderAcciones} />
      {accion && (
        <AccionDialog
          accion={accion}
          onClose={() => setAccion(null)}
          onHecho={(mensaje) => {
            setAccion(null);
            onHecho(mensaje);
          }}
        />
      )}
    </>
  );
}
