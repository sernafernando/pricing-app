import { useEffect, useId, useState } from 'react';
import api from '../../services/api';
import SearchInput from '../SearchInput';
import { normalizar } from '../../registry/permisosAcceso';
import styles from './VendedorGbp.module.css';

const detalleError = (error) => {
  const data = error?.response?.data;
  return data?.error?.message || data?.detail || 'No se pudo guardar el vendedor. Probá de nuevo.';
};

/**
 * Which GBP vendedor the user is (usuario-vendedor S1, S4): its customers are the user's "Mis clientes". The choices
 * are `GET /usuarios/vendedores` (company 1's enabled people, by name), narrowed by a search that always keeps the
 * current one; a choice saves at once with `PUT /usuarios/{id}/vendedor` ("Sin vendedor" unlinks) and hands the saved
 * user to `onGuardado`. Without `usuarios.vincular_vendedor` the endpoint answers 403 and the section hides itself.
 * Mount it keyed by user.
 */
export default function VendedorGbp({ usuario, onGuardado }) {
  const selectId = useId();
  const [opciones, setOpciones] = useState(null);
  const [oculto, setOculto] = useState(false);
  const [busqueda, setBusqueda] = useState('');
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    let vigente = true;
    api
      .get('/usuarios/vendedores')
      .then(({ data }) => vigente && setOpciones(Array.isArray(data) ? data : []))
      .catch((e) => {
        if (!vigente) return;
        if (e?.response?.status === 403) setOculto(true);
        else setError('No se pudieron cargar los vendedores de GBP.');
      });
    return () => {
      vigente = false;
    };
  }, []);

  if (oculto) return null;

  const q = normalizar(busqueda).trim();
  const visibles = (opciones ?? []).filter((o) => o.sm_id === usuario.sm_id || !q || normalizar(o.nombre).includes(q));
  // A linked vendedor no longer offered (disabled since) still shows as the current value.
  const actualFuera = usuario.sm_id != null && !visibles.some((o) => o.sm_id === usuario.sm_id);

  const guardar = async (valor) => {
    setGuardando(true);
    setError(null);
    try {
      const { data } = await api.put(`/usuarios/${usuario.id}/vendedor`, { sm_id: valor ? Number(valor) : null });
      onGuardado(data);
    } catch (e) {
      setError(detalleError(e));
    } finally {
      setGuardando(false);
    }
  };

  return (
    <section className={styles.seccion} aria-labelledby={selectId}>
      <label id={selectId} htmlFor={`${selectId}-select`} className={styles.titulo}>
        Vendedor de GBP
      </label>
      <p className={styles.ayuda}>Sus clientes son los de &quot;Mis clientes&quot;. No se modifica GBP.</p>
      <div className={styles.controles}>
        <SearchInput value={busqueda} onChange={setBusqueda} placeholder="Buscar vendedor..." size="sm" />
        <select
          id={`${selectId}-select`}
          className={styles.select}
          value={usuario.sm_id ?? ''}
          disabled={!opciones || guardando}
          onChange={(e) => guardar(e.target.value)}
        >
          <option value="">Sin vendedor</option>
          {actualFuera && <option value={usuario.sm_id}>{usuario.vendedor ?? `Vendedor ${usuario.sm_id}`}</option>}
          {visibles.map((o) => (
            <option key={o.sm_id} value={o.sm_id}>
              {o.nombre}
            </option>
          ))}
        </select>
      </div>
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
    </section>
  );
}
