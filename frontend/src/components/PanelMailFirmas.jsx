import { useEffect, useState } from 'react';
import { Pencil, X } from 'lucide-react';
import api from '../services/api';
import FirmaForm from './mail/FirmaForm';
import { errorApi } from './mail/errorApi';
import PhoneTable from './kit/PhoneTable';
import styles from './PanelMailBuzones.module.css';
import propios from './PanelMailFirmas.module.css';

const plural = (n, uno, varios) => `${n} ${n === 1 ? uno : varios}`;

// Admin → Mail → Firmas (mail.administrar, handoffs/mail-firmas-tarea.md S2, S4): every user's signature and every
// mailbox's. It follows direction A like the mailboxes above (handoffs/mail-estetica-y-enviados-tarea.md L-pick):
// a title with a count line per group, the state as a dot and a word, and the edit in the side panel.
// A user who has not saved theirs uses the template with their data ("Plantilla").
export default function PanelMailFirmas() {
  const [listado, setListado] = useState(null);
  const [error, setError] = useState(null);
  const [editando, setEditando] = useState(null); // { clave, url, titulo, datos }
  const [version, setVersion] = useState(0); // a saved signature reloads the list

  useEffect(() => {
    api
      .get('/mail/firmas')
      .then(({ data }) => setListado({ usuarios: data?.usuarios ?? [], buzones: data?.buzones ?? [] }))
      .catch((err) => setError(errorApi(err, 'No se pudieron cargar las firmas')));
  }, [version]);

  const activa = (clave) => (editando?.clave === clave ? styles.filaActiva : undefined);

  const botonEditar = (nombre, accion) => (
    <button
      type="button"
      className={styles.botonIcono}
      aria-label={`Editar firma de ${nombre}`}
      title="Editar firma"
      onClick={accion}
    >
      <Pencil size={14} aria-hidden="true" />
    </button>
  );

  const estado = (guardada, sinGuardar, detalle) => (
    <>
      <div className={styles.estado}>
        <span className={`${styles.punto} ${guardada ? styles.puntoOk : ''}`} aria-hidden="true" />
        {guardada ? 'Guardada' : sinGuardar}
      </div>
      <div className={styles.secundario}>{detalle}</div>
    </>
  );

  const usuarios = listado?.usuarios ?? [];
  const buzones = listado?.buzones ?? [];

  return (
    <div className={propios.container}>
      {error && (
        <div className={`${styles.mensaje} ${styles.error}`} role="alert">
          {error}
        </div>
      )}

      {listado && (
        <>
          <div className={styles.encabezado}>
            <div>
              <h2 className={styles.titulo}>Firmas de las personas</h2>
              <p className={styles.secundario}>
                {plural(usuarios.length, 'persona', 'personas')} ·{' '}
                {usuarios.filter((u) => u.firma).length} con firma guardada
              </p>
            </div>
          </div>
          <PhoneTable>
            <table className={styles.tabla} aria-label="Firmas por persona">
              <thead>
                <tr>
                  <th>Persona</th>
                  <th>Firma</th>
                  <th aria-label="Acciones" />
                </tr>
              </thead>
              <tbody>
                {usuarios.map((u) => (
                  <tr key={u.usuario_id} className={activa(`u${u.usuario_id}`)}>
                    <td>
                      <div className={styles.direccion}>{u.nombre}</div>
                      <div className={styles.secundario}>{u.email || 'Sin mail'}</div>
                    </td>
                    <td>
                      {estado(u.firma, 'Plantilla', u.firma ? 'La editó la persona o un admin' : 'Armada con sus datos')}
                    </td>
                    <td className={styles.acciones}>
                      <div className={styles.botones}>
                        {botonEditar(u.nombre, () =>
                          setEditando({
                            clave: `u${u.usuario_id}`,
                            url: `/mail/firmas/usuarios/${u.usuario_id}`,
                            titulo: `Firma de ${u.nombre}`,
                            datos: { nombre: u.nombre, email: u.email },
                          }),
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </PhoneTable>

          <div className={`${styles.encabezado} ${propios.grupo}`}>
            <div>
              <h2 className={styles.titulo}>Firmas de las casillas</h2>
              <p className={styles.secundario}>
                {plural(buzones.length, 'casilla', 'casillas')} · {buzones.filter((b) => b.general).length}{' '}
                {buzones.filter((b) => b.general).length === 1 ? 'general' : 'generales'}
              </p>
            </div>
          </div>
          <PhoneTable>
            <table className={styles.tabla} aria-label="Firmas de casillas">
              <thead>
                <tr>
                  <th>Casilla</th>
                  <th>Firma</th>
                  <th aria-label="Acciones" />
                </tr>
              </thead>
              <tbody>
                {buzones.map((b) => (
                  <tr key={b.buzon_id} className={activa(`b${b.buzon_id}`)}>
                    <td>
                      <div className={styles.direccion}>{b.direccion}</div>
                      <div className={styles.secundario}>
                        {b.nombre} · {b.general ? 'General' : 'Personal'}
                      </div>
                    </td>
                    <td>
                      {estado(
                        b.firma,
                        'Sin firma propia',
                        b.general ? 'Quien escribe elige esta o la suya' : 'Se usa la firma de la persona',
                      )}
                    </td>
                    <td className={styles.acciones}>
                      <div className={styles.botones}>
                        {botonEditar(b.direccion, () =>
                          setEditando({
                            clave: `b${b.buzon_id}`,
                            url: `/mail/firmas/buzones/${b.buzon_id}`,
                            titulo: `Firma de ${b.direccion}`,
                            datos: { nombre: b.nombre, email: b.direccion },
                          }),
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
                {buzones.length === 0 && (
                  <tr>
                    <td colSpan={3} className={styles.secundario}>
                      No hay casillas cargadas
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </PhoneTable>
        </>
      )}

      {editando && (
        <aside className={propios.panelAncho} aria-label={editando.titulo}>
          <header className={styles.panelCabecera}>
            <div>
              <h3 className={styles.panelTitulo}>{editando.titulo}</h3>
              <p className={styles.secundario}>Así sale al pie de cada mail</p>
            </div>
            <button
              type="button"
              className={styles.botonIconoFantasma}
              aria-label="Cerrar"
              onClick={() => setEditando(null)}
            >
              <X size={16} />
            </button>
          </header>
          <div className={styles.panelCuerpo}>
            <FirmaForm
              key={editando.url}
              url={editando.url}
              datos={editando.datos}
              onGuardada={() => setVersion((v) => v + 1)}
            />
          </div>
        </aside>
      )}
    </div>
  );
}
