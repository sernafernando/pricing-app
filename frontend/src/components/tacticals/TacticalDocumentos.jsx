/**
 * TacticalDocumentos — the Documentos field of a tactical's Cobranza box, on every medium (owner 2026-11-25, L46: "en
 * la parte de cobranza de sell in, hay que agregar la opción de poder subir la NC ya sea en imagen o pdf ...
 * Directamente en todos los modos un campo para subir documentos y listo"). Subir documentos takes one or more images
 * (JPG, PNG, WebP) or PDFs; each listed document opens (Ver), downloads (Descargar) or goes (Eliminar, confirmed in
 * its own row: «¿Eliminar?» Sí / No, never a browser dialog). The documents
 * belong to the tactical: they upload right away, before or after Guardar, and stay when the collection is undone.
 * The server tells the type by content and refuses the whole upload naming the file; that message shows here.
 */
import { useEffect, useRef, useState } from 'react';
import { Download, Eye, FileText, Image as ImageIcon, Loader2, Paperclip, Trash2 } from 'lucide-react';
import { tacticalsAPI } from '../../services/tacticalsAPI';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import { ACEPTA_DOCUMENTOS, formatTamano, problemaDeDocumentos } from './tacticalDocumentos';
import dialogos from './tacticalDialogos.module.css';
import styles from './TacticalDocumentos.module.css';

export default function TacticalDocumentos({ tacticalId }) {
  const [documentos, setDocumentos] = useState(null);
  const [error, setError] = useState(null);
  const [subiendo, setSubiendo] = useState(false);
  const [borrando, setBorrando] = useState(null);
  // The document whose row asks «¿Eliminar?», or null.
  const [confirmando, setConfirmando] = useState(null);
  const input = useRef(null);

  useEffect(() => {
    let activo = true;
    tacticalsAPI
      .adjuntos(tacticalId)
      .then(({ data }) => activo && setDocumentos(data))
      .catch((err) => {
        if (!activo) return;
        setDocumentos([]);
        setError(apiErrorMessage(err, 'No se pudieron cargar los documentos.'));
      });
    return () => {
      activo = false;
    };
  }, [tacticalId]);

  const subir = async (e) => {
    const archivos = Array.from(e.target.files ?? []);
    e.target.value = '';
    if (archivos.length === 0) return;
    const problema = problemaDeDocumentos(archivos);
    if (problema) {
      setError(problema);
      return;
    }
    setSubiendo(true);
    setError(null);
    try {
      const { data } = await tacticalsAPI.subirAdjuntos(tacticalId, archivos);
      setDocumentos((actuales) => [...(actuales ?? []), ...data]);
    } catch (err) {
      setError(apiErrorMessage(err, 'No se pudieron subir los documentos.'));
    } finally {
      setSubiendo(false);
    }
  };

  const abrir = async (documento, descargar) => {
    setError(null);
    try {
      const { data } = await tacticalsAPI.abrirAdjunto(tacticalId, documento.id, descargar);
      const url = URL.createObjectURL(data);
      if (descargar) {
        const enlace = document.createElement('a');
        enlace.href = url;
        enlace.download = documento.nombre_archivo;
        document.body.appendChild(enlace);
        enlace.click();
        enlace.remove();
        URL.revokeObjectURL(url);
      } else {
        window.open(url, '_blank', 'noopener,noreferrer');
        setTimeout(() => URL.revokeObjectURL(url), 60_000);
      }
    } catch (err) {
      setError(apiErrorMessage(err, 'No se pudo abrir el documento.'));
    }
  };

  const eliminar = async (documento) => {
    setConfirmando(null);
    setBorrando(documento.id);
    setError(null);
    try {
      await tacticalsAPI.eliminarAdjunto(tacticalId, documento.id);
      setDocumentos((actuales) => actuales.filter((d) => d.id !== documento.id));
    } catch (err) {
      setError(apiErrorMessage(err, 'No se pudo eliminar el documento.'));
    } finally {
      setBorrando(null);
    }
  };

  return (
    <section className={styles.documentos} aria-label="Documentos de la cobranza">
      <div className={styles.cabecera}>
        <span className={styles.titulo}>Documentos</span>
        <span className={styles.ayuda}>NC u otro comprobante · imagen (JPG, PNG, WebP) o PDF</span>
        <button
          type="button"
          className={`${dialogos.ghost} ${styles.subir}`}
          disabled={subiendo}
          onClick={() => input.current?.click()}
        >
          {subiendo ? <Loader2 size={14} className={styles.girando} aria-hidden /> : <Paperclip size={14} aria-hidden />}
          {subiendo ? 'Subiendo…' : 'Subir documentos'}
        </button>
        <input
          ref={input}
          type="file"
          multiple
          hidden
          accept={ACEPTA_DOCUMENTOS}
          aria-label="Archivos a subir"
          onChange={subir}
        />
      </div>
      {error && (
        <div className={dialogos.error} role="alert">
          {error}
        </div>
      )}
      {documentos === null ? (
        <p className={styles.vacio}>Cargando documentos…</p>
      ) : documentos.length === 0 ? (
        <p className={styles.vacio}>Sin documentos.</p>
      ) : (
        <ul className={styles.lista}>
          {documentos.map((d) => {
            const Icono = d.mime_type === 'application/pdf' ? FileText : ImageIcon;
            return (
              <li key={d.id} className={styles.documento}>
                <Icono size={16} className={styles.icono} aria-hidden />
                <span className={styles.nombre} title={d.nombre_archivo}>
                  {d.nombre_archivo}
                </span>
                <span className={styles.tamano}>{formatTamano(d.tamano_bytes)}</span>
                {confirmando === d.id ? (
                  <span className={styles.confirmar} role="group" aria-label={`Eliminar ${d.nombre_archivo}`}>
                    <span>¿Eliminar?</span>
                    <button type="button" className={dialogos.danger} onClick={() => eliminar(d)}>
                      Sí, eliminar
                    </button>
                    <button type="button" className={dialogos.ghost} onClick={() => setConfirmando(null)}>
                      No
                    </button>
                  </span>
                ) : (
                  <>
                    <button
                      type="button"
                      className={styles.accion}
                      aria-label={`Ver ${d.nombre_archivo}`}
                      title="Ver"
                      onClick={() => abrir(d, false)}
                    >
                      <Eye size={14} aria-hidden />
                    </button>
                    <button
                      type="button"
                      className={styles.accion}
                      aria-label={`Descargar ${d.nombre_archivo}`}
                      title="Descargar"
                      onClick={() => abrir(d, true)}
                    >
                      <Download size={14} aria-hidden />
                    </button>
                    <button
                      type="button"
                      className={`${styles.accion} ${styles.peligro}`}
                      aria-label={`Eliminar ${d.nombre_archivo}`}
                      title="Eliminar"
                      disabled={borrando === d.id}
                      onClick={() => setConfirmando(d.id)}
                    >
                      <Trash2 size={14} aria-hidden />
                    </button>
                  </>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
