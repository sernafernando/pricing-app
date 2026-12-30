import { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { ChevronRight, Home } from 'lucide-react';
import styles from './SidebarSection.module.css';

export default function SidebarSection({ 
  title, 
  icon: Icon, 
  items, 
  defaultOpen = false, 
  isExpanded = true,
  currentPath,
  forceOpen = false,
  onItemClick,
  newBadgeState,
  // Personal menu (ODD menu-personal): the chosen home page, and the edit mode where each entry is a choice.
  inicio = null,
  editando = false,
  ocultos,
  onToggleOculto,
  onElegirInicio,
}) {
  const [isOpen, setIsOpen] = useState(defaultOpen);
  const [lastForceOpen, setLastForceOpen] = useState(forceOpen);

  // Detectar cambios en forceOpen y resetear estado interno
  useEffect(() => {
    if (forceOpen !== lastForceOpen) {
      setIsOpen(forceOpen);
      setLastForceOpen(forceOpen);
    }
  }, [forceOpen, lastForceOpen]);

  const toggleOpen = () => {
    setIsOpen(!isOpen);
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      toggleOpen();
    }
  };

  // Controlar si la sección está abierta (manual o forzado)
  // The edit mode lists every entry, so the section reads as open.
  const effectiveOpen = editando || forceOpen || isOpen;

  // Detectar si algún item de esta sección está activo
  const hasActiveItem = items.some(item => item.path === currentPath);

  return (
    <div className={styles.section}>
      {/* Section Header */}
      <div 
        className={`${styles.sectionHeader} ${!isExpanded && hasActiveItem ? styles.sectionActive : ''}`}
        onClick={toggleOpen}
        onKeyDown={handleKeyDown}
        role="button"
        tabIndex={0}
        aria-expanded={effectiveOpen}
      >
        <span className={styles.icon}>
          {Icon && <Icon size={isExpanded ? 14 : 16} strokeWidth={2} />}
        </span>
        {isExpanded && (
          <>
            <span className={styles.title}>{title}</span>
            <span className={`${styles.arrow} ${effectiveOpen ? styles.arrowOpen : ''}`}>
              <ChevronRight size={12} strokeWidth={2} />
            </span>
          </>
        )}
      </div>

      {/* Section Items - Solo mostrar si está expandido Y abierto */}
      {editando && isExpanded && (
        <div className={styles.sectionItems}>
          {items.map((item) => {
            const visible = !ocultos.has(item.path);
            const esInicio = inicio === item.path;
            return (
              <div key={item.path} className={styles.editItem} data-oculto={!visible}>
                <label className={styles.editLabel}>
                  <input
                    type="checkbox"
                    className={styles.editCheck}
                    checked={visible}
                    onChange={() => onToggleOculto(item.path)}
                    aria-label={`Mostrar ${item.label}`}
                  />
                  <span className={styles.itemLabel}>{item.label}</span>
                </label>
                <button
                  type="button"
                  className={styles.inicioBtn}
                  aria-pressed={esInicio}
                  aria-label={`Elegir ${item.label} como página de inicio`}
                  title={esInicio ? 'Página de inicio' : 'Elegir como página de inicio'}
                  onClick={() => onElegirInicio(item.path)}
                >
                  <Home size={13} strokeWidth={2} aria-hidden="true" />
                </button>
              </div>
            );
          })}
        </div>
      )}

      {!editando && effectiveOpen && isExpanded && (
        <div className={styles.sectionItems}>
          {items.map((item) => (
            <Link
              key={item.path}
              to={item.path}
              className={`${styles.item} ${currentPath === item.path ? styles.active : ''}`}
              onClick={onItemClick}
            >
              <span className={styles.itemLabel}>{item.label}</span>
              {newBadgeState?.(item) && (
                <span className={styles.badge} data-visited={newBadgeState(item) === 'visited'}>Nuevo</span>
              )}
              {inicio === item.path && (
                <span className={styles.inicioMarca} role="img" aria-label="Página de inicio" title="Página de inicio">
                  <Home size={12} strokeWidth={2} aria-hidden="true" />
                </span>
              )}
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
