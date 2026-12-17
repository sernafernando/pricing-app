import { useState } from 'react';
import { Download, FileText } from 'lucide-react';
import api from '../../services/api';
import { filenameFromDisposition } from '../../utils/ventasMlExport';
import ModalTesla from '../ModalTesla';
import styles from './GenerarPdf.module.css';

// Envíos Flex → "Generar PDF" (handoffs/etiquetas-pdf-solo-elite-tarea.md, owner correction 17/12): the user picks the
// mensajería and the address type, and gets one ML PDF with the Flex labels of the screen's dates that match both.
// Labels already inside a stored PDF are skipped.
const URL_PDF = '/etiquetas-envio/pdf';
const DOMICILIOS = [
  { valor: 'comercial', label: 'Comercial' },
  { valor: 'particular', label: 'Particular' },
  { valor: 'sin_dato', label: 'Sin dato' },
];

const formatoHora = new Intl.DateTimeFormat('es-AR', {
  day: '2-digit',
  month: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
  timeZone: 'America/Argentina/Buenos_Aires',
});

const mensajeDe = (err, porDefecto) => {
  const data = err?.response?.data;
  return data?.error?.message || (typeof data?.detail === 'string' ? data.detail : null) || porDefecto;
};

async function descargar(pdfId) {
  const { data, headers } = await api.get(`${URL_PDF}/${pdfId}/archivo`, { responseType: 'blob' });
  const disposicion = headers?.['content-disposition'];
  const url = URL.createObjectURL(data);
  const a = document.createElement('a');
  a.href = url;
  a.download = disposicion ? filenameFromDisposition(disposicion) : `etiquetas-${pdfId}.pdf`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  // Released a moment later: revoking right after the click can cut the download in some browsers.
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export default function GenerarPdf({ logisticas, fechaDesde, fechaHasta }) {
  const [abierto, setAbierto] = useState(false);
  const [logisticaId, setLogisticaId] = useState('');
  const [domicilio, setDomicilio] = useState('comercial');
  const [ocupado, setOcupado] = useState(false);
  const [resultado, setResultado] = useState(null);
  const [error, setError] = useState(null);

  const activas = logisticas.filter((l) => l.activa);
  const desde = fechaDesde || fechaHasta;
  const hasta = fechaHasta || fechaDesde;

  const abrir = () => {
    setResultado(null);
    setError(null);
    setAbierto(true);
  };

  const generar = async () => {
    setOcupado(true);
    setError(null);
    setResultado(null);
    try {
      const { data } = await api.post(URL_PDF, {
        logistica_id: Number(logisticaId),
        domicilio,
        fecha_desde: desde,
        fecha_hasta: hasta,
      });
      setResultado(data);
    } catch (err) {
      setError(mensajeDe(err, 'No se pudo generar el PDF'));
    } finally {
      setOcupado(false);
    }
  };

  const bajar = async (pdfId) => {
    setError(null);
    try {
      await descargar(pdfId);
    } catch (err) {
      setError(mensajeDe(err, 'No se pudo descargar el PDF'));
    }
  };

  const rango = desde === hasta ? desde : `${desde} al ${hasta}`;

  return (
    <>
      <button type="button" onClick={abrir} className="btn-tesla outline-subtle-primary sm" disabled={!desde}>
        <FileText size={16} aria-hidden="true" />
        Generar PDF
      </button>
      <ModalTesla
        isOpen={abierto}
        onClose={() => setAbierto(false)}
        title="Generar PDF"
        subtitle={`Etiquetas Flex del ${rango}`}
        size="sm"
        closeOnOverlay={false}
        footer={
          <>
            <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={() => setAbierto(false)}>
              Cerrar
            </button>
            <button
              type="button"
              className="btn-tesla primary sm"
              onClick={generar}
              disabled={!logisticaId || ocupado}
            >
              {ocupado ? 'Generando...' : 'Generar'}
            </button>
          </>
        }
      >
        <div className={styles.form}>
          <label className={styles.campo}>
            Mensajería
            <select className={styles.select} value={logisticaId} onChange={(e) => setLogisticaId(e.target.value)}>
              <option value="">Elegí una mensajería</option>
              {activas.map((l) => (
                <option key={l.id} value={l.id}>
                  {l.nombre}
                </option>
              ))}
            </select>
          </label>
          <label className={styles.campo}>
            Domicilio
            <select className={styles.select} value={domicilio} onChange={(e) => setDomicilio(e.target.value)}>
              {DOMICILIOS.map((d) => (
                <option key={d.valor} value={d.valor}>
                  {d.label}
                </option>
              ))}
            </select>
          </label>
          <p className={styles.nota}>Las etiquetas que ya están en un PDF generado no se vuelven a pedir.</p>
          {error && (
            <p className={styles.error} role="alert">
              {error}
            </p>
          )}
          {resultado && (
            <div className={styles.resultado} role="status" aria-label="Resultado">
              <dl className={styles.cifras}>
                <div>
                  <dt className={styles.etiqueta}>Generadas</dt>
                  <dd className={styles.valor}>{resultado.generados}</dd>
                </div>
                <div>
                  <dt className={styles.etiqueta}>Ya tenían PDF</dt>
                  <dd className={styles.valor}>{resultado.ya_tenian}</dd>
                </div>
                <div>
                  <dt className={styles.etiqueta}>Fallaron</dt>
                  <dd className={styles.valor}>{resultado.fallidos}</dd>
                </div>
              </dl>
              {resultado.error && <p className={styles.detalle}>Mercado Libre: {resultado.error}</p>}
              {resultado.pdf_id ? (
                <button
                  type="button"
                  className="btn-tesla outline-subtle-primary sm"
                  onClick={() => bajar(resultado.pdf_id)}
                >
                  <Download size={16} aria-hidden="true" />
                  Descargar PDF
                </button>
              ) : (
                <p className={styles.detalle}>No hay etiquetas nuevas para poner en un PDF.</p>
              )}
              {resultado.anteriores?.length > 0 && (
                <div className={styles.anteriores}>
                  <p className={styles.detalle}>Las que ya tenían PDF están en:</p>
                  {resultado.anteriores.map((a) => (
                    <button
                      key={a.id}
                      type="button"
                      className="btn-tesla outline-subtle-primary sm"
                      onClick={() => bajar(a.id)}
                    >
                      <Download size={16} aria-hidden="true" />
                      PDF del {formatoHora.format(new Date(a.created_at))} ({a.cantidad})
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      </ModalTesla>
    </>
  );
}
