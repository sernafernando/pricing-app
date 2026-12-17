import { useState } from 'react';
import { vinculacionesTNAPI } from '../../services/vinculacionesTNAPI';
import AccionDialog from './AccionDialog';
import VinculosTabla from './VinculosTabla';
import styles from './VinculacionesTN.module.css';

/**
 * Vinculados OK: read only, with each row's source and history. The filter shows the "No vincular" rows instead.
 * With `tn.vinculaciones.corregir`, "Marcar duda" (reason required) sends an OK row back to Dudas.
 */
export default function VinculadosOkTab({ version, puedeCorregir, onHecho }) {
  const [estado, setEstado] = useState('ok');
  const [accion, setAccion] = useState(null);

  const marcarDuda = (fila) =>
    setAccion({
      titulo: 'Marcar duda',
      subtitulo: `${fila.producto_nombre ?? `Producto ${fila.tn_product_id}`} · variante ${fila.tn_variant_id}`,
      texto: 'La variante vuelve a Dudas hasta que alguien la corrija.',
      boton: 'Marcar duda',
      ejecutar: async ({ motivo }) => {
        await vinculacionesTNAPI.marcarDuda(fila.tn_variant_id, motivo);
        return 'Variante enviada a Dudas.';
      },
    });

  return (
    <>
      <VinculosTabla
        key={estado}
        estado={estado}
        ariaLabel={estado === 'ok' ? 'Vinculados OK' : 'No vincular'}
        version={version}
        filtros={
          <label className={styles.campoFiltro}>
            <span className={styles.label}>Mostrar</span>
            <select className={styles.select} aria-label="Mostrar" value={estado} onChange={(e) => setEstado(e.target.value)}>
              <option value="ok">Vinculados OK</option>
              <option value="no_vincular">Marcadas No vincular</option>
            </select>
          </label>
        }
        renderAcciones={
          puedeCorregir && estado === 'ok'
            ? (fila) => (
                <button
                  type="button"
                  className="btn-tesla outline sm"
                  aria-label={`Marcar duda en la variante ${fila.tn_variant_id}`}
                  onClick={() => marcarDuda(fila)}
                >
                  Marcar duda
                </button>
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
