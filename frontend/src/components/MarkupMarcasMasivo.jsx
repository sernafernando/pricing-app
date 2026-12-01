import { useState } from 'react';
import api from '../services/api';
import ModalTesla, { ModalFooterButtons } from './ModalTesla';
import { formatoPorcentaje } from './claveMarca';
import styles from './SetupMarkups.module.css';

// Setup Markups > Markups por marca, multiple selection: one Markup Gremio % for every selected brand in one save
// (POST /markups-tienda/brands/markup-masivo; same permission and audit as the per-brand edit).
// `seleccion` is a Map claveMarca(brand) -> brand, kept by the parent so it survives search changes.

const plural = (n) => `${n} marca${n === 1 ? '' : 's'}`;

export default function MarkupMarcasMasivo({ seleccion, visibles, onSeleccionar, onLimpiar, onAplicado, showToast }) {
  const [porcentaje, setPorcentaje] = useState('');
  const [cargandoTodas, setCargandoTodas] = useState(false);
  const [confirmando, setConfirmando] = useState(null);
  const [guardando, setGuardando] = useState(false);
  const cantidad = seleccion.size;

  const seleccionarTodas = async () => {
    setCargandoTodas(true);
    try {
      const response = await api.get('/markups-tienda/brands');
      onSeleccionar(response.data);
    } catch (error) {
      console.error('Error cargando marcas:', error);
      showToast('Error al cargar marcas', 'error');
    } finally {
      setCargandoTodas(false);
    }
  };

  const pedirConfirmacion = () => {
    const valor = parseFloat(String(porcentaje).replace(',', '.'));
    if (Number.isNaN(valor)) {
      showToast('Ingresá un markup válido', 'error');
      return;
    }
    setConfirmando(valor);
  };

  const aplicar = async () => {
    setGuardando(true);
    try {
      const marcas = [...seleccion.values()].map(({ comp_id, brand_id, brand_desc }) => ({
        comp_id,
        brand_id,
        brand_desc,
      }));
      await api.post('/markups-tienda/brands/markup-masivo', { marcas, markup_porcentaje: confirmando });
      showToast(`Markup ${formatoPorcentaje(confirmando)} guardado en ${plural(marcas.length)}`, 'success');
      setConfirmando(null);
      setPorcentaje('');
      onAplicado();
    } catch (error) {
      console.error('Error guardando markup masivo:', error);
      showToast(error.response?.data?.detail || 'Error al guardar markup', 'error');
    } finally {
      setGuardando(false);
    }
  };

  return (
    <div className={styles.bulkBar} role="group" aria-label="Selección múltiple de marcas">
      <span className={styles.bulkCount}>
        {cantidad === 0 ? 'Ninguna marca seleccionada' : `${plural(cantidad)} seleccionada${cantidad === 1 ? '' : 's'}`}
      </span>
      <button
        type="button"
        className="btn-tesla ghost sm"
        onClick={() => onSeleccionar(visibles)}
        disabled={visibles.length === 0}
      >
        Seleccionar filtradas ({visibles.length})
      </button>
      <button type="button" className="btn-tesla ghost sm" onClick={seleccionarTodas} disabled={cargandoTodas}>
        Seleccionar todas
      </button>
      <button type="button" className="btn-tesla ghost sm" onClick={onLimpiar} disabled={cantidad === 0}>
        Limpiar selección
      </button>
      <div className={styles.bulkApply}>
        <input
          type="text"
          inputMode="decimal"
          className={styles.bulkInput}
          value={porcentaje}
          onChange={(e) => setPorcentaje(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && cantidad > 0) pedirConfirmacion();
          }}
          placeholder="0.0"
          aria-label="Markup Gremio % para las marcas seleccionadas"
          disabled={cantidad === 0}
        />
        <span className={styles.percentSign}>%</span>
        <button
          type="button"
          className="btn-tesla outline-subtle-primary sm"
          onClick={pedirConfirmacion}
          disabled={cantidad === 0 || porcentaje.trim() === ''}
        >
          Aplicar a {plural(cantidad)}
        </button>
      </div>

      {confirmando !== null && (
        <ModalTesla
          isOpen={true}
          onClose={() => setConfirmando(null)}
          closeOnOverlay={false}
          title="Confirmar markup por marca"
          size="sm"
          footer={
            <ModalFooterButtons
              onCancel={() => setConfirmando(null)}
              onConfirm={aplicar}
              confirmText="Confirmar"
              confirmLoading={guardando}
            />
          }
        >
          <p className={styles.bulkConfirm}>
            ¿Poner Markup Gremio {formatoPorcentaje(confirmando)} a {plural(cantidad)}?
          </p>
        </ModalTesla>
      )}
    </div>
  );
}
