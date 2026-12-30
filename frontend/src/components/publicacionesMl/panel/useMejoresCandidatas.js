import { useEffect, useRef, useState } from 'react';
import { errorText } from '../../pricing/priceWrites';
import { promocionesAPI } from '../../../services/api';
import { promoDisplayPrice } from '../../promociones/promoDisplayPrice';
import { useCostosTpArgs } from '../costosTp';
import { c2DesdeSnapshot, catalogSnapshotIsFresh } from './catalogSnapshot';
import {
  baselinePromo,
  hasPickedSlot,
  pickMejoresCandidatas,
  slotEntries,
} from './pickPonerPreciosPromos';

const promosDe = (res) => res?.data?.promotions ?? res?.data?.promociones ?? [];

/**
 * Load / discard state for the hay_mejores candidatas block. With "Costos TP" on the figures are over the Costo TP and
 * the pick is still made over the costo SI, as the automatic flag and the C1 / C2 limits are: the same net over another
 * cost of the same product keeps every order (`(1 + si) * costo_si / costo_tp`), so only the limits could differ.
 */
export function useMejoresCandidatas({
  itemId,
  baselinePrice,
  onWritten,
  onDismissed,
  onUnavailable,
  onSuggested,
}) {
  const tpArgs = useCostosTpArgs();
  const [loading, setLoading] = useState(true);
  const [slots, setSlots] = useState(null);
  const [baselineMarkup, setBaselineMarkup] = useState(null);
  const [baselineSellInOut, setBaselineSellInOut] = useState(null);
  // The promo ML applies today (`application_status === 'active'`), null when none: the comparison's left side.
  const [applied, setApplied] = useState(null);
  const [message, setMessage] = useState(null);
  const [autoFailMessage, setAutoFailMessage] = useState(null);
  const [descartando, setDescartando] = useState(false);
  const [unavailable, setUnavailable] = useState(false);
  // Bumped after a clean apply that stays on the pub: re-reads the candidates.
  const [reloadToken, setReloadToken] = useState(0);
  const onUnavailableRef = useRef(onUnavailable);
  onUnavailableRef.current = onUnavailable;
  const onSuggestedRef = useRef(onSuggested);
  onSuggestedRef.current = onSuggested;

  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoading(true);
      setMessage(null);
      setAutoFailMessage(null);
      setUnavailable(false);
      try {
        let promoRes;
        let criteriosRes;
        let shownRes = null;
        try {
          [promoRes, criteriosRes, shownRes] = await Promise.all([
            promocionesAPI.getPromocionesItem(itemId),
            // Promise.resolve: unit mocks may be bare vi.fn() without .then.
            Promise.resolve(promocionesAPI.getHayMejoresCriterios(itemId)),
            tpArgs.length > 0 ? promocionesAPI.getPromocionesItem(itemId, ...tpArgs) : null,
          ]);
        } catch (err) {
          // Fail closed: never treat a failed criterios GET as "C1 off".
          if (!cancelled) {
            setMessage({
              tone: 'error',
              text: errorText(err, 'No se pudieron cargar las candidatas.'),
            });
            setUnavailable(true);
            onSuggestedRef.current?.([]);
          }
          return;
        }
        if (cancelled) return;
        const failText = promoRes?.data?.auto_fail_message;
        setAutoFailMessage(typeof failText === 'string' && failText.trim() ? failText.trim() : null);
        const promotions = promosDe(promoRes);
        const clave = (promo) => `${promo.promotion_type}:${promo.promotion_id}`;
        const shown = new Map(promosDe(shownRes).map((promo) => [clave(promo), promo]));
        // The same promo with the figures on show; without one of them there is no figure, never the other cost's.
        const mostrada = (promo) =>
          shownRes && promo
            ? { ...promo, nuestro_markup: null, markup_sell_in_out: null, sell_out_estado: null, ...shown.get(clave(promo)) }
            : promo;
        const criterios = criteriosRes?.data ?? {};
        // Activa ahora = ML-applied started (lowest price / application_status active).
        const statusQuoPromo = baselinePromo(promotions);
        let markup = statusQuoPromo?.nuestro_markup ?? null;
        let sellInOut = statusQuoPromo?.markup_sell_in_out ?? null;
        if (markup == null && baselinePrice != null && Number.isFinite(Number(baselinePrice))) {
          try {
            const res = await promocionesAPI.getMarkupParaPrecio(itemId, Number(baselinePrice));
            markup = res?.data?.nuestro_markup ?? null;
            sellInOut = res?.data?.markup_sell_in_out ?? null;
          } catch {
            // Soft-fail: UI already treats null markup as unavailable (no console — team rule).
            markup = null;
          }
        }
        if (cancelled) return;
        if (markup == null) {
          setUnavailable(true);
          // Nothing is suggested any more: no row in the Promos tab stays marked Sugerida.
          onSuggestedRef.current?.([]);
          onUnavailableRef.current?.();
          return;
        }
        let shownBaseline = { nuestro_markup: markup, markup_sell_in_out: sellInOut };
        if (shownRes) {
          shownBaseline =
            statusQuoPromo?.nuestro_markup != null
              ? mostrada(statusQuoPromo)
              : ((await promocionesAPI.getMarkupParaPrecio(itemId, Number(baselinePrice), ...tpArgs).catch(() => null))?.data ?? {});
          if (cancelled) return;
        }
        setBaselineMarkup(shownBaseline.nuestro_markup ?? null);
        setBaselineSellInOut(shownBaseline.markup_sell_in_out ?? null);
        // Same gate as baselinePromo: only a started + active row is "Promo aplicada".
        setApplied(
          mostrada(
            promotions.find((promo) => promo?.status === 'started' && promo?.application_status === 'active'),
          ) ?? null,
        );
        const comparePrice =
          statusQuoPromo != null ? Number(promoDisplayPrice(statusQuoPromo)) : Number(baselinePrice);
        let minRivalPrice = null;
        let c2BuscaGanar = false;
        let c2Inclusive = false;
        if (criterios.c2_activo) {
          try {
            const snapRes = await promocionesAPI.getCompetenciaCatalogo(itemId);
            const snapshot = snapRes?.data;
            if (!catalogSnapshotIsFresh(snapshot)) {
              // Stale/missing catalog → C2 inert (same as backend freshness gate).
              minRivalPrice = null;
              c2BuscaGanar = false;
            } else {
              // Full list or base data (price to win), same rules as the backend.
              ({ minRivalPrice, c2BuscaGanar, c2Inclusive } = c2DesdeSnapshot(
                snapshot,
                itemId,
                criterios.sellers_excluidos || [],
                comparePrice,
              ));
            }
          } catch {
            minRivalPrice = null;
            c2BuscaGanar = false;
          }
        }
        if (cancelled) return;
        const picked = pickMejoresCandidatas(promotions, {
          baselinePrice: comparePrice,
          // Compared like the backend flag (S5): with sell in / sell out only when both sides have it.
          baselineMarkup: markup,
          baselineSellInOut: sellInOut,
          c1Activo: Boolean(criterios.c1_activo),
          c1MarkupMin: criterios.c1_markup_min ?? null,
          c1MarkupMax: criterios.c1_markup_max ?? null,
          c2Activo: Boolean(criterios.c2_activo),
          c2SoloMarkupPositivo: criterios.c2_solo_markup_positivo !== false,
          c2BuscaGanar,
          minRivalPrice,
          c2Inclusive,
        });
        setSlots(
          hasPickedSlot(picked)
            ? Object.fromEntries(Object.entries(picked).map(([slot, promo]) => [slot, mostrada(promo)]))
            : null,
        );
        onSuggestedRef.current?.(slotEntries(picked).map(([, promo]) => promo.promotion_id));
      } catch (err) {
        if (!cancelled) {
          // Keep mounted with the error: do not call onUnavailable (MODO would unmount and hide it).
          setMessage({ tone: 'error', text: errorText(err, 'No se pudieron cargar las candidatas.') });
          setUnavailable(true);
          onSuggestedRef.current?.([]);
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [itemId, baselinePrice, reloadToken, tpArgs]);

  const discard = async () => {
    if (descartando) return;
    setDescartando(true);
    setMessage(null);
    try {
      await promocionesAPI.descartarHayMejores(itemId);
      onWritten?.();
      onDismissed?.();
    } catch (err) {
      setMessage({ tone: 'error', text: errorText(err, 'No se pudo descartar.') });
    } finally {
      setDescartando(false);
    }
  };

  return {
    loading,
    slots,
    baselineMarkup,
    baselineSellInOut,
    applied,
    unavailable,
    message,
    autoFailMessage,
    descartando,
    discard,
    bumpReload: () => setReloadToken((token) => token + 1),
  };
}
