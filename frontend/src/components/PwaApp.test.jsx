import { describe, it, expect, afterEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Link } from 'react-router-dom';
import PwaApp from './PwaApp';

afterEach(() => {
  document.head.innerHTML = '';
});

describe('PwaApp', () => {
  it('changes the app the page offers when the route changes without a load', async () => {
    document.head.innerHTML = `
      <link rel="manifest" href="/pricing.webmanifest"><link rel="apple-touch-icon" href="/pricing-apple-180.png">
      <meta name="apple-mobile-web-app-title" content="Pricing"><title>Pricing</title>`;
    const manifest = () => document.querySelector('link[rel="manifest"]').getAttribute('href');
    render(
      <MemoryRouter initialEntries={['/productos']}>
        <PwaApp />
        <Link to="/fichaje">ir a fichaje</Link>
        <Link to="/">volver</Link>
      </MemoryRouter>
    );
    expect(manifest()).toBe('/pricing.webmanifest');
    await userEvent.click(screen.getByText('ir a fichaje'));
    expect(manifest()).toBe('/manifest.webmanifest');
    await userEvent.click(screen.getByText('volver'));
    expect(manifest()).toBe('/pricing.webmanifest');
  });
});
