import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Check, ChevronDown, Pencil, Save, SlidersHorizontal, Trash2, Users } from 'lucide-react';
import ModalTesla, { ModalFooterButtons } from '../../ModalTesla';
import { normalizePresetParams } from '../../../hooks/usePublicacionesMLFilters';
import styles from './PresetMenu.module.css';

const DEFAULT_NAME = 'Predeterminado';
// Space between the button and the menu, and the least the menu keeps from the window's edges, in px.
const GAP = 4;
const EDGE = 8;

/**
 * Where the open menu goes, in viewport coordinates: under its button, right edges aligned (as it always opened);
 * shifted sideways to stay inside the window (so it never runs under the left sidebar or off a phone's screen), and
 * flipped above the button when there is no room below but there is above.
 */
function placeMenu(trigger, size, viewport) {
  const maxLeft = viewport.width - EDGE - size.width;
  let left = trigger.right - size.width;
  if (left < EDGE) left = trigger.left;
  left = Math.max(EDGE, Math.min(left, maxLeft));
  let top = trigger.bottom + GAP;
  const above = trigger.top - GAP - size.height;
  if (top + size.height > viewport.height - EDGE) {
    top = above >= EDGE ? above : Math.max(EDGE, viewport.height - EDGE - size.height);
  }
  return { top, left };
}

/** Whether two preset params say the same, once `normalize` keeps only the page's preset params. */
function sameParams(normalize, a, b) {
  const left = normalize(a);
  const right = normalize(b);
  const keys = Object.keys(left);
  return keys.length === Object.keys(right).length && keys.every((key) => left[key] === right[key]);
}

/** What to tell the user when a preset write fails. */
function describeError(error) {
  const status = error?.response?.status;
  if (status === 409) return 'Ya existe un preset con ese nombre.';
  if (status === 403) return 'No tenés permiso para modificar presets compartidos.';
  if (status === 404) return 'El preset ya no existe.';
  if (status === 422) return 'El preset es demasiado grande o tiene datos inválidos.';
  return 'No se pudo guardar el preset.';
}

/** The name prompt of "Guardar como nuevo" and "Renombrar"; it closes only with its X or Cancelar. */
function NameModal({ title, initialName = '', canShare = false, onCancel, onSave }) {
  const nameId = useId();
  const [nombre, setNombre] = useState(initialName);
  const [compartido, setCompartido] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      await onSave({ nombre: nombre.trim(), compartido });
    } catch (err) {
      setError(describeError(err));
      setSaving(false);
    }
  };

  return (
    <ModalTesla
      isOpen
      onClose={saving ? () => {} : onCancel}
      title={title}
      size="sm"
      closeOnOverlay={false}
      closeOnEsc={false}
      footer={
        <ModalFooterButtons
          onCancel={onCancel}
          onConfirm={save}
          confirmText="Guardar"
          confirmLoading={saving}
          confirmDisabled={nombre.trim() === '' || nombre.trim().length > 60}
        />
      }
    >
      <div className={styles.form}>
        <label htmlFor={nameId} className={styles.fieldLabel}>
          Nombre
        </label>
        <input
          id={nameId}
          className={styles.input}
          value={nombre}
          maxLength={60}
          onChange={(event) => setNombre(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && nombre.trim() !== '' && !saving) save();
          }}
        />
        {canShare && (
          <fieldset className={styles.fieldset}>
            <legend className={styles.fieldLabel}>Visible para</legend>
            <label className={styles.radio}>
              <input type="radio" name={`${nameId}-alcance`} checked={!compartido} onChange={() => setCompartido(false)} />
              Personal
            </label>
            <label className={styles.radio}>
              <input type="radio" name={`${nameId}-alcance`} checked={compartido} onChange={() => setCompartido(true)} />
              Compartido
            </label>
            <p className={styles.help}>Un preset compartido lo ven todos los que entran a esta vista.</p>
          </fieldset>
        )}
        {error && (
          <p role="alert" className={styles.error}>
            {error}
          </p>
        )}
      </div>
    </ModalTesla>
  );
}

function DeleteModal({ preset, onCancel, onDelete }) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const confirm = async () => {
    setSaving(true);
    setError(null);
    try {
      await onDelete();
    } catch (err) {
      setError(describeError(err) === 'No se pudo guardar el preset.' ? 'No se pudo eliminar el preset.' : describeError(err));
      setSaving(false);
    }
  };
  return (
    <ModalTesla
      isOpen
      onClose={saving ? () => {} : onCancel}
      title="Eliminar preset"
      size="sm"
      closeOnOverlay={false}
      closeOnEsc={false}
      footer={<ModalFooterButtons onCancel={onCancel} onConfirm={confirm} confirmText="Eliminar" confirmLoading={saving} confirmVariant="danger" />}
    >
      <p>
        ¿Eliminar el preset <strong>{preset.nombre}</strong>?
        {preset.compartido ? ' Es compartido: deja de estar para todos.' : ''}
      </p>
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
    </ModalTesla>
  );
}

/** The confirm of "Guardar cambios" (L61): the preset's columns, widths and filters become what is on screen. */
function OverwriteModal({ preset, onCancel, onConfirm }) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const confirm = async () => {
    setSaving(true);
    setError(null);
    try {
      await onConfirm();
    } catch (err) {
      setError(describeError(err));
      setSaving(false);
    }
  };
  return (
    <ModalTesla
      isOpen
      onClose={saving ? () => {} : onCancel}
      title="Guardar cambios en el preset"
      size="sm"
      closeOnOverlay={false}
      closeOnEsc={false}
      footer={<ModalFooterButtons onCancel={onCancel} onConfirm={confirm} confirmText="Sobrescribir" confirmLoading={saving} />}
    >
      <p>
        ¿Sobrescribir <strong>{preset.nombre}</strong> con las columnas, anchos y filtros que ves ahora?
        {preset.compartido ? ' Es compartido: cambia para todos.' : ''}
      </p>
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
    </ModalTesla>
  );
}

/**
 * The column presets of the view, next to the column picker (pubml-columnas-presets S3, S6, S8). A preset is the
 * columns (visibility, order and widths) plus the URL params of the list (`presetParams`: filters, sort, modo, agrupar,
 * familias, equipo). "Predeterminado" is built in: the view's default columns and no filters (`defaultParams`, the
 * user's default layer). The button names the active preset, marked "modificado" when the columns or the params on
 * screen differ from it. "Guardar cambios en <preset>" overwrites an editable one after a confirm (L61); who may edit a
 * shared one is the server's `editable`.
 *
 * `presets` is `usePresets`, `view` the page's `layoutView` (its `presetId` is the active preset), `canShare` the
 * `ml_publicaciones.presets_compartidos` permission. `onApplied` is called after a preset sets the URL.
 * `normalizeParams` keeps the page's preset params of a URL or a saved preset (Publicaciones ML's by default; Métricas
 * ML passes its own).
 * With `vistaLabels` (`{ vista: label }`) the list holds the presets of several views, each tagged with its view; a
 * preset of a view other than `currentVista` goes through `onSwitchVista(preset)`, which switches the page to it.
 * `soloCompartidos` (Etiquetas ML): every preset is shared; without `canShare` the presets are only applied.
 */
export default function PresetMenu({
  presets,
  view,
  presetParams,
  applyPresetParams,
  defaultParams = {},
  canShare = false,
  onApplied,
  normalizeParams = normalizePresetParams,
  buttonClassName = 'btn-tesla outline sm',
  vistaLabels = null,
  currentVista = null,
  onSwitchVista = null,
  soloCompartidos = false,
}) {
  const popoverId = useId();
  const [open, setOpen] = useState(false);
  const [dialog, setDialog] = useState(null);
  const [error, setError] = useState(null);
  const [position, setPosition] = useState(null);
  const containerRef = useRef(null);
  const triggerRef = useRef(null);
  const popoverRef = useRef(null);

  // The menu lives in document.body (a portal) so no sidebar, sticky bar or clipping parent can cover it (etiquetas
  // S1): it is placed from its button, and placed again when the window scrolls or resizes or the menu changes size.
  useLayoutEffect(() => {
    if (!open) {
      setPosition(null);
      return undefined;
    }
    function place() {
      if (!triggerRef.current || !popoverRef.current) return;
      const next = placeMenu(
        triggerRef.current.getBoundingClientRect(),
        { width: popoverRef.current.offsetWidth, height: popoverRef.current.offsetHeight },
        { width: document.documentElement.clientWidth, height: window.innerHeight },
      );
      setPosition((prev) => (prev && prev.top === next.top && prev.left === next.left ? prev : next));
    }
    place();
    window.addEventListener('resize', place);
    window.addEventListener('scroll', place, true);
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(place);
    if (observer && popoverRef.current) observer.observe(popoverRef.current);
    return () => {
      window.removeEventListener('resize', place);
      window.removeEventListener('scroll', place, true);
      observer?.disconnect();
    };
  }, [open]);

  useEffect(() => {
    if (!open) return undefined;
    function handleClickOutside(event) {
      const inside = containerRef.current?.contains(event.target) || popoverRef.current?.contains(event.target);
      if (!inside) setOpen(false);
    }
    function handleKeyDown(event) {
      if (event.key === 'Escape') {
        setOpen(false);
        triggerRef.current?.focus();
      }
    }
    document.addEventListener('mousedown', handleClickOutside);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [open]);

  const active = presets.items.find((preset) => preset.id === view.presetId) ?? null;
  const activeName = active?.nombre ?? DEFAULT_NAME;
  const modified = active
    ? !view.matches(active.payload?.columns) || !sameParams(normalizeParams, presetParams, active.payload?.params)
    : !view.matches(null) || !sameParams(normalizeParams, presetParams, defaultParams);
  const payload = () => ({ columns: view.current, params: normalizeParams(presetParams) });

  const apply = async (preset) => {
    if (preset && onSwitchVista && preset.vista !== currentVista) {
      setError(null);
      try {
        await onSwitchVista(preset);
      } catch {
        setError('No se pudo aplicar el preset.');
        return;
      }
      onApplied?.();
      setOpen(false);
      return;
    }
    view.applyLayout(preset?.payload?.columns ?? null, preset?.id ?? null);
    applyPresetParams(preset ? (preset.payload?.params ?? {}) : defaultParams);
    onApplied?.();
    setOpen(false);
  };

  const openDialog = (next) => {
    setOpen(false);
    setError(null);
    setDialog(next);
  };

  const overwrite = async (preset) => {
    await presets.update(preset.id, { payload: payload() });
    setDialog(null);
  };

  const saveNew = async ({ nombre, compartido }) => {
    const preset = await presets.create({
      nombre,
      compartido: soloCompartidos || (canShare && compartido),
      payload: payload(),
    });
    view.setPresetId(preset.id);
    setDialog(null);
  };

  const rename = async (preset, { nombre }) => {
    await presets.update(preset.id, { nombre });
    setDialog(null);
  };

  const remove = async (preset) => {
    await presets.remove(preset.id);
    if (preset.id === view.presetId) view.setPresetId(null);
    setDialog(null);
  };

  const entries = [{ id: null, nombre: DEFAULT_NAME, builtIn: true }, ...presets.items];

  return (
    <div className={styles.container} ref={containerRef}>
      <button
        type="button"
        ref={triggerRef}
        className={`${buttonClassName} ${styles.trigger}`}
        aria-label={`Preset: ${activeName}${modified ? ' (modificado)' : ''}`}
        title="Presets de columnas y filtros"
        aria-expanded={open}
        aria-controls={popoverId}
        onClick={() => setOpen((prev) => !prev)}
      >
        <SlidersHorizontal size={14} aria-hidden="true" />
        <span className={styles.triggerLabel}>Preset:</span>
        <span className={styles.triggerName}>{activeName}</span>
        {modified && <span className={styles.modified}>modificado</span>}
        <ChevronDown size={12} aria-hidden="true" />
      </button>
      {open && createPortal(
        <div
          id={popoverId}
          ref={popoverRef}
          className={styles.popover}
          role="dialog"
          aria-label="Presets"
          // Measured hidden first, then shown where it fits.
          style={position ? { top: position.top, left: position.left } : { top: 0, left: 0, visibility: 'hidden' }}
        >
          <p className={styles.title}>
            Preset activo: <span className={styles.activeName}>{activeName}</span>
            {modified && <span className={styles.modified}>modificado</span>}
          </p>
          <ul className={styles.list}>
            {entries.map((preset) => {
              const isActive = preset.builtIn ? !active : preset.id === active?.id;
              return (
                <li key={preset.id ?? 'default'} className={styles.item} data-active={isActive ? '' : undefined}>
                  <button
                    type="button"
                    className={styles.apply}
                    aria-label={`Aplicar ${preset.nombre}`}
                    aria-current={isActive ? 'true' : undefined}
                    onClick={() => apply(preset.builtIn ? null : preset)}
                  >
                    <span className={styles.check} aria-hidden="true">
                      {isActive && <Check size={14} />}
                    </span>
                    <span className={styles.name} title={preset.nombre}>{preset.nombre}</span>
                    {vistaLabels && !preset.builtIn && vistaLabels[preset.vista] && (
                      <span className={styles.tag}>{vistaLabels[preset.vista]}</span>
                    )}
                    {preset.compartido && (
                      <span className={styles.tag}>
                        <Users size={11} aria-hidden="true" />
                        Compartido
                      </span>
                    )}
                  </button>
                  {preset.editable && (
                    <>
                      <button
                        type="button"
                        className={styles.iconButton}
                        aria-label={`Renombrar ${preset.nombre}`}
                        title="Renombrar"
                        onClick={() => openDialog({ kind: 'rename', preset })}
                      >
                        <Pencil size={13} aria-hidden="true" />
                      </button>
                      <button
                        type="button"
                        className={styles.iconButton}
                        aria-label={`Eliminar ${preset.nombre}`}
                        title="Eliminar"
                        onClick={() => openDialog({ kind: 'delete', preset })}
                      >
                        <Trash2 size={13} aria-hidden="true" />
                      </button>
                    </>
                  )}
                </li>
              );
            })}
          </ul>
          {error && (
            <p role="alert" className={styles.error}>
              {error}
            </p>
          )}
          <div className={styles.actions}>
            {active?.editable && (
              <button
                type="button"
                className={`btn-tesla outline-subtle-primary sm ${styles.saveChanges}`}
                disabled={!modified}
                title={`Guardar cambios en ${active.nombre}`}
                onClick={() => openDialog({ kind: 'overwrite', preset: active })}
              >
                <Save size={14} aria-hidden="true" />
                <span className={styles.saveChangesLabel}>Guardar cambios en {active.nombre}</span>
              </button>
            )}
            {(!soloCompartidos || canShare) && (
              <button type="button" className="btn-tesla ghost sm" onClick={() => openDialog({ kind: 'new' })}>
                Guardar como nuevo
              </button>
            )}
          </div>
        </div>,
        document.body,
      )}
      {dialog?.kind === 'new' && (
        <NameModal
          title={soloCompartidos ? 'Guardar como nuevo preset compartido' : 'Guardar como nuevo preset'}
          canShare={canShare && !soloCompartidos}
          onCancel={() => setDialog(null)}
          onSave={saveNew}
        />
      )}
      {dialog?.kind === 'rename' && (
        <NameModal
          title="Renombrar preset"
          initialName={dialog.preset.nombre}
          onCancel={() => setDialog(null)}
          onSave={(values) => rename(dialog.preset, values)}
        />
      )}
      {dialog?.kind === 'overwrite' && (
        <OverwriteModal preset={dialog.preset} onCancel={() => setDialog(null)} onConfirm={() => overwrite(dialog.preset)} />
      )}
      {dialog?.kind === 'delete' && (
        <DeleteModal preset={dialog.preset} onCancel={() => setDialog(null)} onDelete={() => remove(dialog.preset)} />
      )}
    </div>
  );
}
