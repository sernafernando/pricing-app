import { useState } from 'react';
import { vinculacionesTNAPI } from '../../services/vinculacionesTNAPI';
import AccionDialog from './AccionDialog';
import VinculosTabla from './VinculosTabla';
import { candidatosDe } from './vinculacionesFormat';

const api = vinculacionesTNAPI;
const TEXTO_VINCULAR =
  'Elegí el ítem. Los valores de hoy de Tienda Nube quedan como punto de partida: no se envía nada al vincular.';

/**
 * Sin vincular: active TN variants GBP does not link, grouped by TN product. With `tn.vinculaciones.corregir`:
 * "Vincular a…" and "No vincular" per variant, and "Vincular todas las variantes al mismo ítem" per product.
 */
export default function SinVincularTab({ version, puedeCorregir, onHecho }) {
  const [accion, setAccion] = useState(null);

  const vincular = (fila) =>
    setAccion({
      titulo: 'Vincular la variante',
      subtitulo: `${fila.producto_nombre ?? `Producto ${fila.tn_product_id}`} · variante ${fila.tn_variant_id}`,
      texto: TEXTO_VINCULAR,
      boton: 'Vincular',
      conItem: true,
      candidatos: candidatosDe([fila]),
      ejecutar: async ({ motivo, itemId }) => {
        await api.cambiar(fila.tn_variant_id, itemId, motivo);
        return 'Variante vinculada.';
      },
    });

  const vincularProducto = (grupo) =>
    setAccion({
      titulo: 'Vincular todas las variantes al mismo ítem',
      subtitulo: `${grupo.nombre} · producto ${grupo.tnProductId}`,
      texto: `Todas las variantes activas de este producto en Tienda Nube quedan vinculadas al mismo ítem. ${TEXTO_VINCULAR}`,
      boton: 'Vincular',
      conItem: true,
      candidatos: candidatosDe(grupo.filas),
      ejecutar: async ({ motivo, itemId }) => {
        await api.vincularProducto(grupo.tnProductId, itemId, motivo);
        return 'Variantes vinculadas.';
      },
    });

  const noVincular = (fila) =>
    setAccion({
      titulo: 'No vincular esta variante',
      subtitulo: `${fila.producto_nombre ?? `Producto ${fila.tn_product_id}`} · variante ${fila.tn_variant_id}`,
      texto: 'La variante queda sin ítem: Pricing no le envía nada a Tienda Nube.',
      boton: 'No vincular',
      peligro: true,
      ejecutar: async ({ motivo }) => {
        await api.noVincular(fila.tn_variant_id, motivo);
        return 'Variante marcada No vincular.';
      },
    });

  return (
    <>
      <VinculosTabla
        estado="sin_vincular"
        ariaLabel="Sin vincular"
        version={version}
        renderGrupo={(grupo) =>
          puedeCorregir ? (
            <button
              type="button"
              className="btn-tesla outline sm"
              aria-label={`Vincular todas las variantes de ${grupo.nombre} al mismo ítem`}
              onClick={() => vincularProducto(grupo)}
            >
              Vincular todas al mismo ítem
            </button>
          ) : null
        }
        renderAcciones={
          puedeCorregir
            ? (fila) => (
                <>
                  <button
                    type="button"
                    className="btn-tesla outline sm"
                    aria-label={`Vincular a… la variante ${fila.tn_variant_id}`}
                    onClick={() => vincular(fila)}
                  >
                    Vincular a…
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
            : undefined
        }
      />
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
