/**
 * THE switch of the Turbo Routing page (owner, 2026-12-23: deprecated; "ocultala, no la borres porque el código está
 * bueno"). `false`: nobody sees or reaches the page (menu, search, landing, help, typed address). Its page,
 * components, endpoints, models, permission, script and data are all still there.
 *
 * To bring the page back, BOTH steps:
 *   1. Set this to `true`.
 *   2. Turn on again the job that refreshes the shipment statuses, backend/scripts/actualizar_estados_turbo.py, off
 *      since the page was hidden. Better inside the worker than as a cron, and reading only the shipments that are not
 *      final: one already 'delivered' or 'cancelled' never changed (0 of the 129 changes in its log). Do NOT use its
 *      --only-pending option for that: it would have missed 44 of those changes.
 */
export const TURBO_ROUTING_VISIBLE = false;
