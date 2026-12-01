import { useEffect, useState } from 'react';
import { Coins, ShieldCheck } from 'lucide-react';
import api from '../services/api';
import styles from './SetupMarkups.module.css';
import { CLAVE_PISO, CLAVE_PISO_ACTIVO, CLAVE_REDONDEO, REDONDEOS, REDONDEO_DEFAULT } from './webTransfAjustesClaves';

// Setup Markups > Configuración Global: rounding step and minimum margin of the Web Transferencia price.
// Stored in `tienda_config` (keys in webTransfAjustesClaves.js); saving either one makes the backend recompute every web price that follows
// Clásica. Missing keys = the behaviour before these settings existed: $10 rounding, no floor.
const etiquetaRedondeo = (paso) => `A $${paso.toLocaleString('es-AR')}`;

const leer = async (clave) => {
  const response = await api.get(`/markups-tienda/config/${clave}`);
  return Number(response.data?.valor ?? 0);
};

export default function WebTransfAjustes({ showToast }) {
  const [redondeo, setRedondeo] = useState(REDONDEO_DEFAULT);
  const [pisoActivo, setPisoActivo] = useState(false);
  const [piso, setPiso] = useState('0');
  const [guardando, setGuardando] = useState(false);

  useEffect(() => {
    let vivo = true;
    // Each setting on its own: one that fails to load keeps its default ($10 rounding, floor off), not the others.
    Promise.allSettled([leer(CLAVE_REDONDEO), leer(CLAVE_PISO_ACTIVO), leer(CLAVE_PISO)]).then((resultados) => {
      if (!vivo) return;
      const [r, activo, p] = resultados.map((res) => (res.status === 'fulfilled' ? res.value : null));
      if (r !== null) setRedondeo(REDONDEOS.includes(r) ? r : REDONDEO_DEFAULT);
      if (activo !== null && p !== null) {
        setPisoActivo(activo === 1);
        setPiso(String(p));
      }
      const fallidos = resultados.filter((res) => res.status === 'rejected');
      if (fallidos.length) {
        fallidos.forEach((res) => console.error('Error cargando ajuste Web Transf.:', res.reason));
        showToast('No se pudo leer un ajuste Web Transf.: se muestra el valor por defecto', 'error');
      }
    });
    return () => {
      vivo = false;
    };
    // Loads once on mount; showToast is the parent's stable notifier.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const guardar = async (clave, valor, mensaje) => {
    setGuardando(true);
    try {
      await api.put(`/markups-tienda/config/${clave}`, { valor });
      showToast(mensaje, 'success');
      return true;
    } catch (error) {
      console.error('Error guardando ajuste Web Transf.:', error);
      showToast(error.response?.data?.detail || 'Error al guardar', 'error');
      return false;
    } finally {
      setGuardando(false);
    }
  };

  const cambiarRedondeo = async (e) => {
    const nuevo = Number(e.target.value);
    const anterior = redondeo;
    setRedondeo(nuevo);
    const ok = await guardar(CLAVE_REDONDEO, nuevo, 'Redondeo guardado: se recalculan los precios Web Transf.');
    if (!ok) setRedondeo(anterior);
  };

  const cambiarPisoActivo = async (e) => {
    const activo = e.target.checked;
    setPisoActivo(activo);
    const ok = await guardar(
      CLAVE_PISO_ACTIVO,
      activo ? 1 : 0,
      activo ? 'Piso activado: se recalculan los precios Web Transf.' : 'Piso desactivado'
    );
    if (!ok) setPisoActivo(!activo);
  };

  const guardarPiso = async () => {
    const valor = parseFloat(String(piso).replace(',', '.'));
    if (Number.isNaN(valor)) {
      showToast('Ingresá un valor válido', 'error');
      return;
    }
    await guardar(CLAVE_PISO, valor, 'Piso guardado: se recalculan los precios Web Transf.');
  };

  return (
    <>
      <div className={styles.configRow}>
        <div className={styles.configLabel}>
          <span className={styles.configIcon}>
            <Coins size={22} aria-hidden="true" />
          </span>
          <div>
            <strong>Redondeo Web Transf.</strong>
            <small>A cuánto se redondea el precio Web Transferencia al calcularlo</small>
          </div>
        </div>
        <div className={styles.configValue}>
          <select
            className={styles.configSelect}
            value={redondeo}
            onChange={cambiarRedondeo}
            disabled={guardando}
            aria-label="Redondeo Web Transf."
          >
            {REDONDEOS.map((paso) => (
              <option key={paso} value={paso}>
                {etiquetaRedondeo(paso)}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className={styles.configRow}>
        <div className={styles.configLabel}>
          <span className={styles.configIcon}>
            <ShieldCheck size={22} aria-hidden="true" />
          </span>
          <div>
            <strong>Piso Web Transf. %</strong>
            <small>Ganancia mínima del precio Web Transferencia, aunque Clásica + adicional dé menos</small>
          </div>
        </div>
        <div className={styles.configValue}>
          <label className={styles.checkbox}>
            <input
              type="checkbox"
              checked={pisoActivo}
              onChange={cambiarPisoActivo}
              disabled={guardando}
              aria-label="Activar piso Web Transf."
            />
            <span>Activo</span>
          </label>
          <input
            type="text"
            inputMode="decimal"
            className={styles.configInput}
            value={piso}
            onChange={(e) => setPiso(e.target.value)}
            onBlur={guardarPiso}
            onKeyDown={(e) => {
              if (e.key === 'Enter') e.currentTarget.blur();
            }}
            disabled={!pisoActivo || guardando}
            aria-label="Piso Web Transf. %"
          />
          <span className={styles.percentSign}>%</span>
        </div>
      </div>
    </>
  );
}
