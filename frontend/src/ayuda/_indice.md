# Índice de la ayuda

Este índice lista todas las pantallas de la aplicación, en el mismo orden en que aparecen en el menú. Cada pantalla tiene su propio archivo de ayuda.

| # | Pantalla | Archivo | Ruta | Menú | Permiso |
|---|----------|---------|------|------|---------|
| 0 | Mis pendientes | `mis-pendientes.md` | `/inicio` | Inicio → Mis pendientes | Sin permiso especial; cada parte pide el permiso de su pantalla |
| 1 | Productos | `productos.md` | `/productos` | Fuera del menú (solo por dirección) | Acceso a Productos |
| 2 | Tienda | `tienda.md` | `/tienda` | Productos → Tienda | Acceso a Tienda |
| 2b | Vinculaciones TN | `vinculaciones-tn.md` | `/tienda-nube/vinculaciones` | Productos → Vinculaciones TN | Ver las vinculaciones de Tienda Nube (tn.vinculaciones.ver); corregir: tn.vinculaciones.corregir; piloto y Empujar ahora: admin.gestionar_tn_publicacion |
| 3 | Precios por Lista | `precios-por-lista.md` | `/precios-listas` | Productos → Precios por Lista | Acceso a Productos |
| 4 | Banlist MLAs | `banlist-mlas.md` | `/mla-banlist` | Productos → Banlist MLAs | Permiso de administración para gestionar la banlist |
| 5 | Items sin MLA | `items-sin-mla.md` | `/items-sin-mla` | Productos → Items sin MLA | Permiso de administración para ver los ítems sin MLA |
| 6 | Prearmadas disponibles | `prearmadas-disponibles.md` | `/prearmadas-disponibles` | Productos → Prearmadas disponibles | Acceso a las prearmadas disponibles |
| 7 | Sell in / Sell out | `sell-in-sell-out.md` | `/sell-in` | Productos → Sell in / Sell out | Acceso a Sell in / Sell out |
| 7b | Publicaciones ML | `publicaciones-ml.md` | `/ml-publicaciones` | Productos → Publicaciones ML (primera; pantalla de inicio) | Acceso a Productos o a Ventas ML |
| 7b1 | ABM de productos | `abm-de-productos.md` | `/abm-productos` | Productos → ABM de productos | Acceso a Productos (editar requiere el permiso del maestro o de specs) |
| 7c | Control reparación | `control-reparacion.md` | `/ml-repair-control` | Productos → Control reparación | Permiso ml_ops.ver (control de reparación de publicaciones) |
| 8 | Preparación | `preparacion.md` | `/pedidos-preparacion` | Operaciones → Preparación | Acceso a Preparación |
| 9 | Producción | `produccion.md` | `/produccion` | Operaciones → Producción | Acceso a Producción |
| 10 | Prearmado | `prearmado.md` | `/prearmado` | Operaciones → Prearmado | Permiso para prearmar combos |
| 11 | Turbo | `turbo.md` | `/turbo-routing` | Operaciones → Turbo | Permiso para gestionar el ruteo Turbo |
| 13 | Configuración | `configuracion.md` | `/config-operaciones` | Operaciones → Configuración | Permiso para configurar envíos Flex |
| 13b | Seriar productos | `seriar-productos.md` | `/seriar-productos` | Operaciones → Seriar productos | Seriar productos (deposito.load_serials) y PIN de operador |
| 14 | Reescribir ^LH | `reescribir-lh.md` | `/etiquetas/reescribir-lh` | Operaciones → Reescribir ^LH | Permiso para reescribir etiquetas ^LH |
| 14b | Gestión Full | `gestion-full.md` | `/gestion-full` | Operaciones → Gestión Full | Ver Gestión Full (gestion_full.ver); override solo PM/sub-PM o admin |
| 14c | Mi día | `mi-dia.md` | `/crm/mi-dia` | CRM → Mi día | Cargar tu actividad diaria (crm.cargar_actividad); ver el de otro vendedor (crm.ver_equipo) |
| 14d | Clientes | `clientes.md` | `/clientes` | CRM → Clientes | Acceso a Clientes |
| 14e | WhatsApp | `whatsapp.md` | `/whatsapp` | CRM → WhatsApp | Ver chats de WhatsApp (whatsapp.ver) |
| 14e2 | Mail | `mail.md` | `/mail` | CRM → Mail | Ver mail (mail.ver) |
| 14e3 | Llamadas | `llamadas.md` | `/crm/llamadas` | CRM → Llamadas | Ver el registro completo de llamadas (clientes.ver_registro_llamadas); escuchar: clientes.escuchar_llamadas |
| 14f | Actividad del equipo | `actividad-equipo.md` | `/crm/equipo` | CRM → Actividad del equipo | Ver la actividad diaria del equipo (crm.ver_equipo) |
| 14g | Números para vincular | `numeros-para-vincular.md` | `/whatsapp/numeros` | CRM → Números para vincular | Vincular chats de WhatsApp a clientes (whatsapp.vincular) o configurar números internos (whatsapp.config) |
| 14g2 | Oportunidades | `oportunidades.md` | `/crm/oportunidades` | CRM → Oportunidades | Cargar y ver tus oportunidades (crm.oportunidades); las de todos: crm.ver_equipo |
| 14g2b | Métricas del pipeline | `metricas-del-pipeline.md` | `/crm/pipeline/metricas` | CRM → Métricas del pipeline | Ver tu tasa de cierre y embudo (crm.oportunidades); los de todos: crm.ver_equipo |
| 14g3 | Etapas del pipeline | `etapas-del-pipeline.md` | `/crm/etapas` | CRM → Etapas del pipeline | Configurar las etapas del pipeline (crm.configurar_etapas) |
| 14h | Calendario | `calendario.md` | `/calendario` | Organización → Calendario | Sin permiso especial para ver los cumpleaños; tus eventos de Odoo piden Calendario y tareas de Odoo (odoo.calendario_tareas) |
| 14i | Tareas | `tareas.md` | `/tareas` | Organización → Tareas | Calendario y tareas de Odoo (odoo.calendario_tareas); crear y editar proyectos: odoo.proyectos |
| 15 | Traza | `traza.md` | `/traza` | Consultas → Traza | Acceso a Traza |
| 16 | Seguimiento Envíos | `seguimiento-envios.md` | `/seguimiento-envios` | Consultas → Seguimiento Envíos | Acceso a Seguimiento Envíos |
| 17 | Cumpleaños | `cumpleanos.md` | `/cumpleanos` | Consultas → Cumpleaños | Sin permiso especial: la ve cualquier usuario con sesión iniciada |
| 18 | RMA Seguimiento | `rma-seguimiento.md` | `/rma` | Soporte → RMA Seguimiento | Acceso a RMA |
| 19 | Control Depósito | `control-deposito.md` | `/control-deposito` | Soporte → Control Depósito | Permiso para controlar el depósito |
| 20 | Reclamos ML | `reclamos-ml.md` | `/claims` | Soporte → Reclamos ML | Acceso a RMA |
| 21 | Bot de Preguntas ML | `bot-de-preguntas-ml.md` | `/ml-preguntas` | Soporte → Bot de Preguntas ML | Acceso al bot de preguntas |
| 22 | Ranking productos | `ranking-productos.md` | `/consultas/ranking` | Reportes → Ranking productos | Acceso al ranking completo o al ranking propio |
| 23 | Métricas ML | `metricas-ml.md` | `/metricas-ml` (`/dashboard-metricas-ml` abre el canal ML) | Reportes → Métricas | Acceso a Métricas ML (o al tablero anterior de ventas ML) o a las métricas de ventas por fuera; con solo Ver auditoría de stock lleva a Auditoría de stock |
| 23b | Auditoría de stock | `auditoria-de-stock.md` | `/auditoria-stock` (un link viejo de Métricas a la auditoría abre acá) | Reportes → Auditoría de stock | Ver auditoría de stock |
| 25 | ML Ads | `ml-ads.md` | `/ml-ads-aportes` | Reportes → ML Ads | ML Ads y permiso para ver ganancias; Cupones: su propio permiso (ml_ads.ver_cupones) |
| 26 | Ventas ML | `ventas-ml.md` | `/ml-ventas-listado` | Reportes → Ventas ML | Acceso a Ventas ML |
| 28 | Dashboard TP-Link | `dashboard-tp-link.md` | `/dashboard-tplink` | Reportes → Dashboard TP-Link | Acceso al tablero de TP-Link |
| 29 | Ventas por Fuera (Operaciones por Fuera y Cargas de PDF) | `ventas-por-fuera.md` | `/metricas-ml?canal=fuera`, `/ventas-fuera-listado` y `/metricas-ml/cargas` | Reportes → Métricas (canal Por fuera), Reportes → Operaciones por Fuera y Reportes → Cargas de PDF | Acceso a las métricas de ventas por fuera; subir PDF y corregir líneas pide ventas_fuera.subir_pdf |
| 29b | Venta por fuera | `venta-por-fuera.md` | `/ventas-fuera-pedidos` | CRM → Venta por fuera | Cargar ventas por fuera (ventas_fuera.enter_orders); en pruebas, solo administradores |
| 30 | Tienda Nube | `tienda-nube.md` | `/dashboard-tienda-nube` | Reportes → Tienda Nube | Acceso al tablero de Tienda Nube |
| 30b | Mercado | `mercado.md` | `/mercado` | Reportes → Mercado | Ver datos de mercado (nubimetrics.ver) |
| 31 | Cálculos | `calculos.md` | `/calculos` | Reportes → Cálculos | Acceso a la calculadora de reportes |
| 32 | Últimos Cambios | `ultimos-cambios.md` | `/ultimos-cambios` | Reportes → Últimos Cambios | Acceso a la auditoría de productos |
| 34 | Cuentas Corrientes | `cuentas-corrientes.md` | `/cuentas-corrientes` | Reportes → Cuentas Corrientes | Acceso a Cuentas Corrientes |
| 35 | Empleados | `empleados.md` | `/rrhh/empleados` | RRHH → Empleados | Acceso a RRHH |
| 36 | Presentismo | `presentismo.md` | `/rrhh/presentismo` | RRHH → Presentismo | Acceso a RRHH |
| 37 | Sanciones | `sanciones.md` | `/rrhh/sanciones` | RRHH → Sanciones | Acceso a RRHH |
| 38 | Vacaciones | `vacaciones.md` | `/rrhh/vacaciones` | RRHH → Vacaciones | Acceso a RRHH |
| 39 | Materiales a Cargo | `materiales-a-cargo.md` | `/rrhh/cuenta-corriente` | RRHH → Materiales a Cargo | Acceso a RRHH |
| 40 | Horarios | `horarios.md` | `/rrhh/horarios` | RRHH → Horarios | Acceso a RRHH |
| 41 | Horas Extras | `horas-extras.md` | `/rrhh/horas-extras` | RRHH → Horas Extras | Acceso a Horas Extras |
| 42 | Sueldos | `sueldos.md` | `/rrhh/sueldos` | RRHH → Sueldos | Acceso a RRHH |
| 43 | Reportes | `reportes.md` | `/rrhh/reportes` | RRHH → Reportes | Acceso a RRHH |
| 44 | Proveedores | `proveedores.md` | `/administracion/proveedores` | Administración → Proveedores | Acceso a Proveedores |
| 45 | Compras | `compras.md` | `/administracion/compras` | Administración → Compras | Cualquiera de los permisos de Compras abre la página; cada pestaña pide el suyo |
| 45b | Compras nuevas | `compras-nuevas.md` (en pruebas: no se muestra en Ayuda) | `/administracion/compras-nuevas` | Administración → Compras nuevas | Usar productos de prueba, y el permiso de Compras de cada paso |
| 46 | Bancos | `bancos.md` | `/administracion/bancos` | Administración → Bancos | Acceso a Caja |
| 47 | Impuestos | `impuestos.md` | `/administracion/impuestos` | Administración → Impuestos | Acceso a Proveedores |
| 48 | Caja | `caja.md` | `/administracion/caja` | Administración → Caja | Acceso a Caja |
| 49 | Tickets | `tickets.md` | `/tickets` | Tickets → Tickets | Acceso a Tickets |
| 50 | Configuración Tickets | `configuracion-tickets.md` | `/tickets/admin` | Tickets → Configuración Tickets | Permiso de administración de Tickets |
| 51 | Ejemplos de Corrección | `ejemplos-de-correccion.md` | `/tickets/triage/ejemplos` | Tickets → Ejemplos de Corrección | Acceso a los ejemplos de corrección |
| 52 | Designer | `designer.md` | `/document-designer` | Documentos → Designer | Permiso para diseñar documentos |
| 53 | Gestión PMs | `gestion-pms.md` | `/gestion-pm` | Gestión → Gestión PMs | Permiso para gestionar PMs |
| 54 | Mis Sub-PMs | `mis-sub-pms.md` | `/mis-sub-pms` | Gestión → Mis Sub-PMs | Sin permiso propio: aparece si sos titular de alguna marca/categoría o si un administrador te habilita |
| 55 | Admin | `admin.md` | `/admin` | Gestión → Admin | Acceso al panel de administración |
| 56 | API docs | `api-docs.md` | `/api-docs` | Gestión → API docs | Permiso de administración para ver la documentación técnica |
| 56b | Acciones IA | `acciones-ia.md` | `/acciones-ia` | Gestión → Acciones IA | Permiso para que la IA modifique Pricing (mcp.escribir), solo administradores |
| 57 | Alertas | `alertas.md` | `/gestion/alertas` | Gestión → Alertas | Permiso para gestionar alertas |
| 58 | Envío Gratis | `envio-gratis.md` | `/free-shipping-alerts` | Gestión → Envío Gratis | Permiso para ver las alertas de envío gratis |
| 58a | Estado de WhatsApp | `estado-de-whatsapp.md` | `/whatsapp/estado` | Gestión → Estado de WhatsApp | Configurar WhatsApp (whatsapp.config) |
| 58b | Novedades | `novedades.md` | `/novedades` | Ayuda → Novedades | Sin permiso especial: la ve cualquier usuario con sesión iniciada |
| 58c | Ayuda | `ayuda.md` | `/ayuda` | Ayuda → Ayuda | Sin permiso especial: la ve cualquier usuario con sesión iniciada |
| 58d | Instalar Pricing y Fichaje | `instalar-las-apps.md` | Cualquier pantalla | Sin entrada en el menú: se instala desde el navegador | Sin permiso especial: cualquier usuario puede instalarlas |
| 59 | Notificaciones | `notificaciones.md` | `/notificaciones` | Sin entrada en el menú: se llega desde la campana de notificaciones | Acceso a Notificaciones |
| 60 | Perfiles de medidas | `perfiles-de-medidas.md` | `/perfiles-medidas` | Sin entrada en el menú: se llega desde la publicación en Tienda Nube | Permiso de administración de perfiles de Tienda Nube |
| 61 | Conectar una IA (ChatGPT, Claude, Cursor o Gemini) | `conectar-ia.md` | `/mcp/autorizar` | Sin entrada en el menú: se llega al conectar la aplicación de IA | Permiso para conectar aplicaciones de IA (mcp.conectar) |
