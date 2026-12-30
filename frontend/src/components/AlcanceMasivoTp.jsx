import styles from './AplicarMarkupMasivoModal.module.css';

/** Which products a bulk markup over the Costo TP calculates and which stay out (`useAlcanceMasivoTp`). */
export default function AlcanceMasivoTp({ alcance, incluir, onIncluir, disabled }) {
  if (alcance.status === 'loading') {
    return (
      <p className={styles.descripcion} role="status">
        Calculando qué productos entran…
      </p>
    );
  }
  if (alcance.status === 'error') {
    return (
      <p className={styles.descripcion} role="alert">
        No se pudo leer el Costo TP de los productos: cerrá y volvé a abrir para reintentar.
      </p>
    );
  }
  const de = (grupo) => alcance.productos.filter((p) => p.grupo === grupo);
  const compartidos = de('compartido');
  const filas = [
    ['Solo en TP-Link, con costo TP', de('solo_tp').length, 'se calculan'],
    ['TP-Link que comparten precio con otras tiendas', compartidos.length, incluir ? 'se calculan' : 'afuera, salvo que los incluyas'],
    ['TP-Link sin costo TP', de('sin_costo_tp').length, 'afuera'],
    ['Sin avisos de TP-Link en estas listas', de('otras_tiendas').length, 'afuera'],
  ];
  const avisos = compartidos.reduce((n, p) => n + p.otras_tiendas, 0);
  return (
    <div className={styles.alcanceTp}>
      <table className={styles.tabla} aria-label="Qué productos se calculan con Costo TP">
        <tbody>
          {filas.map(([label, n, destino]) => (
            <tr key={label}>
              <td>{label}</td>
              <td>{n}</td>
              <td>{destino}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {compartidos.length > 0 && (
        <label className={styles.checkLabel}>
          <input type="checkbox" checked={incluir} onChange={(e) => onIncluir(e.target.checked)} disabled={disabled} />
          {compartidos.length === 1 ? 'Incluir el compartido' : `Incluir los ${compartidos.length} compartidos`}: también cambia el precio de{' '}
          {avisos} aviso{avisos !== 1 ? 's' : ''} de otras tiendas
        </label>
      )}
      <p className={styles.descripcion}>
        Si un producto tiene Web Transferencia, ese precio y el de Tienda Nube también cambian.
      </p>
    </div>
  );
}
