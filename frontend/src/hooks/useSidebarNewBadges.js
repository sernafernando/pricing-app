import { useEffect, useState } from 'react';
import { businessToday } from '../utils/dateRangePresets';

const BADGE_DAYS = 14;
const visitId = (item) => `${item.newSince}:${item.path}`;

function isNew(item, today) {
  if (!item.newSince) return false;
  const release = new Date(`${item.newSince}T00:00:00`);
  const expires = new Date(release);
  expires.setDate(expires.getDate() + BADGE_DAYS);
  return release <= today && today < expires;
}

function readVisits(key) {
  try {
    const entries = JSON.parse(localStorage.getItem(key));
    return Array.isArray(entries) ? entries.filter((entry) => typeof entry === 'string') : [];
  } catch {
    return [];
  }
}

export function useSidebarNewBadges(userId, currentItem) {
  const key = userId == null ? null : `sidebar:new-visits:${userId}`;
  const [visits, setVisits] = useState(() => ({ key, entries: key ? readVisits(key) : [] }));
  const [, setClock] = useState(0);
  const today = businessToday();
  const opened = currentItem && isNew(currentItem, today) ? visitId(currentItem) : null;

  useEffect(() => {
    // Recheck expiry in a tab left open overnight, without relying on a route change.
    const refresh = () => setClock((clock) => clock + 1);
    const timer = window.setInterval(refresh, 60_000);
    window.addEventListener('focus', refresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('focus', refresh);
    };
  }, []);

  useEffect(() => {
    if (!key) return;
    const entries = readVisits(key);
    if (opened && !entries.includes(opened)) {
      entries.push(opened);
      try {
        localStorage.setItem(key, JSON.stringify(entries));
      } catch {
        // Still soften the current badge when browser storage is unavailable.
      }
    }
    setVisits({ key, entries });
  }, [key, opened]);

  return (item) => {
    if (!isNew(item, today)) return null;
    const visited = key && (opened === visitId(item) || (visits.key === key && visits.entries.includes(visitId(item))));
    return visited ? 'visited' : 'unvisited';
  };
}
