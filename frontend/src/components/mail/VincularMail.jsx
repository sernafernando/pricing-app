import { useEffect, useRef, useState } from 'react';
import { Link2 } from 'lucide-react';
import api from '../../services/api';
import { usePermisos } from '../../contexts/PermisosContext';
import styles from './Mail.module.css';
import { errorApi } from './errorApi';
import SinClaveOdoo from '../clientes/SinClaveOdoo';
import { sinClaveDe } from '../clientes/claveOdoo';

const TIPOS = [
  { key: 'cliente', label: 'Cliente', permiso: 'clientes.editar_contacto', url: '/mail/vincular/clientes', campo: 'cliente_cust_id' },
  { key: 'proveedor', label: 'Proveedor', permiso: 'administracion.gestionar_proveedores', url: '/mail/vincular/proveedores', campo: 'proveedor_id' },
];

// "Vincular" of a mail with no link: pick a customer or supplier; its address is added to that ABM (owner 14/12).
// A popover anchored to its button (owner 15/12: the old inline box pushed the mail and broke the layout).
export default function VincularMail({ mensaje, onVinculado }) {
  const { tienePermiso } = usePermisos();
  const tipos = TIPOS.filter((t) => tienePermiso(t.permiso));
  const [abierto, setAbierto] = useState(false);
  const [tipo, setTipo] = useState(null);
  const [q, setQ] = useState('');
  const [opciones, setOpciones] = useState([]);
  const [error, setError] = useState(null);
  const [clave, setClave] = useState(null); // refused: no Odoo key of their own
  const raiz = useRef(null);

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

  // A popover, not a modal: Escape or a click outside closes it.
  useEffect(() => {
    if (!abierto) return undefined;
    const fuera = (e) => raiz.current && !raiz.current.contains(e.target) && setAbierto(false);
    const tecla = (e) => e.key === 'Escape' && setAbierto(false);
    document.addEventListener('mousedown', fuera);
    document.addEventListener('keydown', tecla);
    return () => {
      document.removeEventListener('mousedown', fuera);
      document.removeEventListener('keydown', tecla);
    };
  }, [abierto]);

  if (tipos.length === 0 || !mensaje.contraparte) return null;

  const abrir = () => {
    setAbierto((a) => !a);
    setTipo((t) => t || tipos[0]);
  };

  const elegirTipo = (t) => {
    setAbierto(true);
    setTipo(t);
    setOpciones([]);
  };

  const elegir = async (opcion) => {
    setError(null);
    setClave(null);
    try {
      const { data } = await api.post(`/mail/mensajes/${mensaje.id}/vincular`, { [tipo.campo]: opcion.id });
      setAbierto(false);
      setTipo(null);
      setQ('');
      onVinculado(data);
    } catch (err) {
      const falta = sinClaveDe(err);
      if (falta) setClave(falta);
      else setError(errorApi(err, 'No se pudo vincular'));
    }
  };

  return (
    <div className={styles.vincular} ref={raiz}>
      <button
        type="button"
        className={styles.vincularBoton}
        aria-expanded={abierto}
        aria-haspopup="dialog"
        title={`Sin vincular: ${mensaje.contraparte}`}
        onClick={abrir}
      >
        <Link2 size={14} /> Vincular
      </button>
      {abierto && (
        <div className={styles.popover} role="dialog" aria-label={`Vincular ${mensaje.contraparte}`}>
          <div className={styles.tipos}>
            {tipos.map((t) => (
              <button
                key={t.key}
                type="button"
                aria-label={`Vincular a ${t.label.toLowerCase()}`}
                aria-pressed={tipo?.key === t.key}
                className={`${styles.tipo} ${tipo?.key === t.key ? styles.tipoActivo : ''}`}
                onClick={() => elegirTipo(t)}
              >
                {t.label}
              </button>
            ))}
          </div>
          {tipo && (
            <>
              <input
                aria-label={`Buscar ${tipo.label.toLowerCase()}`}
                className={styles.buscador}
                placeholder={`Nombre del ${tipo.label.toLowerCase()}`}
                value={q}
                autoFocus
                onChange={(e) => setQ(e.target.value)}
              />
              {opciones.length > 0 && (
                <ul className={styles.opciones}>
                  {opciones.map((o) => (
                    <li key={o.id}>
                      <button type="button" className={styles.opcion} onClick={() => elegir(o)}>
                        <span className={tipo.key === 'cliente' ? styles.tipoCliente : styles.tipoProveedor} aria-hidden="true" />
                        {o.nombre || `#${o.id}`}
                        <span className={styles.opcionId} aria-hidden="true">
                          #{o.id}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
              <p className={styles.nota}>
                {mensaje.contraparte} se suma a los contactos del {tipo.label.toLowerCase()} que elijas
              </p>
            </>
          )}
          {clave && <SinClaveOdoo clave={clave} />}
          {error && (
            <div role="alert" className={styles.error}>
              {error}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
