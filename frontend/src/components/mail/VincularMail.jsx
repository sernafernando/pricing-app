import { useEffect, useState } from 'react';
import { Link2 } from 'lucide-react';
import api from '../../services/api';
import { usePermisos } from '../../contexts/PermisosContext';
import styles from './Mail.module.css';
import { errorApi } from './errorApi';

const TIPOS = [
  { key: 'cliente', label: 'Cliente', permiso: 'clientes.editar_contacto', url: '/mail/vincular/clientes', campo: 'cliente_cust_id' },
  { key: 'proveedor', label: 'Proveedor', permiso: 'administracion.gestionar_proveedores', url: '/mail/vincular/proveedores', campo: 'proveedor_id' },
];

// "Vincular" of a mail with no link: pick a customer or supplier; its address is added to that ABM (owner 14/12).
export default function VincularMail({ mensaje, onVinculado }) {
  const { tienePermiso } = usePermisos();
  const tipos = TIPOS.filter((t) => tienePermiso(t.permiso));
  const [tipo, setTipo] = useState(null);
  const [q, setQ] = useState('');
  const [opciones, setOpciones] = useState([]);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!tipo || q.trim().length < 2) {
      setOpciones([]);
      return undefined;
    }
    let vigente = true; // a slow answer for an older search must not overwrite a newer one
    const t = setTimeout(() => {
      api
        .get(tipo.url, { params: { q: q.trim() } })
        .then(({ data }) => vigente && setOpciones(data))
        .catch(() => vigente && setOpciones([]));
    }, 250);
    return () => {
      vigente = false;
      clearTimeout(t);
    };
  }, [tipo, q]);

  if (tipos.length === 0 || !mensaje.contraparte) return null;

  const elegir = async (opcion) => {
    setError(null);
    try {
      const { data } = await api.post(`/mail/mensajes/${mensaje.id}/vincular`, { [tipo.campo]: opcion.id });
      setTipo(null);
      setQ('');
      onVinculado(data);
    } catch (err) {
      setError(errorApi(err, 'No se pudo vincular'));
    }
  };

  return (
    <div className={styles.vincular}>
      <span>
        <Link2 size={14} /> Sin vincular: {mensaje.contraparte}
      </span>
      <div className={styles.acciones}>
        {tipos.map((t) => (
          <button key={t.key} type="button" className={styles.boton} onClick={() => setTipo(t)}>
            Vincular a {t.label.toLowerCase()}
          </button>
        ))}
      </div>
      {tipo && (
        <>
          <input
            aria-label={`Buscar ${tipo.label.toLowerCase()}`}
            className={styles.input}
            placeholder={`Nombre del ${tipo.label.toLowerCase()}`}
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
          <p className={styles.secundario}>
            La dirección {mensaje.contraparte} se agrega a los contactos del {tipo.label.toLowerCase()} elegido.
          </p>
          <ul className={styles.opciones}>
            {opciones.map((o) => (
              <li key={o.id}>
                <button type="button" className={styles.boton} onClick={() => elegir(o)}>
                  {o.nombre || `#${o.id}`}
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
      {error && (
        <div role="alert" className={styles.error}>
          {error}
        </div>
      )}
    </div>
  );
}
