import { useEffect } from 'react';
import { useLocation } from 'react-router-dom';
import { PWA_APPS, marcarApp } from '../pwaApps';

/** Keeps the page's tags on the right installable app (Fichaje or Pricing) when the route changes without a load. */
export default function PwaApp() {
  const { pathname } = useLocation();

  useEffect(() => {
    marcarApp(document, pathname, PWA_APPS);
  }, [pathname]);

  return null;
}
