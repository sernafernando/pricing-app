import DataPanel from './DataPanel';
import VariableList from './VariableList';
import styles from './TextVariables.module.css';

/** A text box (`children`, its row) where variables work: what "{" offers over it, and the panel beside it. */
export default function WithVariables({ box, disabled, children }) {
  return (
    <>
      <VariableList box={box} />
      <div className={styles.area}>
        <div className={styles.fit}>
          {children}
          <DataPanel box={box} disabled={disabled} />
        </div>
      </div>
    </>
  );
}
