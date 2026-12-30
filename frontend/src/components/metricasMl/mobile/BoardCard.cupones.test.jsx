import { describe, it, expect } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import BoardCard from './BoardCard';
import { formatSignedMoney } from '../../../utils/ventasMlTone';

// ml-coupon-campaigns S5b on the phone: an opened card shows the total with sell out and coupons and its markup.
const row = {
  key: '11',
  product_item_id: 11,
  title: 'Router AX55',
  sku: 'SKU-11',
  marca: 'TP-Link',
  publications_count: 0,
  units: 1,
  units_24h: 0,
  units_3d: 0,
  units_7d: 0,
  units_15d: 0,
  units_30d: 1,
  gross: 200,
  total_gauss: 30,
  markup_pct: 30,
  series_units_90d: [],
  alerts: [],
  cupones: { cupon_aportes: 10, total_gauss: 40, markup_pct: 40 },
};

const renderCard = (props) =>
  render(
    <BoardCard
      row={row}
      kind="product"
      canSeeMargin
      tpOn={false}
      tpSolo={false}
      expanded={new Set()}
      subRows={{}}
      onToggleExpand={() => {}}
      now={new Date('2026-09-30T18:00:00Z')}
      {...props}
    />,
  );

describe('BoardCard: con cupones', () => {
  it('shows the total with sell out and coupons and the markup with them once opened', async () => {
    renderCard();
    await userEvent.click(screen.getByRole('button', { expanded: false }));

    const card = within(screen.getByRole('article', { name: 'Router AX55' }));
    expect(card.getByText('Total c/ SO y cupones').nextElementSibling).toHaveTextContent(formatSignedMoney(40));
    expect(card.getByText('c/ SO y cupones').nextElementSibling).toHaveTextContent('40,0%');
  });

  it('shows none of it without the profit view', async () => {
    renderCard({ canSeeMargin: false });
    await userEvent.click(screen.getByRole('button', { expanded: false }));

    expect(screen.queryByText('Total c/ SO y cupones')).not.toBeInTheDocument();
  });
});
