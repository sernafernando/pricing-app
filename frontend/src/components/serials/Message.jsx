import { CircleAlert, CircleCheck } from 'lucide-react';
import styles from './Serials.module.css';

/** `tone`: success, warning or danger. */
export default function Message({ tone, title, text }) {
  const Icon = tone === 'success' ? CircleCheck : CircleAlert;
  return (
    <p className={`${styles.msg} ${styles[tone]}`}>
      <Icon size={18} aria-hidden="true" />
      <span><strong>{title}</strong>{text}</span>
    </p>
  );
}
