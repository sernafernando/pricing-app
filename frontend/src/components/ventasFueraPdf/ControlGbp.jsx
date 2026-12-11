/**
 * Control GBP of an upload (incident 11/12 B1): from 2026-10-01 GBP is the source of the por fuera metrics and the PDF
 * is a control. GET /ventas-fuera-pdf/cargas/{id}/control compares the upload's documents with GBP's of the same
 * range by document identity (tipo, letra, punto de venta, número; no empresa): faltan (in GBP, not in the PDF),
 * sobran (in the PDF, not counted by GBP, with why) and difieren (per field, beyond rounding and the cheque surcharge).
 */
import { useEffect, useState } from 'react';
import api from '../../services/api';
import { dinero, entero, fecha, mensajeError } from './formato';
import styles from './ControlGbp.module.css';

function Tabla({ titulo, documentos, detalle }) {
  if (documentos.length === 0) return null;
  return (
    <section className={styles.bloque} aria-label={titulo}>
      <h4 className={styles.titulo}>
        {titulo} <span className={styles.suave}>({entero(documentos.length)})</span>
      </h4>
      <table className={styles.tabla}>
        <thead>
          <tr>
            <th>Comprobante</th>
            <th>Fecha</th>
            <th>Cliente</th>
            <th>Vendedor</th>
            <th className={styles.num}>Neto</th>
            <th>{detalle === 'motivo' ? 'Motivo' : 'Diferencias'}</th>
          </tr>
        </thead>
        <tbody>
          {documentos.map((d) => (
            <tr key={d.documento}>
              <td className={styles.num}>{d.documento}</td>
              <td>{fecha(d.fecha)}</td>
              <td>{d.cliente}</td>
              <td>{d.vendedor}</td>
              <td className={styles.num}>{dinero(d.neto)}</td>
              <td>
                {detalle === 'motivo'
                  ? d.motivo
                  : d.diferencias.map((x) => `${x.motivo} (PDF ${x.pdf} · GBP ${x.gbp})`).join('; ')}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

export default function ControlGbp({ cargaId }) {
  const [control, setControl] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let vigente = true;
    setControl(null);
    setError('');
    Promise.resolve(api.get(`/ventas-fuera-pdf/cargas/${cargaId}/control`))
      .then(({ data }) => vigente && setControl(data))
      .catch((err) => vigente && setError(mensajeError(err, 'No se pudo armar el control contra GBP.')));
    return () => {
      vigente = false;
    };
  }, [cargaId]);

  if (error) return <p role="alert">{error}</p>;
  if (!control) return <p className={styles.suave}>Comparando con GBP…</p>;
  const limpio = control.faltan.length + control.sobran.length + control.difieren.length === 0;
  return (
    <section className={styles.control} aria-label="Control GBP de la carga">
      <h3 className={styles.titulo}>Control GBP de la carga</h3>
      <p className={styles.resumen}>
        {entero(control.coinciden)} coinciden · {entero(control.faltan.length)} faltan en el PDF ·{' '}
        {entero(control.sobran.length)} sobran · {entero(control.difieren.length)} difieren
      </p>
      {limpio && <p className={styles.suave}>El PDF coincide con GBP documento por documento.</p>}
      <Tabla titulo="Faltan en el PDF (están en GBP)" documentos={control.faltan} detalle="diferencias" />
      <Tabla titulo="Sobran (GBP no los cuenta)" documentos={control.sobran} detalle="motivo" />
      <Tabla titulo="Difieren" documentos={control.difieren} detalle="diferencias" />
    </section>
  );
}
