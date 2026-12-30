# ML Ads

Área: Reportes
Ruta: Reportes → ML Ads
Permiso: Aportes y Display piden ML Ads (ml_ads.ver) y, además, permiso para ver ganancias (ml_metricas.ver_ganancia); la pestaña Cupones pide su propio permiso (ml_ads.ver_cupones); gestionar aportes pide ml_metricas.gestionar_aportes_ads.

## Para qué sirve

Reúne la publicidad de MercadoLibre en pestañas:

- **Aportes**: los aportes que las marcas hacen a las campañas de Product Ads. Ese monto deja de restarse en Métricas ML. Cada aporte puede ser un porcentaje o un monto fijo sobre un rango de fechas, con una forma de liquidación.
- **Display**: las campañas de Display de la cuenta, con su costo, su rendimiento y las ventas que MercadoLibre les atribuye.
- **Cupones**: cuánto se gastó en cupones aplicados en las ventas del rango, agrupado por cupón, tienda, publicación o campaña. Es solo un reporte: no cambia Métricas ML (el cupón ya está descontado ahí).

Arriba dice **ML Ads** y debajo están las pestañas **Aportes**, **Display** y **Cupones**. La pantalla abre en **Aportes**; el link a Display o Cupones las abre directo (`?tab=display` / `?tab=cupones`).

Cada pestaña aparece solo si tenés su permiso. Quien tiene solo el permiso de Cupones ve únicamente esa pestaña.

Un usuario con **Acceso solo TP-Link** ve solo la pestaña **Cupones**, con los cupones de su tienda: sin la agrupación por tienda, sin el nombre de la tienda y sin los aportes ni el neto de las campañas.

En el **celular**, corré las tablas de costado: el nombre de la campaña, la marca o el cupón queda siempre a la vista. Tocá una fila para verla completa, con sus botones.

## Pestaña Aportes


Arriba de la pestaña dice **Aportes de marcas (Ads ML)** y aclara que lo que una marca paga de una campaña de Product Ads deja de restarse en Métricas ML. El selector de marca no ofrece marcas sin ningún producto en stock, salvo que estén en **Admin → Marcas sin stock**; la marca de un aporte ya cargado se sigue viendo al editarlo.

Elegí el rango de fechas (Desde/Hasta). Se muestran tarjetas KPI: Costo Ads del período, Aporte de marcas, Costo neto y Campañas con aporte.

Debajo hay un buscador por campaña, un filtro **Todas / Con aporte / Sin aporte** y un filtro por anunciante. La tabla lista las campañas con costo del período, aporte, neto y los aportes cargados. Debajo del nombre de cada campaña van su anunciante y su ID; el estado es un punto verde (**Activa**) o gris (**Pausada**). Cada aporte cargado ocupa una línea con valor, liquidación (**Todo** o **Diferencia**), rango y, si tenés permiso de gestión, editar y borrar; esas partes quedan alineadas entre filas. El botón **Aporte** de la última columna agrega un aporte a esa campaña.

El botón **Agregar aporte** (si tenés permiso) crea un aporte nuevo.

### Cargar un aporte

- **Marca**: es obligatoria y se elige de la lista de marcas, la misma que usan Productos y Sell-in. Así los totales de una marca no se parten por cómo se escribió.
- **Canal**: va después de la marca. **Product Ads** carga el aporte a una campaña de Product Ads. **Display** carga el aporte a una campaña de Display, o a **Toda la cuenta Display** del anunciante: en ese caso cubre todas sus campañas de Display en el rango. **Cupón** carga el aporte a una campaña de cupón del vendedor (también a las de octubre y noviembre cargadas a mano): el porcentaje es del costo del cupón que pagamos nosotros (el cargo **coupon_fee**), y el formulario muestra **Costo del cupón en el rango**. La lista trae las campañas activas en los últimos 90 días. El canal **Cupón** aparece solo con permiso para ver cupones.
- **Resumen de Display**: con Canal **Display**, el formulario dice cuánto gastó Display en el rango y cuánto cubre el aporte. Por ejemplo: "En el rango, Display gastó $ 1.200.000,00; este aporte cubre $ 300.000,00".
- **Al editar**: el canal y la campaña quedan fijos. Para cambiarlos, borrá el aporte y cargalo de nuevo.
- **El monto incluye IVA**: aparece con un monto fijo. Marcalo si copiaste el monto de una factura con IVA; se guarda sin IVA, que es como viene el costo de Ads.
- **Monto mayor al costo**: si un monto fijo que "Se recibe todo" supera el costo de la campaña en el rango, el neto queda negativo. Para guardarlo tenés que marcar **Confirmo que el aporte supera el costo de la campaña en el rango** (en un aporte a toda la cuenta de Display dice "de la cuenta de Display"). Si después cambiás el canal, la campaña, el tipo, el monto, si incluye IVA, las fechas o cómo se liquida, la casilla se desmarca y se vuelve a pedir.
- **Aviso de datos**: si el rango termina después del último día con datos de Ads, el formulario lo avisa. El aporte que cuenta va a cambiar cuando lleguen esos días.

### Vista Por aporte

Debajo de la descripción hay un selector **Por campaña / Por aporte**. **Por campaña** es la tabla de siempre. **Por aporte** lista cada aporte cargado del rango, de Product Ads, de Display y de campañas de cupón:

- **Tarjetas**: **Aportes del período** (total, cuántas marcas y aportes), **Product Ads** y **Display** (cada uno con el porcentaje de su costo que cubren) y **Sin campaña**: el costo de Product Ads sin campaña, que ningún aporte cubre.
- **Por marca**: cuánto aportó cada marca en el rango y su parte del total, de mayor a menor. La barra violeta es una marca que solo aporta a Display.
- **Filtros**: buscador por marca o campaña, **Marca** y **Todos / Product Ads / Display / Cupón**.
- **Canal**: cada fila lleva su etiqueta, **Product Ads**, **Display** o **Cupón** (aporte a una campaña de cupón). Los aportes de cupón se suman a la ganancia en Métricas ML (**Total c/ SO y cupones**).
- **Columnas**: Marca, Canal, Campaña / Alcance (un aporte de Display a toda la cuenta dice **Toda la cuenta Display** y **Cuenta completa**), Tipo, Valor, Rango, Cubre en el período, Cargado (quién lo cargó y cuándo, y si se editó) y Acciones.
- **Acciones**: el lápiz edita el aporte, de Product Ads, de Display o de cupón; el reloj abre su historial; el tacho lo borra.
- **Historial del aporte** (reloj, no hace falta permiso de gestión): cada cambio del aporte, del más viejo al más nuevo, con quién lo hizo y cuándo (hora de Argentina). **Cargado** muestra con qué se cargó; **Editado** muestra solo lo que cambió, con el valor anterior tachado. Un aporte borrado sale de la lista, así que su historial ya no se abre desde la pantalla (queda guardado quién lo borró y cuándo).
- Un aporte cargado antes de que existiera el registro de cambios muestra como **Cargado** a quien figura como su creador.

### Filtros y columnas

Filtros: rango de fechas, búsqueda por campaña, segmento (todas/con aporte/sin aporte), anunciante.

Columnas: Campaña, Estado, Costo del período, Aporte, Neto, Aportes cargados y, con permiso de gestión, una última columna con el botón **Aporte**.

**Costo del período** suma el gasto de los anuncios de la campaña, el mismo que usa Métricas ML; así el **Neto** coincide con lo que Métricas ML descuenta.

### Botones y acciones

- **Agregar aporte**: crea un aporte (si tenés permiso de gestión).
- Ícono de editar: modifica un aporte.
- Ícono de borrar: elimina un aporte (con confirmación).
- **Aporte**: agrega un aporte a una campaña.

## Pestaña Display

Arriba a la derecha elegí el rango con **Desde** y **Hasta**; al lado se ve cuántos días tiene. **Actualizar** vuelve a pedir las cifras del rango. La pestaña **Display** muestra cuántas campañas están activas (por ejemplo **4 Activas**).

Se muestran cuatro tarjetas del período:

- **Costo Display**: lo gastado, sin IVA, como lo informa MercadoLibre.
- **Ventas atribuidas**: las ventas que MercadoLibre atribuye a Display, con las unidades vendidas y la variación contra el período anterior del mismo largo (por ejemplo **+18,4 % vs per. ant.**). Si a alguno de los dos períodos le faltan días de Display sin guardar, en lugar del porcentaje dice **Sin comparación** y cuántos días faltan.
- **ROAS consolidado**: ventas atribuidas / costo.
- **Impresiones & clics**: las impresiones, con los clics, el CTR, el alcance y el CPM.

Debajo, el gráfico **Costo diario por campaña** muestra lo gastado cada día, con una barra por día dividida por campaña. La leyenda lista las campañas que gastaron en el rango, con su total. Un día sin gasto vale cero; un día que todavía no se trajo de MercadoLibre queda vacío.

En la tabla **Campañas**, el filtro **Todas / Activas / Pausadas** y el buscador por nombre o ID filtran lo que ya está cargado.

Columnas: Campaña (con su ID), Estado, Objetivo, Vigencia, Costo, Impresiones, Alcance, Clics, CTR, CPM, CPC, Ventas atrib., Unid., ROAS. La fila **Total** suma las campañas visibles, dice cuántas son y cuántas están activas y pausadas, y recalcula CTR, CPM, CPC y ROAS sobre esas sumas. Abajo dice cuántas campañas se están mostrando del total.

Con la flecha al lado del nombre se abre la **tendencia diaria** de la campaña: su costo de cada día del rango, la **inversión promedio diaria** (lo gastado dividido por los días guardados del rango) y el **retorno diario pico** (el día con mejor ROAS). Una campaña sin días en el rango dice "Sin actividad en el período".

- Un **—** en CTR, CPC, CPM o ROAS quiere decir que no hay base para calcularlo (por ejemplo, una campaña sin clics no tiene CPC). No es cero. Una campaña sin actividad muestra sus ceros reales.
- El **Alcance**, como las demás cifras, es la suma del alcance de cada día: una persona alcanzada dos días (o por dos campañas) cuenta dos veces.
- Si faltan días de Display sin guardar en el rango, aparece un aviso: las cifras pueden estar incompletas. Si **Desde** queda después de **Hasta**, la pantalla pide un rango válido y no muestra cifras.

MercadoLibre conserva solo 90 días de métricas de Display; por eso se guardan a diario.

## Pestaña Cupones

Arriba a la derecha elegí el rango con **Desde** y **Hasta** (día de acreditación de la venta) y **Actualizar**. **CSV** baja el resumen que ves en pantalla.

Las tarjetas del período muestran:

- **Cargo vendedor**: lo que bancamos nosotros del cupón: el cargo **coupon_fee** que ML cobra en el pago, neto de una devolución parcial. Un cupón que paga ML vale cero. Es la misma cifra que **Presupuesto consumido** en **Campañas de cupón**.
- **Total cupón**: el descuento total del cupón.
- **Ventas**: cuántas órdenes del rango tuvieron ese cupón.
- **Unidades**: ítems con cupón.

Debajo, **Agrupar por** cambia la tabla: **Cupón** (la campaña MeLi del cupón, `meli_campaign`; si no viene, **Sin campaña**), **Tienda** (la tienda de la campaña de la venta; si la venta no tiene campaña, la tienda oficial *actual* de sus publicaciones), **MLA** o **Campaña**. Las unidades se cuentan una vez por ítem de la orden; por tienda, son todas las unidades de cada venta. La fila de cada tienda es igual a su fila **Total** en **Campañas de cupón** del mismo rango. La fila **Total** suma el período. Si **Desde** queda después de **Hasta**, la pantalla pide un rango válido y no muestra cifras.

### Campañas de cupón: lo que dice ML contra nuestras ventas

ML no dice en cada venta qué campaña de cupón (`C-MLA…`) usó. Por eso el sistema guarda cada hora las campañas de cupón del vendedor tal como las informa ML (presupuesto, restante y cupones usados) y asigna cada cupón **que pagamos nosotros** a una campaña:

- Un cupón lo pagamos nosotros cuando ML nos cobra el cargo **coupon_fee** en el pago de la venta. Ese cargo es lo que cuenta como gasto, aunque ML no haya informado la línea de descuento de la venta. Los cupones que paga ML no entran.
- La campaña tiene que estar **vigente** en la venta, ser de la **misma tienda** que la venta, y la compra tiene que llegar a su **monto mínimo**. Además, su porcentaje tiene que coincidir con el descuento, o el descuento tiene que ser justo su **tope**. El monto mínimo y el tope se comparan con **todo el carrito**: si una compra se partió en varias órdenes, se suman las que tienen cupón nuestro. Una campaña con un tope menor que ese cupón nunca toma la venta.
- Si coinciden varias, decide la cantidad de **cupones usados** que informa ML: la venta va a la campaña que todavía tiene usos sin cubrir con nuestras ventas. ML cuenta **compradores distintos**, no órdenes: dos compras de la misma persona son un uso. Si a ninguna le quedan usos, va a la que tiene más; una que ML informa con 0 usos queda última. Entre campañas iguales en eso, o si no se conocen los usos de ninguna, va a la **más antigua** (la que empezó primero; si empezaron juntas, la de número más bajo). Si no coincide ninguna, queda en **Sin asignar**.
- Debajo de la tabla, **Elegir campaña** lista esas ventas: la campaña que les dio la regla ("(según uso en ML)" o "(la más antigua)") o **Sin asignar**. Con permiso de gestión de aportes se elige otra campaña y se toca **Asignar**; una venta con varias campañas solo puede pasar a una de ellas. Se muestran las primeras 50. Lo que se elige vale para **toda la venta**, porque ML aplica un solo cupón por venta.

Cada campaña muestra las mismas columnas que la pantalla de cupones de ML:

- **Ventas brutas**: el total de las ventas con el cupón (precio por cantidad de sus ítems).
- **Unidades vendidas**: las unidades de esas ventas.
- **Cantidad de ventas**: cuántas órdenes usaron el cupón. Puede ser mayor que los cupones de **Según ML**, que cuenta compradores distintos.
- **Presupuesto consumido**: la suma del cargo **coupon_fee**.
- **Retorno de inversión**: Ventas brutas dividido Presupuesto consumido.
- **Aportes**: lo que cubren los aportes de cupón de la campaña en el rango; **Neto**: Presupuesto consumido menos Aportes. Con permiso de gestión de aportes, cada campaña tiene el botón **Aportes** al lado de su nombre: abre el detalle de la campaña con sus aportes del rango. Ahí **Editar** cambia un aporte y **Agregar aporte** abre el formulario con el canal **Cupón** y esa campaña ya elegidos. Un usuario solo de TP-Link no ve **Aportes** ni **Neto**.

Cómo se cuentan las ventas:

- Solo cuentan las órdenes con un pago aprobado, en mediación o devuelto, fechadas por la **acreditación** del pago.
- Una orden **cancelada** o **devuelta entera** no suma: aparece aparte como **devuelta**, para poder cruzarla con ML (ML puede seguir contando ese cupón como usado).
- Una **devolución parcial** deja la orden y cuenta el cupón y el total **netos** de la parte devuelta.
- Nuestras ventas se cuentan **en el rango elegido**, igual que en **Agrupar por Tienda**. Las cifras de ML son de **toda la vida de la campaña**: para compararlas con ML, elegí un rango que cubra la campaña entera.
- Cada tienda termina con filas aparte para las ventas con cupón que no están en ninguna campaña: **Sin asignar** (no coincide ninguna), **Devueltas o canceladas** (con su cargo entero) y **Cupón pagado por ML** (cargo cero). La fila **Total** de la tienda suma las campañas y esas filas, y es igual a la fila de esa tienda en la tabla de arriba agrupada por **Tienda**.
- Al tocar la fila **Cupón pagado por ML** se abren sus ventas, de la más nueva a la más vieja: **Orden**, **Fecha** (la acreditación del pago), **Publicación** (con link a ML), **Tienda** y **Ventas brutas**, de a 50 por página. Arriba se cambia de tienda; **Sin tienda** junta las ventas de las que no se pudo saber la tienda: su publicación no figura con una tienda oficial conocida, o la venta tiene publicaciones de más de una. Si la publicación ya no está en el sistema, se usa la tienda que quedó guardada con la venta; esto vale para todas las ventas con cupón. Quien solo tiene acceso a la tienda TP-Link ve ahí únicamente las ventas de esa tienda.
- **Corte de ML**: la última vez que se leyeron las campañas de ML. Una diferencia chica contra la pantalla de ML puede ser porque las dos se miraron en momentos distintos.
- Las campañas **terminadas de octubre y noviembre de 2026** se cargaron a mano, copiadas de la pantalla de ML, porque ML solo informa las campañas vigentes. De ML tienen solo la **Cantidad de ventas** de esa pantalla, que se usa como sus **cupones usados** para decidir las ventas en las que coinciden varias campañas; por eso **Según ML** muestra **—**. El **Presupuesto consumido** de las campañas con más ventas de TP-Link (las de seguidores) queda cerca del de ML. Otras cifras pueden diferir bastante: por ejemplo, las **Ventas brutas** de **TO TP-LINK FOL** en noviembre y las dos campañas **Carritos abandonados** de Gauss en octubre. Una parte de la diferencia es que la pantalla de ML incluye las ventas canceladas, y acá van aparte, en **Devueltas o canceladas**.
- Quien solo tiene acceso a la tienda TP-Link ve solo las campañas, las ventas y las líneas de cupón de esa tienda, y solo puede elegir campañas de esa tienda.

## Preguntas frecuentes

**¿Qué formas de liquidación hay?**
"Se recibe todo" (full) y "Se devuelve la diferencia" (refund_difference).

**Cargué un monto con IVA, ¿por qué se ve otro valor?**
Si marcaste **El monto incluye IVA**, se guarda sin IVA (dividido por 1,21), igual que el costo de Ads con el que se compara.

**¿Qué pasa si borro un aporte?**
Deja de verse en la tabla y el costo que cubría vuelve a descontarse en Métricas ML. El aporte no se pierde: queda guardado como borrado, con quién lo borró y cuándo, y se puede volver a cargar el mismo rango.

**¿Por qué veo un aviso de permiso?**
Aportes y Display piden ML Ads y el permiso para ver la ganancia de Métricas ML. Cupones pide su propio permiso; sin **Acceso solo TP-Link**, ver los cupones de todas las tiendas pide además ML Ads y el permiso para ver la ganancia.
