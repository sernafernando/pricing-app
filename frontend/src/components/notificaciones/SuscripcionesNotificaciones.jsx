import { useCallback, useEffect, useState } from 'react';
import { notificacionSuscripcionesAPI } from '../../services/api';
import ListaSuscripciones from './ListaSuscripciones';
import styles from './SuscripcionesNotificaciones.module.css';

const AVISO_PROPIO = 'Solo lectura: pedile a un administrador que cambie tus notificaciones.';
const AVISO_OTRO = 'Solo lectura.';

/**
 * Loads and changes which notification tipos a user receives.
 * Without `usuarioId` it is the current user's own list (editable only with
 * `notificaciones.gestionar_propias`); with it, that user's list (admin screen, `notificaciones.gestionar`).
 * The backend decides `puede_editar` and enforces every change. On another user's list a 403 (the viewer
 * lacks `notificaciones.gestionar`) renders nothing, so the admin screen needs no permission check of its own.
 */
export default function SuscripcionesNotificaciones({ usuarioId = null, titulo = null }) {
  const [datos, setDatos] = useState(null);
  const [error, setError] = useState(null);
  const [sinAcceso, setSinAcceso] = useState(false);
  const [guardando, setGuardando] = useState(null);

  const cargar = useCallback(async () => {
    try {
      const res = usuarioId
        ? await notificacionSuscripcionesAPI.deUsuario(usuarioId)
        : await notificacionSuscripcionesAPI.mias();
      setDatos(res.data);
      setError(null);
      setSinAcceso(false);
    } catch (err) {
      if (err?.response?.status === 403) {
        setSinAcceso(true);
        return;
      }
      setError('No se pudieron cargar las notificaciones.');
    }
  }, [usuarioId]);

  useEffect(() => {
    cargar();
  }, [cargar]);

  const cambiar = async (tipo, recibir) => {
    setGuardando(tipo);
    try {
      const res = usuarioId
        ? await notificacionSuscripcionesAPI.cambiarDeUsuario(usuarioId, tipo, recibir)
        : await notificacionSuscripcionesAPI.cambiarMias(tipo, recibir);
      setDatos(res.data.suscripciones);
      setError(null);
    } catch (err) {
      setError(err?.response?.status === 403 ? 'No tenés permiso para cambiar esto.' : 'No se pudo guardar el cambio.');
    } finally {
      setGuardando(null);
    }
  };

  if (sinAcceso) return null;
  return (
    <section className={styles.panel} aria-label={titulo || 'Notificaciones que recibe'}>
      {titulo && <h2 className={styles.titulo}>{titulo}</h2>}
      {!datos && <p className={styles.estado}>{error || 'Cargando notificaciones...'}</p>}
      {datos && error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      {datos && (
        <ListaSuscripciones
          tipos={datos.tipos}
          puedeEditar={datos.puede_editar}
          guardando={guardando}
          onCambiar={cambiar}
          avisoSoloLectura={usuarioId ? AVISO_OTRO : AVISO_PROPIO}
          propio={!usuarioId}
        />
      )}
    </section>
  );
}
