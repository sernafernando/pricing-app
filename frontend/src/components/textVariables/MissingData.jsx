import { asFields } from '../mail/knownFields';
import mail from '../mail/Templates.module.css';
import styles from './TextVariables.module.css';

/**
 * Said when sending a text that lacks a value. What a saved reply asks for can go as it is; a variable never goes with
 * its braces. `box`: `useFilledText`.
 */
export default function MissingData({ box, onFill, onSend = null }) {
  if (box.missing.length === 0) return null;
  return (
    <div className={styles.ask} role="alert">
      <span>Falta completar {asFields(box.missing.map((d) => d.name))}.</span>
      <button type="button" className={mail.button} onClick={() => { onFill(); box.goToMissing(); }}>Completar</button>
      {onSend && box.missing.every((d) => d.asked) && <button type="button" className={mail.quietButton} onClick={onSend}>Enviar igual</button>}
    </div>
  );
}
