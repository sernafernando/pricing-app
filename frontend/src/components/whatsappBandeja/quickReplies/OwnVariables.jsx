import mail from '../../mail/Templates.module.css';
import { unanswered } from './quickReplies';
import styles from './QuickReplies.module.css';

/** Asked to the owner: a private variable of theirs is in a reply they share. Until they answer, nobody else sees it. */
export function OwnVariableQuestions({ replies, disabled, onAnswer }) {
  return replies.flatMap((reply) => unanswered(reply).map((variable) => (
    <div key={`${reply.id}-${variable.id}`} className={styles.question} role="group" aria-label={`¿Compartir {${variable.name}}?`}>
      <p>
        <strong>/{reply.shortcut}</strong> es para {variable.to.join(', ')} y usa{' '}
        <code>{`{${variable.name}}`}</code>, que es tuya. ¿Querés que vean lo que pone? Mientras no digas que sí, se les pide que lo completen.
      </p>
      <div className={mail.actions}>
        <button type="button" className={mail.button} disabled={disabled} onClick={() => onAnswer(reply, variable, true)}>Sí, compartir</button>
        <button type="button" className={mail.quietButton} disabled={disabled} onClick={() => onAnswer(reply, variable, false)}>No</button>
      </div>
    </div>
  )));
}

/** What the owner answered, in the reply's row, to change it. */
export function OwnVariableAnswers({ reply, disabled, onAnswer }) {
  return (reply.own_variables ?? []).filter((v) => v.shared !== null).map((v) => (
    <span key={v.id} className={mail.hint}>
      {v.shared ? `Quienes la reciben ven lo que pone {${v.name}}.` : `A quienes la reciben se les pide {${v.name}}.`}{' '}
      <button
        type="button"
        className={styles.link}
        disabled={disabled}
        aria-label={`${v.shared ? 'Dejar de compartir' : 'Compartir'} {${v.name}} en /${reply.shortcut}`}
        onClick={() => onAnswer(reply, v, !v.shared)}
      >
        {v.shared ? 'Dejar de compartir' : 'Compartir'}
      </button>
    </span>
  ));
}
