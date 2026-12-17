// Punch display for RRHH Horarios. Times are Buenos Aires times: the API returns instants with their offset.
const TZ = 'America/Argentina/Buenos_Aires';

export const formatFichadaDate = (ts) => {
  if (!ts) return '-';
  return new Date(ts).toLocaleDateString('es-AR', {
    day: '2-digit', month: '2-digit', year: 'numeric', timeZone: TZ,
  });
};

export const formatFichadaTime = (ts) => {
  if (!ts) return '-';
  return new Date(ts).toLocaleTimeString('es-AR', {
    hour: '2-digit', minute: '2-digit', hour12: false, timeZone: TZ,
  });
};

// The punch's role in its work day (owner rule): first = entrada, last = salida, the ones in between do not count.
export const rolDeFichada = (f) => {
  const rol = f.rol || f.tipo;
  return { rol, label: rol === 'intermedia' ? 'intermedia, no computa' : rol };
};
