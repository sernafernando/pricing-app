import { useState, useEffect, useRef } from 'react';
import { ArrowLeft, Lock } from 'lucide-react';
import api from '../services/api';
import adminStyles from '../pages/Admin.module.css';
import PermisosPorPantalla from './permisos/PermisosPorPantalla';
import PermisosPorPermiso from './permisos/PermisosPorPermiso';
import ListaUsuarios from './permisos/ListaUsuarios';
import AvatarIniciales from './permisos/AvatarIniciales';
import ModalUsuario from './permisos/ModalUsuario';
import RolesAdicionales from './permisos/RolesAdicionales';
import VendedorGbp from './permisos/VendedorGbp';
import SuscripcionesNotificaciones from './notificaciones/SuscripcionesNotificaciones';
import { SegmentedControl, StatusPill } from './kit';
import { contarOverrides } from '../registry/permisosAcceso';
import styles from './PanelPermisos.module.css';

const VISTAS = [
  { value: 'pantalla', label: 'Por pantalla' },
  { value: 'permiso', label: 'Por permiso' },
];

export default function PanelPermisos() {
  const [usuarios, setUsuarios] = useState([]);
  const [roles, setRoles] = useState([]);
  // False until `/roles` answered with a list: additional roles stay read-only.
  const [rolesCargados, setRolesCargados] = useState(false);
  const [usuarioSeleccionado, setUsuarioSeleccionado] = useState(null);
  const [permisosUsuario, setPermisosUsuario] = useState(null);
  const [, setCatalogo] = useState({});
  const [loading, setLoading] = useState(true);
  const [guardando, setGuardando] = useState(false);
  const [mensaje, setMensaje] = useState(null);
  const [usuarioActual, setUsuarioActual] = useState(null);
  // Permissions view; kept while switching users.
  const [vista, setVista] = useState('pantalla');
  // Phone layout only: which pane is on screen ('lista' or 'detalle'). CSS reads
  // it under the phone breakpoint; desktop always shows both columns.
  const [vistaMovil, setVistaMovil] = useState('lista');
  const columnaUsuariosRef = useRef(null);
  const columnaDetalleRef = useRef(null);
  const nombreDetalleRef = useRef(null);
  // Set by "← Usuarios": the next switch to the list returns focus to the row.
  const volverAListaRef = useRef(false);
  // In-flight override per user ({ [usuarioId]: codigo }), owned here so the
  // one-action-at-a-time lock survives switching between views.
  const [overridesEnCurso, setOverridesEnCurso] = useState({});
  // Id of the user whose permissions are on screen: a late reload for a
  // previously selected user must not overwrite the current one.
  const usuarioSeleccionadoIdRef = useRef(null);
  // Generation of the latest permissions request: only the newest response is
  // applied, so a late answer to an older request (same or another user)
  // never overwrites a newer one.
  const cargaPermisosRef = useRef(0);
  // Pending auto-clear of a success message from the permissions view: a newer
  // message cancels it, so an old timer never wipes a later error.
  const mensajeTimerRef = useRef(null);

  // Create/edit user dialog: null when closed, else { modo, inicial }.
  const [modalUsuario, setModalUsuario] = useState(null);

  // Estado para cambiar password
  const [cambiandoPassword, setCambiandoPassword] = useState(false);
  const [nuevaPassword, setNuevaPassword] = useState('');



  useEffect(() => {
    cargarDatos();
  }, []);

  const cargarDatos = async () => {
    try {
      const [usuariosRes, catalogoRes, rolesRes, meRes] = await Promise.all([
        api.get('/usuarios'),
        api.get('/permisos/catalogo'),
        api.get('/roles'),
        api.get('/auth/me')
      ]);

      const currentUser = meRes.data;
      setUsuarioActual(currentUser);

      // Filtrar usuarios según rol del usuario actual
      let usuariosFiltrados = Array.isArray(usuariosRes.data) ? usuariosRes.data : [];
      if (currentUser.rol !== 'SUPERADMIN') {
        usuariosFiltrados = usuariosFiltrados.filter(u => u.rol !== 'SUPERADMIN');
      }

      setUsuarios(usuariosFiltrados);
      setCatalogo(catalogoRes.data || {});
      setRoles(rolesRes.data || []);
      setRolesCargados(Array.isArray(rolesRes.data));
    } catch (error) {
      setMensaje({ tipo: 'error', texto: `Error al cargar datos: ${error.response?.data?.detail || error.message}` });
    } finally {
      setLoading(false);
    }
  };

  // `mostrarDetalle`: a pick from the list, which on a phone switches to the
  // detail together with the selection itself (a reselect after a save does not).
  const seleccionarUsuario = async (usuario, { mostrarDetalle = false } = {}) => {
    setUsuarioSeleccionado(usuario);
    if (mostrarDetalle) setVistaMovil('detalle');
    usuarioSeleccionadoIdRef.current = usuario.id;
    setPermisosUsuario(null);
    setCambiandoPassword(false);

    try {
      await cargarPermisos(usuario.id);
    } catch {
      setMensaje({ tipo: 'error', texto: 'Error al cargar permisos del usuario' });
    }
  };

  // Fetches a user's permissions and applies them only if no newer request
  // started meanwhile. A reload for a user who is no longer selected (it can
  // start after the admin switched users) is skipped; a switch during a
  // request always starts a newer one, so the generation check covers it.
  // Rejects on a failed request so callers report it.
  const cargarPermisos = async (usuarioId) => {
    if (usuarioSeleccionadoIdRef.current !== usuarioId) return;
    const generacion = ++cargaPermisosRef.current;
    const res = await api.get(`/permisos/usuario/${usuarioId}`);
    if (generacion === cargaPermisosRef.current) setPermisosUsuario(res.data);
  };

  const crearUsuario = async (formUsuario) => {
    if (!formUsuario.username || !formUsuario.nombre || !formUsuario.password) {
      setMensaje({ tipo: 'error', texto: 'Username, nombre y contraseña son requeridos' });
      return;
    }

    setGuardando(true);
    try {
      // Buscar el rol seleccionado para obtener el código
      const rolSeleccionado = roles.find(r => r.id === formUsuario.rol_id);

      await api.post('/usuarios', {
        username: formUsuario.username,
        email: formUsuario.email || null,
        nombre: formUsuario.nombre,
        password: formUsuario.password,
        rol: rolSeleccionado?.codigo || 'VENTAS',
        rol_id: formUsuario.rol_id
      });

      mostrarMensajeTemporal({ tipo: 'success', texto: 'Usuario creado correctamente' });
      setModalUsuario(null);
      cargarDatos();
    } catch (error) {
      setMensaje({ tipo: 'error', texto: error.response?.data?.detail || 'Error al crear usuario' });
    } finally {
      setGuardando(false);
    }
  };

  const actualizarUsuario = async (formUsuario) => {
    if (!usuarioSeleccionado) return;

    setGuardando(true);
    try {
      const cambios = {};
      if (formUsuario.username) cambios.username = formUsuario.username;
      if (formUsuario.email !== undefined) cambios.email = formUsuario.email || null;
      if (formUsuario.nombre) cambios.nombre = formUsuario.nombre;
      if (formUsuario.rol_id) {
        const rolSeleccionado = roles.find(r => r.id === formUsuario.rol_id);
        cambios.rol = rolSeleccionado?.codigo;
        cambios.rol_id = formUsuario.rol_id;
      }

      await api.patch(`/usuarios/${usuarioSeleccionado.id}`, cambios);

      setMensaje({ tipo: 'success', texto: 'Usuario actualizado correctamente' });
      setModalUsuario(null);
      cargarDatos();
      // Recargar permisos del usuario
      setTimeout(() => {
        seleccionarUsuario({ ...usuarioSeleccionado, ...cambios });
        setMensaje(null);
      }, 500);
    } catch (error) {
      setMensaje({ tipo: 'error', texto: error.response?.data?.detail || 'Error al actualizar usuario' });
    } finally {
      setGuardando(false);
    }
  };

  const cambiarPassword = async () => {
    if (!usuarioSeleccionado || !nuevaPassword) {
      setMensaje({ tipo: 'error', texto: 'Ingresa la nueva contraseña' });
      return;
    }

    setGuardando(true);
    try {
      await api.patch(`/usuarios/${usuarioSeleccionado.id}/password`, {
        nueva_password: nuevaPassword
      });

      setMensaje({ tipo: 'success', texto: 'Contraseña actualizada correctamente' });
      setCambiandoPassword(false);
      setNuevaPassword('');
      setTimeout(() => setMensaje(null), 3000);
    } catch (error) {
      setMensaje({ tipo: 'error', texto: error.response?.data?.detail || 'Error al cambiar contraseña' });
    } finally {
      setGuardando(false);
    }
  };

  const toggleUsuarioActivo = async () => {
    if (!usuarioSeleccionado) return;

    setGuardando(true);
    try {
      await api.patch(`/usuarios/${usuarioSeleccionado.id}`, {
        activo: !usuarioSeleccionado.activo
      });

      setMensaje({ tipo: 'success', texto: usuarioSeleccionado.activo ? 'Usuario desactivado' : 'Usuario activado' });
      cargarDatos();
      setUsuarioSeleccionado({ ...usuarioSeleccionado, activo: !usuarioSeleccionado.activo });
      setTimeout(() => setMensaje(null), 3000);
    } catch (error) {
      setMensaje({ tipo: 'error', texto: error.response?.data?.detail || 'Error al cambiar estado' });
    } finally {
      setGuardando(false);
    }
  };

  // Reloads the selected user's permissions in place (no loading flash), so the
  // permissions view keeps its search, filter and expanded rows after an override.
  const recargarPermisosUsuario = (usuarioId) => cargarPermisos(usuarioId);

  const mostrarMensajeTemporal = (nuevoMensaje) => {
    clearTimeout(mensajeTimerRef.current);
    mensajeTimerRef.current = null;
    setMensaje(nuevoMensaje);
    if (nuevoMensaje.tipo === 'success') {
      mensajeTimerRef.current = setTimeout(() => {
        mensajeTimerRef.current = null;
        setMensaje(null);
      }, 2000);
    }
  };

  useEffect(() => () => clearTimeout(mensajeTimerRef.current), []);

  // Phone (CSS shows one pane at a time): the pane that just appeared takes the
  // focus, which would otherwise stay on a control that was hidden. Picking a
  // user moves it to the user's name (and scrolls the detail into view if the
  // pick left the page past its top); "← Usuarios" moves it back to the user's
  // row. On desktop both columns show and nothing moves.
  const usuarioSeleccionadoId = usuarioSeleccionado?.id;
  useEffect(() => {
    const lista = columnaUsuariosRef.current;
    const detalle = columnaDetalleRef.current;
    if (!usuarioSeleccionadoId || !lista || !detalle) return;
    if (vistaMovil === 'lista') {
      if (!volverAListaRef.current) return;
      volverAListaRef.current = false;
      if (window.getComputedStyle(detalle).display !== 'none') return;
      // Missing when the list search hides the selected user: the search box then.
      (lista.querySelector('[aria-pressed="true"]') ?? lista.querySelector('input'))?.focus();
      return;
    }
    if (window.getComputedStyle(lista).display !== 'none') return;
    nombreDetalleRef.current?.focus({ preventScroll: true });
    if (detalle.getBoundingClientRect().top < 0) detalle.scrollIntoView({ block: 'start' });
  }, [vistaMovil, usuarioSeleccionadoId]);

  // Messages from the permissions view belong to the user they were raised
  // for: a success that lands after switching users is dropped so it never
  // shows over someone else's permissions. Errors still show (a failed change
  // must not go unnoticed).
  const mostrarMensajeDeUsuario = (usuarioId, nuevoMensaje) => {
    if (nuevoMensaje.tipo === 'success' && usuarioSeleccionadoIdRef.current !== usuarioId) return;
    mostrarMensajeTemporal(nuevoMensaje);
  };

  // A message raised before opening the dialog must not show up inside it,
  // and its pending timer must not clear an error raised inside the dialog.
  const abrirModalUsuario = (modo, inicial) => {
    clearTimeout(mensajeTimerRef.current);
    mensajeTimerRef.current = null;
    setMensaje(null);
    setModalUsuario({ modo, inicial });
  };

  const iniciarCreacion = () =>
    abrirModalUsuario('crear', {
      username: '',
      email: '',
      nombre: '',
      password: '',
      rol_id: roles.find(r => r.codigo === 'VENTAS')?.id
    });

  const iniciarEdicion = () => {
    if (!usuarioSeleccionado) return;
    abrirModalUsuario('editar', {
      username: usuarioSeleccionado.username,
      email: usuarioSeleccionado.email || '',
      nombre: usuarioSeleccionado.nombre,
      rol_id: usuarioSeleccionado.rol_id || roles.find(r => r.codigo === usuarioSeleccionado.rol)?.id
    });
  };

  // Same guard as the backend: by the viewer's PRIMARY role. A SUPERADMIN
  // target already has every permission, so additional roles add nothing.
  const puedeEditarRolesAdicionales =
    ['ADMIN', 'SUPERADMIN'].includes(usuarioActual?.rol) && usuarioSeleccionado?.rol !== 'SUPERADMIN';

  const rolesAsignables = roles.filter(r => usuarioActual?.rol === 'SUPERADMIN' || r.codigo !== 'SUPERADMIN');
  // While the dialog is open its errors show inside it, not behind the overlay.
  const errorModal = modalUsuario && mensaje?.tipo === 'error' ? mensaje.texto : null;

  // Overrides are only known for the user whose permissions are loaded.
  const overridesSeleccionado =
    permisosUsuario && permisosUsuario.usuario_id === usuarioSeleccionado?.id
      ? contarOverrides(permisosUsuario.permisos_detallados)
      : null;

  // Both permission views share the same data and override contract.
  const propsVista = usuarioSeleccionado && {
    usuarioId: usuarioSeleccionado.id,
    permisosUsuario,
    onActualizado: () => recargarPermisosUsuario(usuarioSeleccionado.id),
    onMensaje: (nuevoMensaje) => mostrarMensajeDeUsuario(usuarioSeleccionado.id, nuevoMensaje),
    bloqueo: {
      enCurso: overridesEnCurso[usuarioSeleccionado.id] ?? null,
      setEnCurso: (codigo) =>
        setOverridesEnCurso((prev) => ({ ...prev, [usuarioSeleccionado.id]: codigo })),
    },
  };

  if (loading) {
    return (
      <div className={styles.section}>
        <div style={{ textAlign: 'center', padding: '40px' }}>
          Cargando usuarios y permisos...
        </div>
      </div>
    );
  }

  return (
    <div>
      {mensaje && !errorModal && (
        <div style={{
          padding: '12px 16px',
          marginBottom: '16px',
          borderRadius: '8px',
          background: mensaje.tipo === 'success' ? 'var(--success-bg)' : 'var(--error-bg)',
          color: mensaje.tipo === 'success' ? 'var(--success-text)' : 'var(--error-text)',
          fontWeight: '500'
        }}>
          {mensaje.texto}
        </div>
      )}

      <div className={styles.layout} data-vista-movil={usuarioSeleccionado ? vistaMovil : 'lista'}>
        {/* Panel izquierdo: Lista de usuarios */}
        <div ref={columnaUsuariosRef} className={`${adminStyles.section} ${styles.columnaUsuarios}`}>
          <div className={styles.columnaHeader}>
            <h3 className={styles.columnaTitulo}>Usuarios del sistema</h3>
            <button onClick={iniciarCreacion} className="btn-tesla outline-subtle-primary sm">
              + Nuevo Usuario
            </button>
          </div>

          <ListaUsuarios
            usuarios={usuarios}
            seleccionadoId={usuarioSeleccionado?.id}
            overridesSeleccionado={overridesSeleccionado}
            onSeleccionar={(usuario) => seleccionarUsuario(usuario, { mostrarDetalle: true })}
          />
        </div>

        {/* Panel derecho: Detalles y permisos */}
        <div ref={columnaDetalleRef} className={`${adminStyles.section} ${styles.columnaDetalle}`}>
          {usuarioSeleccionado ? (
            <>
              {/* Shown only on a phone, where the list and the detail are separate panes. */}
              <button
                type="button"
                className={styles.volverLista}
                onClick={() => {
                  volverAListaRef.current = true;
                  setVistaMovil('lista');
                }}
                aria-label="Volver a la lista de usuarios"
              >
                <ArrowLeft size={16} aria-hidden="true" />
                Usuarios
              </button>
              {/* Header sticky con info del usuario */}
              <section className={styles.detalleHeader} aria-label="Usuario seleccionado">
                {/* Info del usuario y acciones */}
                <div className={styles.detalleHeaderFila}>
                  <div className={styles.detalleHeaderInfo}>
                    <div className={styles.usuarioHeader}>
                      <AvatarIniciales nombre={usuarioSeleccionado.nombre} className={styles.avatar} />
                      <div className={styles.usuarioDatos}>
                        <div className={styles.usuarioLinea}>
                          <h3 ref={nombreDetalleRef} tabIndex={-1} className={styles.usuarioNombre}>
                            {usuarioSeleccionado.nombre}
                          </h3>
                          <StatusPill tone={(permisosUsuario?.rol || usuarioSeleccionado.rol) === 'SUPERADMIN' ? 'warning' : 'info'}>
                            {permisosUsuario?.rol || usuarioSeleccionado.rol}
                          </StatusPill>
                        </div>
                        <div className={styles.usuarioMeta}>
                          {usuarioSeleccionado.username && <span>@{usuarioSeleccionado.username}</span>}
                          {usuarioSeleccionado.email && <span>{usuarioSeleccionado.email}</span>}
                          <StatusPill tone={usuarioSeleccionado.activo ? 'success' : 'danger'} variant="soft" dot>
                            {usuarioSeleccionado.activo ? 'Activo' : 'Inactivo'}
                          </StatusPill>
                        </div>
                      </div>
                    </div>
                  </div>

                  {/* Botones de acción */}
                  <div className={styles.usuarioAcciones}>
                    <button onClick={iniciarEdicion} className="btn-tesla outline-subtle-primary sm">
                      Editar
                    </button>
                    <button
                      onClick={() => setCambiandoPassword(!cambiandoPassword)}
                      className="btn-tesla outline-subtle-primary sm"
                    >
                      Password
                    </button>
                    <button
                      onClick={toggleUsuarioActivo}
                      disabled={guardando}
                      className={`btn-tesla sm ${usuarioSeleccionado.activo ? 'outline-subtle-danger' : 'outline-subtle-success'}`}
                    >
                      {usuarioSeleccionado.activo ? 'Desactivar' : 'Activar'}
                    </button>
                  </div>
                </div>

                {/* Form cambiar password */}
                {cambiandoPassword && (
                  <div style={{
                    background: 'var(--bg-secondary)',
                    padding: '12px',
                    borderRadius: '6px',
                    marginBottom: '12px',
                    display: 'flex',
                    gap: '8px',
                    alignItems: 'center'
                  }}>
                    <input
                      type="password"
                      placeholder="Nueva contraseña"
                      value={nuevaPassword}
                      onChange={(e) => setNuevaPassword(e.target.value)}
                      style={{
                        flex: 1,
                        padding: '8px',
                        borderRadius: '4px',
                        border: '1px solid var(--border-secondary)',
                        background: 'var(--bg-primary)',
                        color: 'var(--text-primary)'
                      }}
                    />
                    <button
                      onClick={cambiarPassword}
                      disabled={guardando || !nuevaPassword}
                      className="btn-tesla outline-subtle-success"
                    >
                      Cambiar
                    </button>
                    <button
                      onClick={() => {
                        setCambiandoPassword(false);
                        setNuevaPassword('');
                      }}
                      className="btn-tesla ghost"
                    >
                      Cancelar
                    </button>
                  </div>
                )}

                <VendedorGbp
                  key={`vendedor:${usuarioSeleccionado.id}`}
                  usuario={usuarioSeleccionado}
                  onGuardado={(guardado) => {
                    const cambio = { sm_id: guardado.sm_id, vendedor: guardado.vendedor };
                    setUsuarios((prev) => prev.map((u) => (u.id === guardado.id ? { ...u, ...cambio } : u)));
                    setUsuarioSeleccionado((prev) => (prev?.id === guardado.id ? { ...prev, ...cambio } : prev));
                  }}
                />

                {puedeEditarRolesAdicionales && (
                  <RolesAdicionales
                    key={`${usuarioSeleccionado.id}:${usuarioSeleccionado.rol}`}
                    usuarioId={usuarioSeleccionado.id}
                    roles={rolesCargados ? roles : null}
                    onGuardado={() => {
                      mostrarMensajeDeUsuario(usuarioSeleccionado.id, {
                        tipo: 'success',
                        texto: 'Roles adicionales actualizados',
                      });
                      // The save itself succeeded: a failed reload only matters
                      // while that user is still on screen.
                      const usuarioId = usuarioSeleccionado.id;
                      recargarPermisosUsuario(usuarioId).catch(() => {
                        if (usuarioSeleccionadoIdRef.current !== usuarioId) return;
                        mostrarMensajeTemporal({ tipo: 'error', texto: 'Error al recargar permisos del usuario' });
                      });
                    }}
                  />
                )}
              </section>

              {/* Lista de permisos */}
              {!permisosUsuario ? (
                <div className={styles.emptyState}>
                  <div className={styles.emptyIcon}><Lock size={24} /></div>
                  <div className={styles.emptyMessage}>Cargando permisos...</div>
                </div>
              ) : (
                <>
                  <div className={styles.vistaSelector}>
                    <SegmentedControl label="Ver permisos" options={VISTAS} value={vista} onChange={setVista} />
                  </div>
                  {vista === 'permiso' ? (
                    <PermisosPorPermiso key={usuarioSeleccionado.id} {...propsVista} />
                  ) : (
                    <PermisosPorPantalla key={usuarioSeleccionado.id} {...propsVista} />
                  )}
                </>
              )}
              <div className={styles.notificaciones}>
                <SuscripcionesNotificaciones
                  key={`notif:${usuarioSeleccionado.id}`}
                  usuarioId={usuarioSeleccionado.id}
                  titulo="Notificaciones que recibe"
                />
              </div>
            </>
          ) : (
            <div style={{ textAlign: 'center', padding: '60px 20px', color: 'var(--text-secondary)' }}>
              <p style={{ fontSize: '16px' }}>Selecciona un usuario para ver y editar sus datos y permisos</p>
            </div>
          )}
        </div>
      </div>

      {modalUsuario && (
        <ModalUsuario
          modo={modalUsuario.modo}
          inicial={modalUsuario.inicial}
          usuarioId={modalUsuario.modo === 'editar' ? usuarioSeleccionado?.id : undefined}
          roles={rolesAsignables}
          guardando={guardando}
          error={errorModal}
          onGuardar={modalUsuario.modo === 'crear' ? crearUsuario : actualizarUsuario}
          onCerrar={() => {
            // Closing mid-save would let the pending response close or fill a reopened modal.
            if (guardando) return;
            setModalUsuario(null);
            setMensaje(null);
          }}
        />
      )}
    </div>
  );
}
