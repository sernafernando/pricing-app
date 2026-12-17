import { useEffect, useState } from 'react';
import { Pencil } from 'lucide-react';
import api from '../services/api';
import ModalTesla from './ModalTesla';
import FirmaForm from './mail/FirmaForm';
import { errorApi } from './mail/errorApi';
import styles from './PanelMailBuzones.module.css';
import propios from './PanelMailFirmas.module.css';

const estadoFirma = (firma) => (firma ? 'Guardada' : 'Plantilla');

// Admin → Mail → Firmas (mail.administrar, handoffs/mail-firmas-tarea.md S2, S4): every user's signature and every
// mailbox's, each editable in a modal. A user who has not saved theirs uses the template with their data ("Plantilla").
export default function PanelMailFirmas() {
  const [listado, setListado] = useState(null);
  const [error, setError] = useState(null);
  const [editando, setEditando] = useState(null); // { url, titulo, datos }

  const [version, setVersion] = useState(0); // a saved signature reloads the list

  useEffect(() => {
    api
      .get('/mail/firmas')
      .then(({ data }) => setListado({ usuarios: data?.usuarios ?? [], buzones: data?.buzones ?? [] }))
      .catch((err) => setError(errorApi(err, 'No se pudieron cargar las firmas')));
  }, [version]);

  const editar = (url, titulo, datos) => setEditando({ url, titulo, datos });

  const botonEditar = (nombre, accion) => (
    <button type="button" className={styles.botonIcono} aria-label={`Editar firma de ${nombre}`} onClick={accion}>
      <Pencil size={14} aria-hidden="true" />
    </button>
  );

  return (
    <div className={propios.container}>
      <div className={styles.encabezado}>
        <div>
          <h2 className={styles.titulo}>Firmas de mail</h2>
          <p className={styles.secundario}>
            La de cada usuario y la de cada casilla general. Desde una casilla general, quien escribe elige cuál usar
          </p>
        </div>
      </div>

      {error && (
        <div className={`${styles.mensaje} ${styles.error}`} role="alert">
          {error}
        </div>
      )}

      {listado && (
        <>
          <table className={styles.tabla} aria-label="Firmas por persona">
            <thead>
              <tr>
                <th>Usuario</th>
                <th>Firma</th>
                <th aria-label="Acciones" />
              </tr>
            </thead>
            <tbody>
              {listado.usuarios.map((u) => (
                <tr key={u.usuario_id}>
                  <td>
                    <div className={styles.direccion}>{u.nombre}</div>
                    <div className={styles.secundario}>{u.email || 'Sin mail'}</div>
                  </td>
                  <td className={styles.secundario}>{estadoFirma(u.firma)}</td>
                  <td className={styles.acciones}>
                    {botonEditar(u.nombre, () =>
                      editar(`/mail/firmas/usuarios/${u.usuario_id}`, `Firma de ${u.nombre}`, {
                        nombre: u.nombre,
                        email: u.email,
                      }),
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          <table className={styles.tabla} aria-label="Firmas de casillas">
            <thead>
              <tr>
                <th>Casilla</th>
                <th>Tipo</th>
                <th>Firma</th>
                <th aria-label="Acciones" />
              </tr>
            </thead>
            <tbody>
              {listado.buzones.map((b) => (
                <tr key={b.buzon_id}>
                  <td>
                    <div className={styles.direccion}>{b.direccion}</div>
                    <div className={styles.secundario}>{b.nombre}</div>
                  </td>
                  <td className={styles.secundario}>{b.general ? 'General' : 'Personal'}</td>
                  <td className={styles.secundario}>{b.firma ? 'Guardada' : 'Sin firma propia'}</td>
                  <td className={styles.acciones}>
                    {botonEditar(b.direccion, () =>
                      editar(`/mail/firmas/buzones/${b.buzon_id}`, `Firma de ${b.direccion}`, {
                        nombre: b.nombre,
                        email: b.direccion,
                      }),
                    )}
                  </td>
                </tr>
              ))}
              {listado.buzones.length === 0 && (
                <tr>
                  <td colSpan={4} className={styles.secundario}>
                    No hay casillas cargadas
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </>
      )}

      <ModalTesla
        isOpen={Boolean(editando)}
        onClose={() => setEditando(null)}
        title={editando?.titulo}
        size="lg"
        closeOnOverlay={false}
      >
        {editando && <FirmaForm key={editando.url} url={editando.url} datos={editando.datos} onGuardada={() => setVersion((v) => v + 1)} />}
      </ModalTesla>
    </div>
  );
}
