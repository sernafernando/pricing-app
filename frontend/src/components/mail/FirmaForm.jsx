import { useEffect, useState } from 'react';
import { RefreshCw, Save } from 'lucide-react';
import api from '../../services/api';
import EditorFirma from './EditorFirma';
import { errorApi } from './errorApi';
import styles from './Firma.module.css';

const HTTPS = /^https:\/\/[^\s"'<>]+$/;

/**
 * One signature, loaded from and saved to `url` (mine: /mail/firmas/mia; an admin's: /mail/firmas/usuarios/{id} or
 * /mail/firmas/buzones/{id}). The title and the optional phone (S8) refill the text from the template together with
 * `datos` (S9); the text is then edited freely. The server sanitizes what is saved.
 *
 * @param {object} props
 * @param {string} props.url
 * @param {{nombre: string, email: ?string}} props.datos Who the signature is for: the template's name and mail.
 * @param {() => void} [props.onGuardada]
 */
export default function FirmaForm({ url, datos, onGuardada }) {
  const [firma, setFirma] = useState(null); // {logo_url, contenido}
  const [cargo, setCargo] = useState('');
  const [telefono, setTelefono] = useState('');
  const [version, setVersion] = useState(0); // remounts the editor when its text is replaced
  const [ocupado, setOcupado] = useState(false);
  const [mensaje, setMensaje] = useState(null);

  useEffect(() => {
    let vigente = true;
    api
      .get(url)
      .then(({ data }) => {
        if (!vigente) return;
        setFirma({ logo_url: data.logo_url, contenido: data.contenido });
        setCargo(data.cargo || '');
        setTelefono(data.telefono || '');
      })
      .catch((err) => vigente && setMensaje({ tipo: 'error', texto: errorApi(err, 'No se pudo cargar la firma') }));
    return () => {
      vigente = false;
    };
  }, [url]);

  const correr = async (accion, siFalla) => {
    setOcupado(true);
    setMensaje(null);
    try {
      await accion();
    } catch (err) {
      setMensaje({ tipo: 'error', texto: errorApi(err, siFalla) });
    } finally {
      setOcupado(false);
    }
  };

  const rellenar = () =>
    correr(async () => {
      const { data } = await api.post('/mail/firmas/plantilla', {
        nombre: datos.nombre || '',
        email: datos.email || '',
        cargo: cargo.trim(),
        telefono: telefono.trim(),
      });
      setFirma({ logo_url: data.logo_url, contenido: data.contenido });
      setVersion((v) => v + 1);
    }, 'No se pudo armar la firma con los datos');

  const guardar = () => {
    const logo = (firma.logo_url || '').trim();
    if (logo && !HTTPS.test(logo)) {
      setMensaje({ tipo: 'error', texto: 'El logo tiene que ser una dirección https' });
      return;
    }
    correr(async () => {
      await api.put(url, {
        logo_url: logo || null,
        contenido: firma.contenido,
        cargo: cargo.trim() || null,
        telefono: telefono.trim() || null,
      });
      setMensaje({ tipo: 'ok', texto: 'Firma guardada' });
      onGuardada?.();
    }, 'No se pudo guardar la firma');
  };

  if (!firma) {
    return mensaje?.tipo === 'error' ? (
      <div role="alert" className={styles.error}>
        {mensaje.texto}
      </div>
    ) : (
      <div className={styles.cargando}>Cargando firma...</div>
    );
  }

  return (
    <div className={styles.form}>
      <div className={styles.campos}>
        <label className={styles.campo}>
          <span className={styles.etiqueta}>Cargo</span>
          <input aria-label="Cargo" className={styles.input} value={cargo} onChange={(e) => setCargo(e.target.value)} />
        </label>
        <label className={styles.campo}>
          <span className={styles.etiqueta}>Teléfono (opcional)</span>
          <input
            aria-label="Teléfono (opcional)"
            className={styles.input}
            value={telefono}
            onChange={(e) => setTelefono(e.target.value)}
          />
        </label>
        <button type="button" className={styles.botonFantasma} disabled={ocupado} onClick={rellenar}>
          <RefreshCw size={14} aria-hidden="true" /> Rellenar con los datos
        </button>
      </div>
      <label className={styles.campo}>
        <span className={styles.etiqueta}>Logo (https)</span>
        <input
          aria-label="Logo (https)"
          className={styles.input}
          placeholder="https://"
          value={firma.logo_url || ''}
          onChange={(e) => setFirma({ ...firma, logo_url: e.target.value })}
        />
      </label>
      <EditorFirma key={version} valor={firma} onTexto={(contenido) => setFirma((f) => ({ ...f, contenido }))} />
      <div className={styles.pie}>
        <button type="button" className={styles.botonPrimario} disabled={ocupado} onClick={guardar}>
          <Save size={14} aria-hidden="true" /> Guardar firma
        </button>
        {mensaje?.tipo === 'error' && (
          <span role="alert" className={styles.error}>
            {mensaje.texto}
          </span>
        )}
        {mensaje?.tipo === 'ok' && (
          <span role="status" className={styles.estado}>
            {mensaje.texto}
          </span>
        )}
      </div>
    </div>
  );
}
