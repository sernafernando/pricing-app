import { useEffect, useRef } from 'react';
import PhoneSheet from './publicacionesMl/mobile/PhoneSheet';
import styles from './SetupMarkups.module.css';

const NUMERO = /^-?\d*\.?\d*$/;

/**
 * One markup of Setup Markups being edited on a phone: in the table there is no room for the field and its Save at
 * once, so they open in a sheet, under the name of what is being edited.
 *
 * It only saves with "Guardar" or Enter. The keyboard is the decimal one and a comma counts as the decimal point.
 *
 * @param {object} props
 * @param {string} props.nombre The brand or the product.
 * @param {string} [props.detalle] What tells it apart: the product's code.
 * @param {string} props.campo "Markup Gremio" or "Sugerido".
 * @param {string} props.value
 * @param {(value: string) => void} props.onChange
 * @param {() => void} props.onSave
 * @param {() => void} props.onClose
 */
export default function MarkupEditSheet({ nombre, detalle, campo, value, onChange, onSave, onClose }) {
  const inputRef = useRef(null);
  // After the sheet's own effect, which moves the focus to the sheet.
  useEffect(() => {
    inputRef.current?.focus();
    inputRef.current?.select();
  }, []);

  const handleChange = (event) => {
    const nuevo = event.target.value.replace(',', '.');
    if (NUMERO.test(nuevo)) onChange(nuevo);
  };

  const handleSubmit = (event) => {
    event.preventDefault();
    onSave();
  };

  return (
    <PhoneSheet open title={nombre} onClose={onClose}>
      <form className={styles.fichaForm} onSubmit={handleSubmit}>
        <label className={styles.fichaCampo}>
          <span>
            {campo} (%){detalle && ` · ${detalle}`}
          </span>
          <input
            ref={inputRef}
            type="text"
            inputMode="decimal"
            autoComplete="off"
            value={value}
            onChange={handleChange}
            placeholder="0.0"
            className={styles.fichaInput}
          />
        </label>
        <button type="button" className={styles.fichaCancelar} onClick={onClose}>
          Cancelar
        </button>
        <button type="submit" className={styles.fichaGuardar}>
          Guardar
        </button>
      </form>
    </PhoneSheet>
  );
}
