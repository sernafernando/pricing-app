import { create } from 'zustand';
import axios from 'axios';
import { authAPI, registerAuthFailureHandler } from '../services/api';
import { reiniciarMenuPersonal } from './menuPersonalStore';

// --- Proactive Token Refresh ---
// En vez de esperar a que un request falle con 401, decodificamos el JWT
// y programamos un refresh ANTES de que expire. El usuario nunca ve nada.

let refreshTimer = null;

function getTokenExpiry(token) {
  try {
    const payload = JSON.parse(atob(token.split('.')[1]));
    return payload.exp ? payload.exp * 1000 : null; // ms
  } catch {
    return null;
  }
}

function scheduleProactiveRefresh(accessToken, doRefresh) {
  // Limpiar timer anterior
  if (refreshTimer) {
    clearTimeout(refreshTimer);
    refreshTimer = null;
  }

  const expiry = getTokenExpiry(accessToken);
  if (!expiry) return;

  // Refreshear cuando quede el 20% del tiempo restante
  // Ej: token de 30min → refreshea a los 24min (quedan 6min de margen)
  const now = Date.now();
  const timeLeft = expiry - now;
  const refreshAt = Math.max(timeLeft * 0.8, 10_000); // mínimo 10s

  refreshTimer = setTimeout(() => {
    doRefresh();
  }, refreshAt);
}

async function silentRefresh(set, get) {
  const refreshToken = localStorage.getItem('refresh_token');
  if (!refreshToken) return;

  try {
    const { data } = await axios.post(
      `${import.meta.env.VITE_API_URL}/auth/refresh`,
      { refresh_token: refreshToken }
    );
    const newToken = data.access_token;
    localStorage.setItem('token', newToken);
    if (data.refresh_token) {
      // Backend rota el refresh_token en cada /auth/refresh; persistir el nuevo.
      localStorage.setItem('refresh_token', data.refresh_token);
    }
    set({ token: newToken });

    // Programar el próximo refresh
    scheduleProactiveRefresh(newToken, () => silentRefresh(set, get));
  } catch {
    // Si el refresh token expiró, no hacemos nada agresivo acá.
    // El interceptor de api.js se va a encargar cuando el usuario
    // haga su próximo request.
  }
}

// Same key as BRAND_STORAGE_KEY in contexts/ThemeContext.jsx (not imported:
// ThemeContext -> PermisosContext -> authStore would be a cycle). The stored
// brand belongs to the user who logged out, so it must not paint the next one.
const BRAND_STORAGE_KEY = 'brand';

const clearStoredBrand = () => {
  try {
    localStorage.removeItem(BRAND_STORAGE_KEY);
  } catch {
    // Storage blocked: nothing was stored either.
  }
  document.documentElement.removeAttribute('data-brand');
};

export const useAuthStore = create((set, get) => {
  // Registrar el handler de auth failure para que api.js pueda
  // triggear un logout limpio sin recargar la página
  registerAuthFailureHandler(() => {
    if (refreshTimer) {
      clearTimeout(refreshTimer);
      refreshTimer = null;
    }
    clearStoredBrand();
    reiniciarMenuPersonal();
    set({ token: null, user: null, isAuthenticated: false });
  });

  return {
    user: null,
    token: localStorage.getItem('token'),
    isAuthenticated: false,
    loggedOut: false, // the user closed the session, it did not expire (mailComposeStore tells them apart)

    login: async (username, password) => {
      try {
        const response = await authAPI.login(username, password);
        const { access_token, refresh_token, usuario } = response.data;

        localStorage.setItem('token', access_token);
        localStorage.setItem('refresh_token', refresh_token);
        // The personal menu read so far belonged to the previous session, if any.
        reiniciarMenuPersonal();
        set({ token: access_token, user: usuario, isAuthenticated: true, loggedOut: false });

        // Arrancar proactive refresh
        scheduleProactiveRefresh(access_token, () => silentRefresh(set, get));

        return { success: true };
      } catch (error) {
        return {
          success: false,
          error: error.response?.data?.error?.message || error.response?.data?.detail || 'Error al iniciar sesión',
        };
      }
    },

    logout: async () => {
      const refreshToken = localStorage.getItem('refresh_token');
      if (refreshToken) {
        try {
          // Raw axios (no la instancia `api`): el logout se autoriza con el
          // refresh_token del body, no con el access token del interceptor.
          await axios.post(
            `${import.meta.env.VITE_API_URL}/auth/logout`,
            { refresh_token: refreshToken }
          );
        } catch {
          // Best-effort: un logout fallido/bloqueado nunca debe trabar
          // al usuario dentro de la sesión. Igual limpiamos el estado local.
        }
      }
      if (refreshTimer) {
        clearTimeout(refreshTimer);
        refreshTimer = null;
      }
      localStorage.removeItem('token');
      localStorage.removeItem('refresh_token');
      clearStoredBrand();
      reiniciarMenuPersonal();
      set({ token: null, user: null, isAuthenticated: false, loggedOut: true });
    },

    checkAuth: async () => {
      try {
        const response = await authAPI.me();
        set({ user: response.data, isAuthenticated: true });

        // Si checkAuth pasa, el token es válido → programar proactive refresh
        const token = localStorage.getItem('token');
        if (token) {
          scheduleProactiveRefresh(token, () => silentRefresh(set, get));
        }
      } catch {
        localStorage.removeItem('token');
        localStorage.removeItem('refresh_token');
        clearStoredBrand();
        set({ token: null, user: null, isAuthenticated: false });
      }
    },
  };
});
