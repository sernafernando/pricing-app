#!/usr/bin/env bash
# Installs the repo's cron files (deploy/cron.d/*) in /etc/cron.d. deploy.sh runs it as root after the migrations.
#
# Only deploy/cron.d. crontab_fixed.txt, deploy/nginx and the worker units are NOT installable: the server's versions
# are different on purpose (docs/RUNBOOKS.md, "Scheduled jobs").
#
# A file is replaced only when nobody edited it on the server: it must equal the copy kept from the last install, or,
# when there is no copy yet, hold only lines the repo also has. Otherwise it is left as it is and reported by line
# number, never by content: a line added by hand can hold a token.
#
# stdout: one `PROBLEM <file>: <what>` line per problem, for the deploy's final notice (file names only).
# stderr: the log for whoever runs the deploy.
# Exit: 0 all installed or already equal, 1 something was not installed. The deploy only warns.
# Environment (tests): CRON_DIR, CRON_BACKUP_DIR, CRON_OWNER.

set -uo pipefail

PROJECT_DIR=$(cd "$(dirname "$0")/.." && pwd)
CRON_DIR="${CRON_DIR:-/etc/cron.d}"
BACKUP_DIR="${CRON_BACKUP_DIR:-/var/backups/pricing-app-cron}"
OWNER="${CRON_OWNER:-root:root}"
problems=0

log() { echo "[CRON] $1" >&2; }
# problem <file> <what, for the final notice> <detail, for the log>
problem() {
  echo "PROBLEM $1: $2"
  echo "[CRON] PROBLEMA: $1: $3" >&2
  problems=1
}

# Prints what is wrong with a cron.d file; prints nothing when it is valid. Numeric schedules only, which is all the
# repo uses. cron skips a bad file in silence, so it has to be caught here.
cron_errors() {
  local file=$1 user users
  [ -z "$(tail -c1 "$file")" ] || echo "falta el salto de línea final"
  awk '
    function bad(field, lo, hi,    parts, n, i, p, r) {
      n = split(field, parts, ",")
      for (i = 1; i <= n; i++) {
        p = parts[i]
        if (p !~ /^(\*|[0-9]+|[0-9]+-[0-9]+)(\/[1-9][0-9]*)?$/) return 1
        sub(/\/.*/, "", p)
        if (p == "*") continue
        if (split(p, r, "-") == 1) r[2] = r[1]
        if (r[1] + 0 < lo || r[2] + 0 > hi || r[1] + 0 > r[2] + 0) return 1
      }
      return n == 0
    }
    /^[ \t]*(#|$)/ || /^[ \t]*[A-Za-z_][A-Za-z0-9_]*[ \t]*=/ { next }
    NF < 7 || bad($1, 0, 59) || bad($2, 0, 23) || bad($3, 1, 31) || bad($4, 1, 12) || bad($5, 0, 7) {
      print "línea " NR " inválida"
    }' "$file" || echo "no se pudo validar"
  users=$(awk '/^[ \t]*[0-9*]/ && NF > 6 { print $6 }' "$file" | sort -u) || echo "no se pudo validar"
  for user in $users; do
    getent passwd "$user" >/dev/null || echo "no existe el usuario $user"
  done
}

# Atomic: cron never reads half a file, and it ignores names with a dot, like the temporary one.
put() {
  local tmp="$2.tmp.$$"
  install -o "${OWNER%:*}" -g "${OWNER#*:}" -m "$3" "$1" "$tmp" && mv -f "$tmp" "$2" && return 0
  rm -f "$tmp"
  return 1
}

install_file() {
  local src=$1 name dest last errors edited
  name=$(basename "$src")
  dest="$CRON_DIR/$name"
  last="$BACKUP_DIR/$name.last"

  if ! [[ "$name" =~ ^[A-Za-z0-9_-]+$ ]]; then
    problem "$name" "SIN INSTALAR" "cron ignora los archivos con ese nombre, no se instala"
    return
  fi
  errors=$(cron_errors "$src")
  if [ -n "$errors" ]; then
    problem "$name" "SIN INSTALAR" "no se instala: ${errors//$'\n'/; }"
    return
  fi
  # The copies can hold a server-only secret.
  if ! (umask 077 && mkdir -p "$BACKUP_DIR"); then
    problem "$name" "SIN INSTALAR" "no se instala: no se pudo crear $BACKUP_DIR"
    return
  fi

  if [ ! -e "$dest" ] && [ -e "$last" ]; then
    problem "$name" "SIN INSTALAR" "fue sacado a mano de $CRON_DIR: no se vuelve a instalar (para reponerlo, borrar $last y redeployar)"
    return
  fi

  if [ -e "$dest" ] && ! cmp -s "$src" "$dest"; then
    if [ -e "$last" ]; then
      edited=no
      cmp -s "$last" "$dest" || edited=yes
    else
      last=$src
      edited=no
      grep -qvxFf "$src" "$dest" && edited=yes
    fi
    if [ "$edited" = yes ]; then
      problem "$name" "SIN INSTALAR (editado a mano en el server)" "fue editado a mano en el server: no se pisa, y los cambios del repo NO quedan instalados (líneas que no son del repo: $(grep -nvxFf "$last" "$dest" | cut -d: -f1 | paste -sd, | sed 's/^$/ninguna, faltan o cambiaron de orden/'))"
      return
    fi
    if ! put "$dest" "$BACKUP_DIR/$name.$(date +%Y%m%d-%H%M%S)" 0600; then
      problem "$name" "SIN INSTALAR" "no se instala: no se pudo guardar la copia anterior"
      return
    fi
  fi

  if ! cmp -s "$src" "$dest" || [ "$(stat -c '%U:%G %a' "$dest")" != "$OWNER 644" ]; then
    # Both sides are repo text here, so printing the lines cannot leak anything.
    [ ! -e "$dest" ] || diff "$dest" "$src" | sed -nE 's/^</  -/p; s/^>/  +/p' >&2
    if ! put "$src" "$dest" 0644; then
      problem "$name" "SIN INSTALAR" "no se pudo escribir $dest"
      return
    fi
    log "instalado $dest"
  fi
  put "$src" "$BACKUP_DIR/$name.last" 0600 || problem "$name" "instalado, pero sin su copia" "no se pudo guardar la copia de lo instalado"
}

for file in "$PROJECT_DIR"/deploy/cron.d/*; do
  [ -f "$file" ] && install_file "$file"
done

# Jobs of this app that live only on the server: reported, never touched.
for file in "$CRON_DIR"/*; do
  [ -f "$file" ] && [ ! -e "$PROJECT_DIR/deploy/cron.d/$(basename "$file")" ] || continue
  if [ -e "$BACKUP_DIR/$(basename "$file").last" ]; then
    problem "$(basename "$file")" "retirado del repo, pero SIGUE CORRIENDO" "ya no está en deploy/cron.d pero sigue corriendo en el server: borrarlo a mano, junto con su copia .last de $BACKUP_DIR"
    continue
  fi
  grep -qF "$PROJECT_DIR" "$file" || continue
  log "$file no está en deploy/cron.d ($(grep -cE '^[[:space:]]*[0-9*@]' "$file") jobs): no se toca, sus cambios se instalan a mano"
done

exit "$problems"
