import mail from '../mail/Templates.module.css';
import { unanswered } from './variables';
import styles from './TextVariables.module.css';

/** Asked to the owner: a private variable of theirs is in a text they share. Until they answer, nobody else sees it. */
export function OwnVariableQuestions({ texts, nameOf, disabled, onAnswer }) {
  return texts.flatMap((text) => unanswered(text).map((variable) => (
    <div key={`${text.id}-${variable.id}`} className={styles.question} role="group" aria-label={`¿Compartir {${variable.name}}?`}>
      <p>
        <strong>{nameOf(text)}</strong> es para {variable.to.join(', ')} y usa{' '}
        <code>{`{${variable.name}}`}</code>, que es tuya. ¿Querés que vean lo que pone? Mientras no digas que sí, se les pide que lo completen.
      </p>
      <div className={mail.actions}>
        <button type="button" className={mail.button} disabled={disabled} onClick={() => onAnswer(text, variable, true)}>Sí, compartir</button>
        <button type="button" className={mail.quietButton} disabled={disabled} onClick={() => onAnswer(text, variable, false)}>No</button>
      </div>
    </div>
  )));
}

/** What the owner answered, in the text's row, to change it. */
export function OwnVariableAnswers({ text, nameOf, disabled, onAnswer }) {
  return (text.own_variables ?? []).filter((v) => v.shared !== null).map((v) => (
    <span key={v.id} className={mail.hint}>
      {v.shared ? `Quienes la reciben ven lo que pone {${v.name}}.` : `A quienes la reciben se les pide {${v.name}}.`}{' '}
      <button
        type="button"
        className={styles.link}
        disabled={disabled}
        aria-label={`${v.shared ? 'Dejar de compartir' : 'Compartir'} {${v.name}} en ${nameOf(text)}`}
        onClick={() => onAnswer(text, v, !v.shared)}
      >
        {v.shared ? 'Dejar de compartir' : 'Compartir'}
      </button>
    </span>
  ));
}
