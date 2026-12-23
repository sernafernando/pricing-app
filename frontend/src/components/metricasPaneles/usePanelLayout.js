import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import api from '../../services/api';
import { defaultLayout, fromColumns, move, reorder, toColumns, toggleFolded, toggleRemoved } from './panelLayout';

export const SAVE_DELAY_MS = 500;
export const layoutUrl = (vista) => `/ml-publications/layouts/${vista}`;

/**
 * A Métricas screen's panels for the signed-in user (metricas-auditoria S7): read from the server once, every change
 * shown at once and saved half a second after the last one (or when the page closes); "Restablecer" returns to the
 * defaults. `panels` is `[{id, label, after}]` in their default order (`after`: the panel a new one goes under in a layout
 * saved before it existed). A failed read keeps the defaults; a failed save keeps
 * the change on screen.
 */
export default function usePanelLayout(vista, panels) {
  const ids = useMemo(() => panels.map((p) => p.id), [panels]);
  const idsKey = ids.join(',');
  const afterKey = JSON.stringify(Object.fromEntries(panels.filter((p) => p.after).map((p) => [p.id, p.after])));
  const [layout, setLayout] = useState(() => defaultLayout(ids));
  const touched = useRef(false);
  const pending = useRef(null);

  useEffect(() => {
    let alive = true;
    // Through a promise, so an `api` that answers nothing (a test's mock) is a failed read, never a crash.
    Promise.resolve()
      .then(() => api.get(layoutUrl(vista)))
      .then(({ data }) => {
        if (alive && !touched.current) setLayout(fromColumns(data?.columns, idsKey.split(','), JSON.parse(afterKey)));
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [vista, idsKey, afterKey]);

  const send = useCallback(
    (columns) =>
      Promise.resolve()
        .then(() => api.put(layoutUrl(vista), { columns, preset_activo_id: null }))
        .catch(() => {}),
    [vista],
  );

  useEffect(
    () => () => {
      if (!pending.current) return;
      clearTimeout(pending.current.timer);
      send(pending.current.columns);
    },
    [send],
  );

  const save = useCallback(
    (columns) => {
      clearTimeout(pending.current?.timer);
      const timer = setTimeout(() => {
        pending.current = null;
        send(columns);
      }, SAVE_DELAY_MS);
      pending.current = { timer, columns };
    },
    [send],
  );

  const change = useCallback(
    (next) => {
      touched.current = true;
      setLayout((current) => {
        const value = next(current);
        if (value !== current) save(toColumns(value));
        return value;
      });
    },
    [save],
  );

  const reset = useCallback(() => {
    touched.current = true;
    setLayout(defaultLayout(ids));
    save(null);
  }, [ids, save]);

  const labels = useMemo(() => Object.fromEntries(panels.map((p) => [p.id, p.label])), [panels]);
  const pickerTable = useMemo(
    () => ({
      getAllLeafColumns: () =>
        layout.orden.map((id) => ({
          id,
          columnDef: { header: labels[id] ?? id },
          getCanHide: () => true,
          getIsVisible: () => !layout.quitados.includes(id),
          getToggleVisibilityHandler: () => () => change((l) => toggleRemoved(l, id)),
        })),
    }),
    [layout, labels, change],
  );

  return {
    layout,
    isShown: (id) => !layout.quitados.includes(id),
    isFolded: (id) => layout.plegados.includes(id),
    fold: (id) => change((l) => toggleFolded(l, id)),
    remove: (id) => change((l) => toggleRemoved(l, id)),
    move: (id, step, present) => change((l) => move(l, id, step, present)),
    reorder: (order) => change((l) => reorder(l, order)),
    reset,
    pickerTable,
  };
}
