import { asFields } from '../mail/knownFields';
import mail from '../mail/Templates.module.css';
import styles from './TextVariables.module.css';

/**
 * By the box: what its variables put was not read, or not yet, so the text may be wrong. `held`: it was not sent for
 * that, and `onSend` sends it as it is. `box`: `useFilledText`.
 * `where`: for whom a corrected value is kept.
 */
export default function NotRead({ box, held, sendLabel = 'Enviar igual', onSend, where = 'en este chat' }) {
  const { unsure: { fields, braces, values, failed } } = box;
  if (!(failed && (braces || values.length > 0)) && !(held && box.isUnsure)) return null;
  return (
    <div className={styles.ask} role="alert">
      <span>
        {!failed && 'Todavía se está leyendo lo que ponen tus variables. '}
        {failed && (braces || fields.length > 0) && 'No se pudieron leer tus variables. '}
        {fields.length > 0 && `${asFields(fields)} ${fields.length === 1 ? 'saldría' : 'saldrían'} así, con las llaves. `}
        {failed && values.length > 0 && `No se pudo leer si alguien corrigió ${asFields(values)} ${where}. Revisá el texto.`}
      </span>
      {failed && <button type="button" className={mail.button} onClick={box.readAgain}>Reintentar</button>}
      {held && box.isUnsure && <button type="button" className={mail.quietButton} onClick={onSend}>{sendLabel}</button>}
    </div>
  );
}
