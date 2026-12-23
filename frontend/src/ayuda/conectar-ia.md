# Conectar una IA (ChatGPT, Claude, Cursor o Gemini)

Área: Otras pantallas
Ruta: Sin entrada en el menú; se configura desde la aplicación de IA y Pricing muestra la pantalla de autorización (/mcp/autorizar).
Permiso: Pedile a un administrador el permiso para conectar aplicaciones de IA (mcp.conectar). Para que la IA además pueda modificar hace falta el permiso mcp.escribir (solo administradores).

## Para qué sirve

Permite que una aplicación de inteligencia artificial consulte Pricing en tu nombre. Desde un chat podés preguntar, por ejemplo, cómo vienen las ventas de una marca o qué publicaciones tienen poco stock, y la IA busca la respuesta en Pricing. Si sos administrador, la IA también puede hacer cambios (ver **Qué puede modificar la IA**).

Se pueden conectar:

- **ChatGPT** (cuentas Plus o Pro).
- **Claude**, en la web (claude.ai) o en la aplicación de escritorio.
- **Claude Code**, desde la terminal.
- **Cursor**, el editor de código.
- **Gemini CLI**, desde la terminal. La aplicación Gemini (gemini.google.com) y Gemini Enterprise todavía no se pueden conectar.

En todos los casos:

- Para quien solo tiene el permiso **mcp.conectar**, todo es de **solo lectura**: la IA no puede cambiar precios, publicaciones ni ningún otro dato. Para modificar hace falta además **mcp.escribir** (ver más abajo).
- Trabaja **con tus mismos permisos**: ve lo mismo que ves vos en la aplicación, ni más ni menos. Si no podés ver costos o ganancias, la IA tampoco.
- Puede consultar publicaciones de Mercado Libre, métricas de Mercado Libre, ventas de Mercado Libre y por fuera, la auditoría de stock, y productos con sus precios.
- Otras pantallas de Pricing se van sumando de a una. Para esas, la IA primero pide la lista de consultas disponibles y después hace la que necesita. En esa lista solo aparecen las consultas de las pantallas que vos podés abrir: si no tenés el permiso de una pantalla, la IA tampoco la puede consultar.
- Ya se puede consultar **Compras** (menú Administración): pedidos, órdenes de pago, notas de crédito, imputaciones, cuentas corrientes de proveedores, reconciliación, OC Match, catálogo de documentos, recepción en depósito, papelera, cheques y la pantalla de proveedores. Cada pestaña pide su mismo permiso: por ejemplo, los cheques solo los consulta quien tiene el permiso de la pestaña **Cheques** (tesoreria.gestionar_cheques). Los adjuntos se listan, pero la IA no descarga archivos.
- Para ver **órdenes de compra pendientes de recepción**, pedile a la IA «OC por recibir». Es el listado de Compras → Depósito → Por recibir, incluidas las órdenes en cuenta corriente. No es lo mismo que pendientes de pago.
- También **Productos y precios**: el listado de productos y el de Tienda, la ficha (categorías, marcas, especificaciones, vínculo con Tienda Nube), el maestro de productos propios, la calculadora, constantes de pricing, markups de Tienda, banlists, items sin MLA, PM por marca, costos de envío de operaciones. Las exportaciones a archivo no están disponibles desde la IA.
- Y de **Ventas y métricas**: el dashboard TP-Link, las listas de la reconciliación con Tienda Nube (banlist y categorías; el reporte no, porque se arma en vivo desde el ERP) y los perfiles de medidas de Tienda Nube.
- De **Sell in y sell out** (pantalla Sell in, permiso sell_in.ver): compras con sell in, bonos de marca, campañas de sell out (además con sell_out.ver), tacticals de los tipos que podés ver, cargas pendientes de aprobación y costos sell in sospechosos. Lo que en la pantalla es para cargar (operaciones del ERP, renovación y reparto de campañas) pide además el permiso de gestionar. Los adjuntos de cobranza se listan, pero la IA no descarga archivos.
- Los **dashboards de ventas**: ventas de Mercado Libre y su dashboard (la rentabilidad, con el permiso de ver rentabilidad), Ventas por fuera ML con su pestaña Rentabilidad (ves los mismos vendedores y las mismas cifras de costo, ganancia y markup que en la pantalla) y Tienda Nube con su Rentabilidad (la ganancia, solo con su permiso). Las exportaciones a archivo no están disponibles desde la IA.
- **Configuración y consultas generales**: comisiones y grupos de comisión, tipo de cambio, offsets (con los permisos de las pestañas Rentabilidad, de Productos o de Sell in), alertas, notificaciones (las tuyas; sin el permiso de ver costos no se muestran los costos de la venta), auditoría de cambios de productos (con los mismos costos ocultos que en la pantalla de auditoría, y lo de cada buzón de mail solo si lo tenés asignado), plantillas de documentos, tus sub-PMs y empresas. Cada una con el permiso de su pantalla; lo que la aplicación muestra a todos (la campana, las alertas de la barra, la calculadora) no pide permiso. La administración de usuarios, roles, permisos y conexiones de IA no está disponible desde la IA.
- De **Logística**: Gestión Full, colectas, logísticas y transportes, equipos, asignaciones de items sin MLA, pedidos en preparación (resumen y componentes), prearmado de combos, el ruteo Turbo (zonas, estadísticas, banlist), códigos postales, los totales por día, lotes e items de Envíos Flex y de Checkeo colecta (también desde Seguimiento de envíos), los totales y filtros de pedidos pendientes y las alertas de envío gratis. También los listados con destinatarios (nombre, dirección, teléfono), igual que en la web y con el permiso de cada pestaña: las etiquetas de Envíos Flex y de colecta (también desde Seguimiento de envíos), la búsqueda de un pedido para armar un envío manual, los pedidos pendientes y los envíos y asignaciones de Turbo (sin los nombres de los motoqueros). El costo de envío solo se ve con el permiso de configuración de Envíos Flex, como en la pantalla. Los pedidos de Tienda Nube que no están en Pricing, las etiquetas para imprimir, la exportación a Excel y quién hizo cada asignación o pistoleo no están disponibles.
- De **Clientes, Cuentas corrientes, Consultas y Caja**: los clientes con sus datos de contacto (teléfono, mail, dirección, CUIT), igual que en la pantalla Clientes y con su mismo permiso; las opciones y la búsqueda por documento del alta de clientes (con el permiso de crear clientes); los vendedores asignables; los saldos de cuentas corrientes de clientes y proveedores; el ranking de productos con sus totales y filtros (si solo ves tu ranking, la IA también ve solo el tuyo); las cajas y bancos con sus movimientos, categorías, etiquetas y documentos. La exportación a Excel y la descarga de archivos adjuntos no están disponibles.
- De **RMA, Claims, Traza, ML Ads y ML preguntas**: los casos de RMA con su cliente, sus items y costos (como en la pantalla RMA), las métricas, los proveedores de RMA, Control depósito, los envíos pendientes a proveedores y a clientes (con el permiso de gestionar RMA), los reclamos de Mercado Libre y sus contadores, la traza por cliente y por factura, los aportes y campañas de ML Ads (con el permiso de ver ganancia) y las preguntas, mensajes, ejemplos y pedidos de facturación de ML preguntas, cada pestaña con su permiso. Sin los nombres de quién creó o movió cada caso o aporte. No están disponibles la traza por serie o por venta de Mercado Libre, el detalle de un reclamo y sus mensajes (se consultan en vivo a Mercado Libre), los adjuntos de los reclamos ni la configuración del bot.
- De **Tickets**: tus tickets y los de tus sectores (los mismos que ves en la pantalla), el tablero, comentarios, historial, adjuntos (la lista, sin descargar archivos), propuestas y sectores. Los comentarios internos y la lista de asignables solo con el permiso para gestionar tickets.
- De **RRHH**: empleados (legajo, documentos, historial, datos bancarios), cuenta corriente y herramientas, presentismo y ART, sanciones, vacaciones, fichadas y horarios, y los reportes, con el permiso para ver RRHH; las horas extras, con su propio permiso. No incluye descargas de archivos ni exportaciones.
- Puede armar tablas de promociones por publicación: la promoción actual, las sugeridas por tipo (las mismas que marca el panel como **Sugerida**), la mejor de ellas (la de mayor markup c/ SO, con el sell out), el precio de venta y cuánto mejora el markup, en puntos y en %. Se puede filtrar por PM con el nombre, por ejemplo: *"haceme una tabla con los productos de Eli, promoción actual y mejor promoción con precio de venta y markup c/ SO"*. Si el nombre coincide con más de un PM, la IA pregunta cuál.

## Cómo se usa

La dirección del servidor es siempre `https://<dominio de pricing>/api/mcp`, con el mismo dominio con el que entrás a la aplicación. Al final de cada paso a paso se abre Pricing: si no tenés la sesión iniciada, ingresá con tu usuario y contraseña de siempre, revisá la pantalla **Conectar con Pricing** y tocá **Permitir**.

### ChatGPT

1. En ChatGPT, entrá a **Settings → Apps/Connectors → Advanced** y activá **Developer mode**.
2. Volvé a **Settings → Apps/Connectors** y creá un conector nuevo.
3. Poné un nombre (por ejemplo, Pricing) y la dirección del servidor.
4. En autenticación elegí **OAuth** y guardá.
5. Autorizá en Pricing. ChatGPT vuelve a abrirse con el conector listo.

### Claude (web o escritorio)

1. En Claude, entrá a **Customize → Connectors**, tocá **+ Add** y elegí **Add custom connector**. En planes Team o Enterprise lo agrega un Owner desde **Organization settings → Connectors**; después cada persona lo conecta.
2. Poné un nombre (por ejemplo, Pricing) y la dirección del servidor.
3. En las opciones de autenticación dejá **Use Claude's published identity**. No hace falta cargar ningún código de cliente.
4. Tocá **Connect** y autorizá en Pricing. La pantalla de autorización dice que la conexión vuelve a **claude.ai**.

### Claude Code

1. En la terminal, ejecutá:
   ```
   claude mcp add --transport http pricing https://<dominio de pricing>/api/mcp
   ```
2. Dentro de Claude Code escribí `/mcp`, elegí **pricing** y tocá **Authenticate**.
3. Se abre el navegador: autorizá en Pricing. La pantalla de autorización dice que la conexión vuelve a **localhost (en esta computadora)**.

### Cursor

1. Abrí el archivo `~/.cursor/mcp.json` (o `.cursor/mcp.json` dentro de un proyecto) y agregá:
   ```json
   {
     "mcpServers": {
       "pricing": {
         "url": "https://<dominio de pricing>/api/mcp",
         "auth": { "CLIENT_ID": "pricing-mcp-cursor" }
       }
     }
   }
   ```
   `pricing-mcp-cursor` es el código fijo de Cursor para Pricing. No lleva contraseña de cliente.
2. En Cursor, entrá a **Settings → MCP**. Debajo de **pricing** tocá **Needs login** (o **Connect**).
3. Se abre el navegador: autorizá en Pricing. La pantalla de autorización dice que la conexión vuelve a **localhost (en esta computadora)**, o a **www.cursor.com** si usás Cursor en la web.

### Gemini CLI

1. Abrí el archivo `~/.gemini/settings.json` y agregá:
   ```json
   {
     "mcpServers": {
       "pricing": {
         "httpUrl": "https://<dominio de pricing>/api/mcp",
         "oauth": { "enabled": true, "clientId": "pricing-mcp-gemini-cli" }
       }
     }
   }
   ```
   `pricing-mcp-gemini-cli` es el código fijo de Gemini CLI para Pricing. No lleva contraseña de cliente.
2. Dentro de Gemini CLI escribí `/mcp auth pricing`.
3. Se abre el navegador: autorizá en Pricing. La pantalla de autorización dice que la conexión vuelve a **localhost (en esta computadora)**.

La pantalla **Conectar con Pricing** dice qué va a poder hacer la IA:

- **quiere consultar y MODIFICAR Pricing**: tu usuario tiene el permiso **mcp.escribir**. Lo que decide es tu permiso, no lo que pidió la aplicación: aunque la aplicación pida solo consultar (ChatGPT lo hace), la conexión puede modificar.
- **quiere consultar Pricing** con la nota **Solo lectura: no tenés permiso para modificar (mcp.escribir)**: la aplicación pidió modificar, pero tu usuario no tiene el permiso, así que la conexión queda de solo lectura.
- **quiere consultar Pricing** sin nota: la aplicación solo pidió consultar y tu usuario no tiene el permiso **mcp.escribir**.

> Si te dieron el permiso **mcp.escribir** después de conectar, esa conexión sigue siendo de solo lectura. Para que pueda modificar, quitá el conector en tu aplicación de IA y volvé a conectarlo.

> Si tocás **Cancelar**, no se crea ninguna conexión y la IA queda sin acceso.

> Tocá **Permitir** solo si vos acabás de iniciar la conexión desde tu propia aplicación de IA. Si te llega un link de autorización que no pediste, cancelalo: quien lo mandó podría usar tu acceso.

Claude Code, Cursor y Gemini CLI quedan conectados **en esa computadora**. Si usás otra computadora, conectalos de nuevo desde ahí; cada una aparece como una conexión aparte.

## Qué puede modificar la IA

Solo con el permiso **mcp.escribir** (por ahora, solo administradores) y con la escritura de la IA encendida en **Gestión → Acciones IA**. La IA puede:

- Aplicar o quitar promociones de Mercado Libre, de a una o "todas las que mejoran x%" (x en puntos de markup: pasar de 12% a 17% es mejorar 5).
- Pausar o activar publicaciones.
- Cambiar precios de lista, de a uno o en forma masiva, precios en cuotas y precios mayoristas. No cambia el precio de la publicación en Mercado Libre directamente: se mueve con las promociones o con el precio de lista, como cuando lo hacés vos.
- En **Tienda**, cambiar el markup **Sugerido** de un producto (con el permiso de gestionar markups de Tienda) y el **%** de **Web Transf.** (con el permiso de Web Transferencia), igual que al editarlos en la pantalla. Si el producto no participa de Web Transferencia, la IA lo activa solo si se lo pedís. No la desactiva, y deja como estaban **preservar %** y **sigue Clásica**. El Sugerido lo podés pedir de tres formas: lo que se suma a la Clásica, el markup final o el precio final; el plan dice cuál usó.
- Cargar el **Sugerido de un producto sin Clásica**: el Sugerido se suma a la Clásica, así que en el mismo pedido decile con qué markup cargarla, uno para todos o por producto. Por ejemplo: *"poné Sugerido 7% a estos SKU; a los que no tienen Clásica cargásela al 30%"*. Si no lo decís, la IA te lo pregunta. El plan muestra los dos precios y con una sola confirmación se cargan la Clásica y después el Sugerido. Nunca pisa una Clásica que ya exista.
- Cargar el **primer precio** de un producto: Clásica, PVP o cuotas. Para la primera Clásica hace falta el permiso para aprobarla (mcp.aprobar_primera_clasica); sin ese permiso, el plan espera en **Gestión → Acciones IA → Por aprobar**. Si la regla de borrado automático por falta de stock se llevaría esa Clásica, el plan lo avisa.

Siempre con estas reglas:

- **Plan y confirmación**: primero la IA arma un plan con exactamente lo que va a cambiar (cada fila con el valor actual y el nuevo) y te lo muestra. Solo aplica cuando vos confirmás; sin confirmación no se escribe nada. La confirmación es una sola: después del sí, la IA no vuelve a preguntar. Si un precio cambió entre el plan y la confirmación, esa fila no se escribe, el resto sigue y la IA te muestra un plan nuevo con los valores de ahora, listo para confirmar.
- **Los precios no tienen tope**: podés pedir cualquier suba, baja o primera carga, también con markup negativo. El plan muestra primero lo que conviene mirar, con el precio anterior, el nuevo, el % y el markup: cambios de más de 10% para arriba o para abajo, primeras cargas, precios por debajo del costo y precios o promociones que quedan fuera de la banda de markup (C1) de Promociones. Son avisos: si confirmás, se aplican, y el aviso queda en **Acciones IA**.
- **Lo que se mueve junto con la lista**: al cambiar una Clásica o un PVP se recalculan sus cuotas y, con la Clásica, la Web Transferencia que la sigue. El plan lo dice en una línea, con el precio de ahora y el que queda.
- **Piso de Web Transferencia**: si pedís un % que queda debajo del piso de Setup Markups, el plan avisa y, si confirmás, se guarda el que pediste. Los recálculos (costo, dólar, Clásica) lo respetan. El producto vuelve al piso cuando alguien guarda su Web Transf. desde la pantalla, usa **Calcular Web Transf.** o deshace el cambio.
- **Límites solo si los pedís vos**: si querés, agregá límites a una orden (máximo de items, % de cambio máximo, markup mínimo). Las filas que se pasan quedan bloqueadas. Por ejemplo: *"aplicá todas las promos que mejoran 5%, máximo 30 publicaciones, markup mínimo 12%"*. Si la IA pone un límite que no pediste, decile que repita el plan sin él.
- **Lo que no se puede calcular no se aplica**: por ejemplo, un producto sin costo o sin IVA, o un markup que deja el precio en 0 o menos. La fila bloqueada dice qué falta.
- **Tus permisos**: la IA solo puede hacer lo que podés hacer vos en la aplicación.
- **Deshacer**: cada cambio queda en **Gestión → Acciones IA**, con quién lo pidió, desde qué aplicación, el antes y el después y el motivo. Desde ahí se deshace con **Deshacer** (una acción) o **Deshacer plan** (toda la orden), y vuelve al valor de antes. Si el producto no tenía precio, vuelve a quedar sin precio. Hay tres excepciones: un precio que alguien cambió después no se pisa (tampoco una cuota: si alguien editó una, la Clásica o el PVP no se deshacen y la fila dice cuál), una promo que Mercado Libre ya no ofrece no se puede volver a aplicar y, si el dólar o el costo cambiaron, la Web Transferencia vuelve a su % de antes con el precio recalculado (si hoy no se puede calcular, por ejemplo porque el producto quedó sin costo, vuelve el precio de antes y el resultado lo dice). Al deshacer una Clásica, si la Web Transferencia que la sigue no se pudo recalcular, el resultado dice por qué y en qué precio quedó.

### Si la IA sigue hablando de topes o límites

La aplicación de IA guarda una copia de lo que Pricing le explica. En ChatGPT hay que actualizarla a mano:

1. Entrá a la configuración de ChatGPT, a la parte de aplicaciones o conectores, y abrí la conexión de Pricing.
2. Tocá **Refresh** (Actualizar). En un ChatGPT de empresa lo hace el administrador de ese espacio.
3. Empezá un chat **nuevo**: los que ya estaban abiertos siguen con la explicación anterior.

Si no aparece ese botón, quitá la conexión y volvé a conectarla.

## Mail

Si tenés el permiso **Ver mail** (mail.ver), la IA lee los buzones que tenés asignados, y solo esos: busca mails, los abre (cada lectura queda en la auditoría) y ve tus borradores.

Guardar un borrador o enviar es escribir, así que pasa por las mismas reglas que cualquier cambio de la IA: hace falta **mcp.escribir**, una conexión que pidió poder modificar y la escritura de la IA encendida en **Gestión → Acciones IA**. Además:

- **Guardar un borrador** pide **Ver mail** (mail.ver). Aparece en **CRM → Mail → Borradores** marcado **IA**, para que lo revises y lo envíes vos.
- **Enviar** pide **Enviar mail** (mail.escribir). Sale desde tus buzones, con hasta 10 destinatarios por campo, y queda en la auditoría como hecho desde la IA.

## Mensajes que pueden aparecer

- **El pedido de conexión venció o ya se usó. Volvé a conectar desde la aplicación de IA.** El pedido dura unos minutos y sirve una sola vez. Repetí la conexión desde la IA.
- **No tenés permiso para conectar aplicaciones de IA (mcp.conectar). Pedíselo a un administrador.** Tu usuario no tiene el permiso para conectar aplicaciones de IA.
- **redirect_uri no permitido para este cliente** o **cliente no autorizado**: la aplicación de IA o su configuración no está habilitada. Revisá que el código de cliente esté escrito tal cual (Cursor y Gemini CLI) y avisale a un administrador.

## Revocar una conexión

Un administrador puede cortar el acceso en cualquier momento: **Gestión → Admin → Usuarios**, elegir el usuario, tocar **Editar** y, en la sección **Conexiones de IA (MCP)**, tocar **Revocar** en la conexión y confirmar con **Sí, revocar**. La IA deja de poder consultar desde ese momento; para volver a usarla hay que conectarla de nuevo.

Si a un usuario se le quita el permiso **mcp.conectar** o se lo desactiva, todas sus conexiones dejan de funcionar. Si se le quita solo **mcp.escribir**, la IA deja de poder modificar en su nombre pero puede seguir consultando.

## Preguntas frecuentes

**¿La IA puede modificar algo en Pricing?**
Solo si tenés el permiso **mcp.escribir** (por ahora, administradores), la escritura de la IA está encendida y confirmás el plan. Sin ese permiso, todo es de solo lectura.

**¿Cómo deshago algo que hizo la IA?**
En **Gestión → Acciones IA**, con **Deshacer** en la fila. Una promo que Mercado Libre ya no ofrece no se puede volver a aplicar. Los cambios de Sugerido y Web Transf. de Tienda también se deshacen desde ahí.

**¿Ve más de lo que veo yo?**
No. Usa tus mismos permisos, así que ve exactamente lo que ves vos en la aplicación.

**¿Tengo que crear un usuario o una contraseña nueva?**
No. Ingresás con tu usuario de siempre.

**¿Puedo usar la aplicación Gemini del celular o de gemini.google.com?**
Todavía no. Por ahora Gemini se conecta solo con Gemini CLI.
