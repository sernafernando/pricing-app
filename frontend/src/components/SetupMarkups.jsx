import { useState, useEffect } from 'react';
import api from '../services/api';
import useIsPhone from '../hooks/useIsPhone';
import { useToast } from '../hooks/useToast';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import Toast from './Toast';
import WebTransfAjustes from './WebTransfAjustes';
import SearchInput from './SearchInput';
import { Check, CreditCard, Pencil, Store, X } from 'lucide-react';
import MarkupEditSheet from './MarkupEditSheet';
import MarkupMarcasMasivo from './MarkupMarcasMasivo';
import { claveMarca, formatoNumero } from './claveMarca';
import PhoneTable from './kit/PhoneTable';
import styles from './SetupMarkups.module.css';

export default function SetupMarkups() {
  const telefono = useIsPhone();
  // Estados para marcas
  const [brands, setBrands] = useState([]);
  const [loadingBrands, setLoadingBrands] = useState(false);
  const [busquedaMarca, setBusquedaMarca] = useState('');
  // Brands checked for the bulk Markup Gremio (Map key -> brand): kept across searches and filters.
  const [seleccionMarcas, setSeleccionMarcas] = useState(() => new Map());
  const [soloConMarkup, setSoloConMarkup] = useState(false);
  const [editandoMarkupMarca, setEditandoMarkupMarca] = useState(null);
  const [markupTempMarca, setMarkupTempMarca] = useState('');
  const [stats, setStats] = useState(null);

  // Estados para markup sugerido de marcas
  const [editandoSugeridoMarca, setEditandoSugeridoMarca] = useState(null);
  const [sugeridoTempMarca, setSugeridoTempMarca] = useState('');

  // Estados para productos individuales
  const [busquedaProducto, setBusquedaProducto] = useState('');
  const [productosEncontrados, setProductosEncontrados] = useState([]);
  const [buscandoProductos, setBuscandoProductos] = useState(false);
  const [productosConMarkup, setProductosConMarkup] = useState([]);
  const [loadingProductos, setLoadingProductos] = useState(false);
  const [editandoMarkupProducto, setEditandoMarkupProducto] = useState(null);
  const [markupTempProducto, setMarkupTempProducto] = useState('');

  // Estados para markup sugerido de productos
  const [editandoSugeridoProducto, setEditandoSugeridoProducto] = useState(null);
  const [sugeridoTempProducto, setSugeridoTempProducto] = useState('');

  const { toast, showToast, hideToast } = useToast();

  // Estados para configuración global.
  // Son DOS porcentajes distintos y no intercambiables:
  //   markup_web_tarjeta    -> recargo sobre Web Transf para la columna Web Tarjeta
  //   porcentaje_tarjeta_tn -> brecha entre el precio tarjeta publicado en
  //                            Tienda Nube y el de transferencia
  const [markupWebTarjeta, setMarkupWebTarjeta] = useState('');
  const [editandoWebTarjeta, setEditandoWebTarjeta] = useState(false);
  const [guardandoWebTarjeta, setGuardandoWebTarjeta] = useState(false);

  const [porcentajeTarjetaTn, setPorcentajeTarjetaTn] = useState('');
  const [editandoTarjetaTn, setEditandoTarjetaTn] = useState(false);
  const [guardandoTarjetaTn, setGuardandoTarjetaTn] = useState(false);

  // ========== FUNCIONES CONFIGURACIÓN ==========
  const cargarConfig = async () => {
    try {
      const response = await api.get('/markups-tienda/config/markup_web_tarjeta');
      setMarkupWebTarjeta(response.data.valor?.toString() || '0');
    } catch (error) {
      console.error('Error cargando config:', error);
    }
  };

  const cargarConfigTarjetaTn = async () => {
    try {
      const response = await api.get('/markups-tienda/config/porcentaje_tarjeta_tn');
      setPorcentajeTarjetaTn(response.data.valor?.toString() || '0');
    } catch (error) {
      console.error('Error cargando config tarjeta TN:', error);
    }
  };

  const guardarWebTarjeta = async () => {
    const valor = parseFloat(markupWebTarjeta.replace(',', '.'));
    if (isNaN(valor)) {
      showToast('Ingresá un valor válido', 'error');
      return;
    }

    setGuardandoWebTarjeta(true);
    try {
      await api.put('/markups-tienda/config/markup_web_tarjeta', { valor });
      showToast('Configuración guardada', 'success');
      setEditandoWebTarjeta(false);
    } catch (error) {
      console.error('Error guardando config:', error);
      showToast('Error al guardar', 'error');
    } finally {
      setGuardandoWebTarjeta(false);
    }
  };

  const guardarTarjetaTn = async () => {
    const valor = parseFloat(porcentajeTarjetaTn.replace(',', '.'));
    if (isNaN(valor)) {
      showToast('Ingresá un valor válido', 'error');
      return;
    }

    setGuardandoTarjetaTn(true);
    try {
      await api.put('/markups-tienda/config/porcentaje_tarjeta_tn', { valor });
      showToast('Configuración guardada', 'success');
      setEditandoTarjetaTn(false);
    } catch (error) {
      console.error('Error guardando config tarjeta TN:', error);
      showToast('Error al guardar', 'error');
    } finally {
      setGuardandoTarjetaTn(false);
    }
  };

  // ========== FUNCIONES MARCAS ==========
  const cargarBrands = async () => {
    setLoadingBrands(true);
    try {
      const params = new URLSearchParams();
      if (busquedaMarca) params.append('busqueda', busquedaMarca);
      if (soloConMarkup) params.append('solo_con_markup', 'true');

      const response = await api.get(`/markups-tienda/brands?${params}`);
      setBrands(response.data);
    } catch (error) {
      console.error('Error cargando brands:', error);
      showToast('Error al cargar marcas', 'error');
    } finally {
      setLoadingBrands(false);
    }
  };

  const cargarStats = async () => {
    try {
      const response = await api.get('/markups-tienda/stats');
      setStats(response.data);
    } catch (error) {
      console.error('Error cargando stats:', error);
    }
  };

  const guardarMarkupMarca = async (brand) => {
    if (!markupTempMarca || isNaN(parseFloat(markupTempMarca))) {
      showToast('Ingresá un markup válido', 'error');
      return;
    }

    try {
      await api.post(
        `/markups-tienda/brands/${brand.comp_id}/${brand.brand_id}/markup`,
        {
          comp_id: brand.comp_id,
          brand_id: brand.brand_id,
          brand_desc: brand.brand_desc,
          markup_porcentaje: parseFloat(markupTempMarca),
          activo: true
        }
      );

      showToast('Markup guardado', 'success');
      setEditandoMarkupMarca(null);
      setMarkupTempMarca('');
      cargarBrands();
      cargarStats();
    } catch (error) {
      console.error('Error guardando markup:', error);
      showToast('Error al guardar markup', 'error');
    }
  };

  const agregarASeleccion = (lista) => {
    setSeleccionMarcas((prev) => {
      const next = new Map(prev);
      lista.forEach((brand) => next.set(claveMarca(brand), brand));
      return next;
    });
  };

  const alternarMarca = (brand) => {
    setSeleccionMarcas((prev) => {
      const next = new Map(prev);
      const clave = claveMarca(brand);
      if (next.has(clave)) next.delete(clave);
      else next.set(clave, brand);
      return next;
    });
  };

  const visiblesSeleccionadas = brands.length > 0 && brands.every((brand) => seleccionMarcas.has(claveMarca(brand)));

  const alternarVisibles = () => {
    if (!visiblesSeleccionadas) {
      agregarASeleccion(brands);
      return;
    }
    setSeleccionMarcas((prev) => {
      const next = new Map(prev);
      brands.forEach((brand) => next.delete(claveMarca(brand)));
      return next;
    });
  };

  const eliminarMarkupMarca = async (brand) => {
    if (!confirm(`¿Eliminar markup de ${brand.brand_desc}?`)) return;

    try {
      await api.delete(`/markups-tienda/brands/${brand.comp_id}/${brand.brand_id}/markup`);
      showToast('Markup eliminado', 'success');
      cargarBrands();
      cargarStats();
    } catch (error) {
      console.error('Error eliminando markup:', error);
      showToast('Error al eliminar markup', 'error');
    }
  };

  const iniciarEdicionMarca = (brand) => {
    setEditandoMarkupMarca({ comp_id: brand.comp_id, brand_id: brand.brand_id });
    setMarkupTempMarca(brand.markup_porcentaje?.toString() || '');
  };

  const cancelarEdicionMarca = () => {
    setEditandoMarkupMarca(null);
    setMarkupTempMarca('');
  };

  // ========== FUNCIONES MARKUP SUGERIDO MARCAS ==========
  // Saving a Sugerido never sends the Gremio on screen: it may be old if someone changed it meanwhile.
  const guardarSugeridoMarca = async (brand) => {
    const valor = sugeridoTempMarca.trim();
    // Permitir vacío para limpiar el sugerido
    const parsed = valor === '' ? null : parseFloat(valor);
    if (valor !== '' && isNaN(parsed)) {
      showToast('Ingresá un valor válido', 'error');
      return;
    }

    try {
      await api.post(
        `/markups-tienda/brands/${brand.comp_id}/${brand.brand_id}/markup`,
        {
          comp_id: brand.comp_id,
          brand_id: brand.brand_id,
          brand_desc: brand.brand_desc,
          markup_sugerido: parsed,
          activo: true
        }
      );

      showToast('Markup sugerido guardado', 'success');
      setEditandoSugeridoMarca(null);
      setSugeridoTempMarca('');
      cargarBrands();
    } catch (error) {
      showToast(apiErrorMessage(error, 'Error al guardar markup sugerido'), 'error');
    }
  };

  const iniciarEdicionSugeridoMarca = (brand) => {
    setEditandoSugeridoMarca({ comp_id: brand.comp_id, brand_id: brand.brand_id });
    setSugeridoTempMarca(brand.markup_sugerido?.toString() || '');
  };

  const cancelarEdicionSugeridoMarca = () => {
    setEditandoSugeridoMarca(null);
    setSugeridoTempMarca('');
  };

  // ========== FUNCIONES MARKUP SUGERIDO PRODUCTOS ==========
  const guardarSugeridoProducto = async (producto) => {
    const valor = sugeridoTempProducto.trim();
    const parsed = valor === '' ? null : parseFloat(valor);
    if (valor !== '' && isNaN(parsed)) {
      showToast('Ingresá un valor válido', 'error');
      return;
    }

    try {
      await api.post(`/markups-tienda/productos/${producto.item_id}/markup`, {
        item_id: producto.item_id,
        codigo: producto.codigo,
        descripcion: producto.descripcion,
        markup_sugerido: parsed,
        activo: true
      });

      showToast('Markup sugerido guardado', 'success');
      setEditandoSugeridoProducto(null);
      setSugeridoTempProducto('');
      cargarProductosConMarkup();
    } catch (error) {
      showToast(apiErrorMessage(error, 'Error al guardar markup sugerido'), 'error');
    }
  };

  // ========== FUNCIONES PRODUCTOS ==========
  const buscarProductos = async () => {
    if (busquedaProducto.length < 2) return;
    setBuscandoProductos(true);
    try {
      const response = await api.get('/buscar-productos-erp', {
        params: { q: busquedaProducto }
      });
      setProductosEncontrados(response.data);
    } catch (error) {
      console.error('Error buscando productos:', error);
    } finally {
      setBuscandoProductos(false);
    }
  };

  const cargarProductosConMarkup = async () => {
    setLoadingProductos(true);
    try {
      const response = await api.get('/markups-tienda/productos');
      setProductosConMarkup(response.data);
    } catch (error) {
      console.error('Error cargando productos con markup:', error);
    } finally {
      setLoadingProductos(false);
    }
  };

  const guardarMarkupProducto = async (producto) => {
    if (!markupTempProducto || isNaN(parseFloat(markupTempProducto))) {
      showToast('Ingresá un markup válido', 'error');
      return;
    }

    try {
      await api.post(`/markups-tienda/productos/${producto.item_id}/markup`, {
        item_id: producto.item_id,
        codigo: producto.codigo,
        descripcion: producto.descripcion,
        markup_porcentaje: parseFloat(markupTempProducto),
        activo: true
      });

      showToast('Markup guardado', 'success');
      setEditandoMarkupProducto(null);
      setMarkupTempProducto('');
      setProductosEncontrados([]);
      setBusquedaProducto('');
      cargarProductosConMarkup();
      cargarStats();
    } catch (error) {
      console.error('Error guardando markup:', error);
      showToast('Error al guardar markup', 'error');
    }
  };

  const eliminarMarkupProducto = async (producto) => {
    if (!confirm(`¿Eliminar markup de ${producto.codigo}?`)) return;

    try {
      await api.delete(`/markups-tienda/productos/${producto.item_id}/markup`);
      showToast('Markup eliminado', 'success');
      cargarProductosConMarkup();
      cargarStats();
    } catch (error) {
      console.error('Error eliminando markup:', error);
      showToast('Error al eliminar markup', 'error');
    }
  };

  const seleccionarProducto = (producto) => {
    setEditandoMarkupProducto(producto);
    setMarkupTempProducto('');
    setProductosEncontrados([]);
  };

  useEffect(() => {
    cargarBrands();
    cargarStats();
    cargarProductosConMarkup();
    cargarConfig();
    cargarConfigTarjetaTn();
    // solo al montar — funciones de carga estables para este ciclo de vida
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    cargarBrands();
    // cargarBrands se recrea cada render — recargar solo cuando cambia búsqueda/filtro
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [busquedaMarca, soloConMarkup]);

  // On a phone the markup being edited opens in a sheet instead of inside its cell: the same state and the same saves.
  const marcaDe = (clave) => clave && brands.find((b) => b.comp_id === clave.comp_id && b.brand_id === clave.brand_id);
  const edicionEnCurso = () => {
    const marcaGremio = marcaDe(editandoMarkupMarca);
    if (marcaGremio) {
      return {
        nombre: marcaGremio.brand_desc, campo: 'Markup Gremio', value: markupTempMarca, onChange: setMarkupTempMarca,
        onSave: () => guardarMarkupMarca(marcaGremio), onClose: cancelarEdicionMarca,
      };
    }
    const marcaSugerido = marcaDe(editandoSugeridoMarca);
    if (marcaSugerido) {
      return {
        nombre: marcaSugerido.brand_desc, campo: 'Sugerido', value: sugeridoTempMarca, onChange: setSugeridoTempMarca,
        onSave: () => guardarSugeridoMarca(marcaSugerido), onClose: cancelarEdicionSugeridoMarca,
      };
    }
    // A product just picked from the search (no markup yet) keeps its own form above the table.
    if (editandoMarkupProducto?.markup_id) {
      return {
        nombre: editandoMarkupProducto.descripcion, detalle: editandoMarkupProducto.codigo, campo: 'Markup Gremio',
        value: markupTempProducto, onChange: setMarkupTempProducto,
        onSave: () => guardarMarkupProducto(editandoMarkupProducto), onClose: () => setEditandoMarkupProducto(null),
      };
    }
    const producto = productosConMarkup.find((p) => p.item_id === editandoSugeridoProducto);
    return producto && {
      nombre: producto.descripcion, detalle: producto.codigo, campo: 'Sugerido', value: sugeridoTempProducto,
      onChange: setSugeridoTempProducto, onSave: () => guardarSugeridoProducto(producto), onClose: () => setEditandoSugeridoProducto(null),
    };
  };
  const edicion = telefono ? edicionEnCurso() : null;

  return (
    <div className={styles.container}>
      {/* Header con estadísticas */}
      <div className={styles.header}>
        {stats && (
          <div className={styles.statsGrid}>
            <div className={styles.statCard}>
              <div className={styles.statIcon}>📊</div>
              <div className={styles.statContent}>
                <div className={styles.statLabel}>Total Marcas</div>
                <div className={styles.statValue}>{stats.total_marcas}</div>
              </div>
            </div>
            <div className={`${styles.statCard} ${styles.statSuccess}`}>
              <div className={styles.statIcon}>✅</div>
              <div className={styles.statContent}>
                <div className={styles.statLabel}>Con Markup</div>
                <div className={styles.statValue}>{stats.total_con_markup}</div>
              </div>
            </div>
            <div className={`${styles.statCard} ${styles.statWarning}`}>
              <div className={styles.statIcon}>❌</div>
              <div className={styles.statContent}>
                <div className={styles.statLabel}>Sin Markup</div>
                <div className={styles.statValue}>{stats.total_sin_markup}</div>
              </div>
            </div>
            <div className={`${styles.statCard} ${styles.statInfo}`}>
              <div className={styles.statIcon}>📈</div>
              <div className={styles.statContent}>
                <div className={styles.statLabel}>Markup Promedio</div>
                <div className={styles.statValue}>{stats.markup_promedio}%</div>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* ========== SECCIÓN CONFIGURACIÓN GLOBAL ========== */}
      <div className={styles.section}>
        <h3 className={styles.sectionTitle}>Configuración Global</h3>
        <div className={styles.configRow}>
          <div className={styles.configLabel}>
            <span className={styles.configIcon}>
              <CreditCard size={22} aria-hidden="true" />
            </span>
            <div>
              <strong>Web Tarjeta %</strong>
              <small>Porcentaje adicional sobre Web Transf</small>
            </div>
          </div>
          <div className={styles.configValue}>
            {editandoWebTarjeta ? (
              <div className={styles.editInput}>
                <input
                  type="text"
                  inputMode="decimal"
                  value={markupWebTarjeta}
                  onChange={(e) => setMarkupWebTarjeta(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') guardarWebTarjeta();
                    if (e.key === 'Escape') {
                      setEditandoWebTarjeta(false);
                      cargarConfig();
                    }
                  }}
                  autoFocus
                  placeholder="0"
                  aria-label="Web Tarjeta %"
                />
                <span className={styles.percentSign}>%</span>
                <button
                  onClick={guardarWebTarjeta}
                  disabled={guardandoWebTarjeta}
                  className={`${styles.btn} ${styles.btnSave}`}
                  aria-label="Guardar Web Tarjeta %"
                >
                  {guardandoWebTarjeta ? '...' : <Check size={14} aria-hidden="true" />}
                </button>
                <button
                  onClick={() => { setEditandoWebTarjeta(false); cargarConfig(); }}
                  className={`${styles.btn} ${styles.btnCancel}`}
                  aria-label="Cancelar edición de Web Tarjeta %"
                >
                  <X size={14} aria-hidden="true" />
                </button>
              </div>
            ) : (
              <div
                className={`${styles.markupDisplay} ${styles.hasMarkup}`}
                onClick={() => setEditandoWebTarjeta(true)}
              >
                <span className={styles.markupValue}>{markupWebTarjeta || '0'}</span>
                <span className={styles.percentSign}>%</span>
                <button className={`${styles.btn} ${styles.btnEdit}`} aria-label="Editar Web Tarjeta %">
                  <Pencil size={14} aria-hidden="true" />
                </button>
              </div>
            )}
          </div>
        </div>

        {/* Segundo porcentaje, INDEPENDIENTE del de arriba: es la brecha con la
            que se publica en Tienda Nube y con la que se deriva el precio de
            transferencia mostrado en las grillas. */}
        <div className={styles.configRow}>
          <div className={styles.configLabel}>
            <span className={styles.configIcon}>
              <Store size={22} aria-hidden="true" />
            </span>
            <div>
              <strong>% Tarjeta Tienda Nube</strong>
              <small>
                Diferencia entre el precio tarjeta publicado en Tienda Nube y el precio transferencia.
                Se usa al publicar y para mostrar el precio &quot;transf.&quot; en las grillas
              </small>
            </div>
          </div>
          <div className={styles.configValue}>
            {editandoTarjetaTn ? (
              <div className={styles.editInput}>
                <input
                  type="text"
                  inputMode="decimal"
                  value={porcentajeTarjetaTn}
                  onChange={(e) => setPorcentajeTarjetaTn(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') guardarTarjetaTn();
                    if (e.key === 'Escape') {
                      setEditandoTarjetaTn(false);
                      cargarConfigTarjetaTn();
                    }
                  }}
                  autoFocus
                  placeholder="0"
                  aria-label="% Tarjeta Tienda Nube"
                />
                <span className={styles.percentSign}>%</span>
                <button
                  onClick={guardarTarjetaTn}
                  disabled={guardandoTarjetaTn}
                  className={`${styles.btn} ${styles.btnSave}`}
                  aria-label="Guardar % Tarjeta Tienda Nube"
                >
                  {guardandoTarjetaTn ? '...' : <Check size={14} aria-hidden="true" />}
                </button>
                <button
                  onClick={() => { setEditandoTarjetaTn(false); cargarConfigTarjetaTn(); }}
                  className={`${styles.btn} ${styles.btnCancel}`}
                  aria-label="Cancelar edición de % Tarjeta Tienda Nube"
                >
                  <X size={14} aria-hidden="true" />
                </button>
              </div>
            ) : (
              <div
                className={`${styles.markupDisplay} ${styles.hasMarkup}`}
                onClick={() => setEditandoTarjetaTn(true)}
              >
                <span className={styles.markupValue}>{porcentajeTarjetaTn || '0'}</span>
                <span className={styles.percentSign}>%</span>
                <button className={`${styles.btn} ${styles.btnEdit}`} aria-label="Editar % Tarjeta Tienda Nube">
                  <Pencil size={14} aria-hidden="true" />
                </button>
              </div>
            )}
          </div>
        </div>

        <WebTransfAjustes showToast={showToast} />
      </div>

      {/* ========== SECCIÓN MARCAS ========== */}
      <div className={styles.section}>
        <h3 className={styles.sectionTitle}>Markups por Marca</h3>

        {/* Filtros */}
        <div className={styles.filters}>
          <SearchInput
            value={busquedaMarca}
            onChange={setBusquedaMarca}
            placeholder="Buscar marca..."
            className={styles.searchBox}
          />

          <label className={styles.checkbox}>
            <input
              type="checkbox"
              checked={soloConMarkup}
              onChange={(e) => setSoloConMarkup(e.target.checked)}
            />
            <span>Solo con markup</span>
          </label>
        </div>

        <MarkupMarcasMasivo
          seleccion={seleccionMarcas}
          visibles={brands}
          onSeleccionar={agregarASeleccion}
          onLimpiar={() => setSeleccionMarcas(new Map())}
          onAplicado={() => {
            setSeleccionMarcas(new Map());
            cargarBrands();
            cargarStats();
          }}
          showToast={showToast}
        />

        {/* Tabla de marcas */}
        {loadingBrands ? (
          <div className={styles.loading}>
            <div className={styles.spinner}></div>
            <p>Cargando marcas...</p>
          </div>
        ) : (
          <PhoneTable className={styles.tableContainer} fixed={2} rowSheet={false}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th className={styles.selectCol}>
                    <input
                      type="checkbox"
                      checked={visiblesSeleccionadas}
                      onChange={alternarVisibles}
                      disabled={brands.length === 0}
                      aria-label="Seleccionar las marcas filtradas"
                    />
                  </th>
                  <th>Marca</th>
                  <th>Markup Gremio (%)</th>
                  <th>Sugerido (%)</th>
                  <th>Estado</th>
                  <th>Acciones</th>
                </tr>
              </thead>
              <tbody>
                {brands.length === 0 ? (
                  <tr>
                    <td colSpan="6" className={styles.emptyState}>
                      <div className={styles.emptyIcon}>📦</div>
                      <p>No se encontraron marcas</p>
                    </td>
                  </tr>
                ) : (
                  brands.map((brand) => (
                    <tr key={claveMarca(brand)} className={styles.row}>
                      <td className={styles.selectCol}>
                        <input
                          type="checkbox"
                          checked={seleccionMarcas.has(claveMarca(brand))}
                          onChange={() => alternarMarca(brand)}
                          aria-label={`Seleccionar ${brand.brand_desc}`}
                        />
                      </td>
                      <td className={styles.brandName}>
                        <strong>{brand.brand_desc}</strong>
                        <span className={styles.brandId}>ID: {brand.brand_id}</span>
                      </td>
                      <td>
                        {!telefono && editandoMarkupMarca?.comp_id === brand.comp_id && editandoMarkupMarca?.brand_id === brand.brand_id ? (
                          <div className={styles.editInput}>
                            <input
                              type="number"
                              step="0.1"
                              value={markupTempMarca}
                              onChange={(e) => setMarkupTempMarca(e.target.value)}
                              onKeyDown={(e) => {
                                if (e.key === 'Enter') guardarMarkupMarca(brand);
                                if (e.key === 'Escape') cancelarEdicionMarca();
                              }}
                              autoFocus
                              placeholder="0.0"
                            />
                            <span className={styles.percentSign}>%</span>
                          </div>
                        ) : (
                          <div
                            className={`${styles.markupDisplay} ${brand.markup_porcentaje ? styles.hasMarkup : styles.noMarkup}`}
                            onClick={() => iniciarEdicionMarca(brand)}
                          >
                            {brand.markup_porcentaje ? (
                              <>
                                <span className={styles.markupValue}>{formatoNumero(brand.markup_porcentaje)}</span>
                                <span className={styles.percentSign}>%</span>
                              </>
                            ) : (
                              <span className={styles.addMarkup}>+ Agregar markup</span>
                            )}
                          </div>
                        )}
                      </td>
                      <td>
                        {!telefono && editandoSugeridoMarca?.comp_id === brand.comp_id && editandoSugeridoMarca?.brand_id === brand.brand_id ? (
                          <div className={styles.editInput}>
                            <input
                              type="number"
                              step="0.1"
                              value={sugeridoTempMarca}
                              onChange={(e) => setSugeridoTempMarca(e.target.value)}
                              onKeyDown={(e) => {
                                if (e.key === 'Enter') guardarSugeridoMarca(brand);
                                if (e.key === 'Escape') cancelarEdicionSugeridoMarca();
                              }}
                              autoFocus
                              placeholder="0.0"
                            />
                            <span className={styles.percentSign}>%</span>
                            <button
                              onClick={() => guardarSugeridoMarca(brand)}
                              className={`${styles.btn} ${styles.btnSave}`}
                              title="Guardar (Enter)"
                            >
                              ✓
                            </button>
                            <button
                              onClick={cancelarEdicionSugeridoMarca}
                              className={`${styles.btn} ${styles.btnCancel}`}
                              title="Cancelar (Esc)"
                            >
                              ✕
                            </button>
                          </div>
                        ) : (
                          <div
                            className={`${styles.markupDisplay} ${brand.markup_sugerido != null ? styles.hasMarkup : styles.noMarkup}`}
                            onClick={() => iniciarEdicionSugeridoMarca(brand)}
                          >
                            {brand.markup_sugerido != null ? (
                              <>
                                <span className={styles.markupValue}>{formatoNumero(brand.markup_sugerido)}</span>
                                <span className={styles.percentSign}>%</span>
                              </>
                            ) : (
                              <span className={styles.addMarkup}>+ Agregar</span>
                            )}
                          </div>
                        )}
                      </td>
                      <td>
                        {brand.markup_id && (
                          <span className={`${styles.badge} ${brand.markup_activo ? styles.badgeActive : styles.badgeInactive}`}>
                            {brand.markup_activo ? 'Activo' : 'Inactivo'}
                          </span>
                        )}
                      </td>
                      <td>
                        {!telefono && editandoMarkupMarca?.comp_id === brand.comp_id && editandoMarkupMarca?.brand_id === brand.brand_id ? (
                          <div className={styles.actions}>
                            <button
                              onClick={() => guardarMarkupMarca(brand)}
                              className={`${styles.btn} ${styles.btnSave}`}
                              title="Guardar (Enter)"
                            >
                              ✓
                            </button>
                            <button
                              onClick={cancelarEdicionMarca}
                              className={`${styles.btn} ${styles.btnCancel}`}
                              title="Cancelar (Esc)"
                            >
                              ✕
                            </button>
                          </div>
                        ) : (
                          <div className={styles.actions}>
                            <button
                              onClick={() => iniciarEdicionMarca(brand)}
                              className={`${styles.btn} ${styles.btnEdit}`}
                              title="Editar markup"
                            >
                              ✏️
                            </button>
                            {brand.markup_id && (
                              <button
                                onClick={() => eliminarMarkupMarca(brand)}
                                className={`${styles.btn} ${styles.btnDelete}`}
                                title="Eliminar markup"
                              >
                                🗑️
                              </button>
                            )}
                          </div>
                        )}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </PhoneTable>
        )}
      </div>

      {/* ========== SECCIÓN PRODUCTOS ========== */}
      <div className={styles.section}>
        <h3 className={styles.sectionTitle}>Markups por Producto Individual</h3>

        {/* Buscador de productos */}
        <div className={styles.productSearch}>
          <SearchInput
            value={busquedaProducto}
            onChange={setBusquedaProducto}
            onClear={() => setProductosEncontrados([])}
            onKeyDown={(e) => e.key === 'Enter' && buscarProductos()}
            placeholder="Buscar producto por código o descripción..."
            className={styles.searchBox}
          />
          <button
            onClick={buscarProductos}
            disabled={busquedaProducto.length < 2 || buscandoProductos}
            className={styles.btnBuscar}
          >
            {buscandoProductos ? 'Buscando...' : 'Buscar'}
          </button>
        </div>

        {/* Resultados de búsqueda */}
        {productosEncontrados.length > 0 && (
          <div className={styles.searchResults}>
            {productosEncontrados.map(producto => (
              <div
                key={producto.item_id}
                className={styles.searchResultItem}
                onClick={() => seleccionarProducto(producto)}
              >
                <div className={styles.productInfo}>
                  <span className={styles.productCode}>{producto.codigo}</span>
                  <span className={styles.productName}>{producto.descripcion}</span>
                  <span className={styles.productBrand}>{producto.marca}</span>
                </div>
                <button className={styles.btnAdd}>+ Agregar</button>
              </div>
            ))}
          </div>
        )}

        {/* Form para agregar markup al producto seleccionado */}
        {editandoMarkupProducto && !editandoMarkupProducto.markup_id && (
          <div className={styles.addMarkupForm}>
            <div className={styles.selectedProduct}>
              <span className={styles.productCode}>{editandoMarkupProducto.codigo}</span>
              <span className={styles.productName}>{editandoMarkupProducto.descripcion}</span>
            </div>
            <div className={styles.editInput}>
              <input
                type="number"
                step="0.1"
                value={markupTempProducto}
                onChange={(e) => setMarkupTempProducto(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') guardarMarkupProducto(editandoMarkupProducto);
                  if (e.key === 'Escape') setEditandoMarkupProducto(null);
                }}
                autoFocus
                placeholder="Markup %"
              />
              <span className={styles.percentSign}>%</span>
            </div>
            <button onClick={() => guardarMarkupProducto(editandoMarkupProducto)} className={`${styles.btn} ${styles.btnSave}`}>
              Guardar
            </button>
            <button onClick={() => setEditandoMarkupProducto(null)} className={`${styles.btn} ${styles.btnCancel}`}>
              Cancelar
            </button>
          </div>
        )}

        {/* Lista de productos con markup */}
        {loadingProductos ? (
          <div className={styles.loading}>
            <div className={styles.spinner}></div>
            <p>Cargando productos...</p>
          </div>
        ) : productosConMarkup.length === 0 ? (
          <div className={styles.noData}>No hay productos con markup individual</div>
        ) : (
          <PhoneTable className={styles.tableContainer} fixed={2} rowSheet={false}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th>Código</th>
                  <th>Descripción</th>
                  <th>Marca</th>
                  <th>Markup Gremio</th>
                  <th>Sugerido</th>
                  <th>Acciones</th>
                </tr>
              </thead>
              <tbody>
                {productosConMarkup.map((producto) => (
                  <tr key={producto.item_id} className={styles.row}>
                    <td><strong>{producto.codigo}</strong></td>
                    <td className={styles.descripcionCell}>{producto.descripcion}</td>
                    <td>{producto.marca}</td>
                    <td>
                      {!telefono && editandoMarkupProducto?.item_id === producto.item_id ? (
                        <div className={styles.editInput}>
                          <input
                            type="number"
                            step="0.1"
                            value={markupTempProducto}
                            onChange={(e) => setMarkupTempProducto(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter') guardarMarkupProducto(producto);
                              if (e.key === 'Escape') setEditandoMarkupProducto(null);
                            }}
                            autoFocus
                          />
                          <span className={styles.percentSign}>%</span>
                        </div>
                      ) : (
                        <div
                          className={`${styles.markupDisplay} ${styles.hasMarkup}`}
                          onClick={() => {
                            setEditandoMarkupProducto(producto);
                            setMarkupTempProducto(producto.markup_porcentaje?.toString() || '');
                          }}
                        >
                          <span className={styles.markupValue}>{producto.markup_porcentaje}</span>
                          <span className={styles.percentSign}>%</span>
                        </div>
                      )}
                    </td>
                    <td>
                      {!telefono && editandoSugeridoProducto === producto.item_id ? (
                        <div className={styles.editInput}>
                          <input
                            type="number"
                            step="0.1"
                            value={sugeridoTempProducto}
                            onChange={(e) => setSugeridoTempProducto(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter') guardarSugeridoProducto(producto);
                              if (e.key === 'Escape') setEditandoSugeridoProducto(null);
                            }}
                            autoFocus
                            placeholder="0.0"
                          />
                          <span className={styles.percentSign}>%</span>
                          <button
                            onClick={() => guardarSugeridoProducto(producto)}
                            className={`${styles.btn} ${styles.btnSave}`}
                          >✓</button>
                          <button
                            onClick={() => setEditandoSugeridoProducto(null)}
                            className={`${styles.btn} ${styles.btnCancel}`}
                          >✕</button>
                        </div>
                      ) : (
                        <div
                          className={`${styles.markupDisplay} ${producto.markup_sugerido != null ? styles.hasMarkup : styles.noMarkup}`}
                          onClick={() => {
                            setEditandoSugeridoProducto(producto.item_id);
                            setSugeridoTempProducto(producto.markup_sugerido?.toString() || '');
                          }}
                        >
                          {producto.markup_sugerido != null ? (
                            <>
                              <span className={styles.markupValue}>{producto.markup_sugerido}</span>
                              <span className={styles.percentSign}>%</span>
                            </>
                          ) : (
                            <span className={styles.addMarkup}>+ Agregar</span>
                          )}
                        </div>
                      )}
                    </td>
                    <td>
                      {!telefono && editandoMarkupProducto?.item_id === producto.item_id ? (
                        <div className={styles.actions}>
                          <button onClick={() => guardarMarkupProducto(producto)} className={`${styles.btn} ${styles.btnSave}`}>✓</button>
                          <button onClick={() => setEditandoMarkupProducto(null)} className={`${styles.btn} ${styles.btnCancel}`}>✕</button>
                        </div>
                      ) : (
                        <div className={styles.actions}>
                          <button
                            onClick={() => {
                              setEditandoMarkupProducto(producto);
                              setMarkupTempProducto(producto.markup_porcentaje?.toString() || '');
                            }}
                            className={`${styles.btn} ${styles.btnEdit}`}
                          >✏️</button>
                          <button onClick={() => eliminarMarkupProducto(producto)} className={`${styles.btn} ${styles.btnDelete}`}>🗑️</button>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </PhoneTable>
        )}
      </div>

      {edicion && <MarkupEditSheet {...edicion} />}

      <div className={styles.aviso}>
        <Toast toast={toast} onClose={hideToast} />
      </div>
    </div>
  );
}
