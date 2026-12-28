import { useEffect, useState } from 'react';
import { Save } from 'lucide-react';
import api from '../services/api';
import styles from './TabEtiquetasML.module.css';

const CAMPOS = [
  { key: 'chico_max_volumen_cm3', label: 'Chico: volumen máximo (cm³)' },
  { key: 'chico_max_peso_kg', label: 'Chico: peso máximo (kg)' },
  { key: 'mediano_max_volumen_cm3', label: 'Mediano: volumen máximo (cm³)' },
  { key: 'mediano_max_peso_kg', label: 'Mediano: peso máximo (kg)' },
  { key: 'grande_lado_cm', label: 'Grande si algún lado supera (cm)' },
];

// Config Operaciones → Tamaños de bulto: the cutoffs of the Preparación → Etiquetas ML tab, its auto-load switch and the
// days the copy of each printed label is kept.
export default function TabTamanosBulto() {
  const [valores, setValores] = useState(null);
  const [guardando, setGuardando] = useState(false);
  const [mensaje, setMensaje] = useState(null);

  useEffect(() => {
    api
      .get('/config-operaciones/tamanos-bulto')
      .then(({ data }) => setValores(data))
      .catch((err) => setMensaje({ tipo: 'error', texto: err.response?.data?.detail || 'No se pudo cargar' }));
  }, []);

  const guardar = async (e) => {
    e.preventDefault();
    setGuardando(true);
    setMensaje(null);
    try {
      const body = { auto_cargar: valores.auto_cargar, dias_copia: Number(valores.dias_copia) };
      CAMPOS.forEach(({ key }) => {
        body[key] = Number(valores[key]);
      });
      const { data } = await api.put('/config-operaciones/tamanos-bulto', body);
      setValores(data);
      setMensaje({ tipo: 'ok', texto: 'Guardado' });
    } catch (err) {
      const detalle = err.response?.data?.detail;
      const texto = Array.isArray(detalle) ? detalle.map((d) => d.msg).join('. ') : detalle || 'No se pudo guardar';
      setMensaje({ tipo: 'error', texto });
    } finally {
      setGuardando(false);
    }
  };

  if (!valores) {
    return mensaje ? <div className={`${styles.mensaje} ${styles.error}`}>{mensaje.texto}</div> : null;
  }

  return (
    <form className={styles.container} onSubmit={guardar}>
      <p className={styles.vacio}>
        Un envío es chico si entra en los dos cortes de chico, mediano si entra en los de mediano, y grande si no. Si
        algún lado de un producto supera el corte de grande, el envío es grande igual.
      </p>
      {CAMPOS.map(({ key, label }) => (
        <label key={key} className={styles.check}>
          <span>{label}</span>
          <input
            type="number"
            min="0"
            step="any"
            required
            className={styles.select}
            value={valores[key]}
            onChange={(e) => setValores({ ...valores, [key]: e.target.value })}
          />
        </label>
      ))}
      <label className={styles.check}>
        <input
          type="checkbox"
          checked={valores.auto_cargar}
          onChange={(e) => setValores({ ...valores, auto_cargar: e.target.checked })}
        />
        Al imprimir, cargar automáticamente (Flex en Envíos Flex, Colecta en un lote de colecta)
      </label>
      <label className={styles.check}>
        <span>Días que se guarda la copia de cada etiqueta impresa</span>
        <input
          type="number"
          min="1"
          max="365"
          step="1"
          required
          className={styles.select}
          value={valores.dias_copia ?? ''}
          onChange={(e) => setValores({ ...valores, dias_copia: e.target.value })}
        />
      </label>
      {mensaje && (
        <div className={`${styles.mensaje} ${styles[mensaje.tipo]}`} role="status">
          {mensaje.texto}
        </div>
      )}
      <div>
        <button type="submit" className={styles.botonPrimario} disabled={guardando}>
          <Save size={14} /> Guardar
        </button>
      </div>
    </form>
  );
}
