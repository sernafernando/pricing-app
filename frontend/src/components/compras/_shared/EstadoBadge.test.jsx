import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import EstadoBadge from './EstadoBadge';

describe('EstadoBadge pedido payment axis', () => {
  it('shows Pagado for controlado when pagado_en is set and saldo is 0', () => {
    render(
      <EstadoBadge
        variant="pedido"
        estado="controlado"
        pagadoEn="2026-12-01T12:00:00Z"
        saldo={0}
      />,
    );
    expect(screen.getByText('Pagado')).toBeInTheDocument();
  });

  it('shows Parcial for controlado when pagado_en is set and saldo remains', () => {
    render(
      <EstadoBadge
        variant="pedido"
        estado="controlado"
        pagadoEn="2026-12-01T12:00:00Z"
        saldo={150}
      />,
    );
    expect(screen.getByText('Parcial')).toBeInTheDocument();
  });

  it('shows Cuenta corriente for unpaid controlado (Proceso owns Controlado)', () => {
    render(<EstadoBadge variant="pedido" estado="controlado" />);
    expect(screen.getByText('Cuenta corriente')).toBeInTheDocument();
  });

  it('still maps pagado_parcial + saldo 0 to Pagado', () => {
    render(<EstadoBadge variant="pedido" estado="pagado_parcial" saldo={0} />);
    expect(screen.getByText('Pagado')).toBeInTheDocument();
  });
});
