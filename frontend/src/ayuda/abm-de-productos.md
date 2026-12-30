# ABM de productos

Área: Productos
Ruta: Productos → ABM de productos
Permiso: Acceso a Productos para verla; editar la parte general requiere el permiso del maestro de productos (productos.editar_maestro), editar las specs el de specs (productos.editar_specs), cambiar las unidades por caja el de Depósitos de Gestión Full y pisar el costo SI el de override del costo SI (costo_si.override, de entrada solo administradores).

## Para qué sirve

Es el maestro propio de productos: todos los datos de cada producto en un solo lugar, para completarlos y corregirlos sin tocar GBP. Lo que se edita acá queda en el maestro propio; GBP no se modifica. Cada dato cambiado muestra al lado el valor que tiene GBP.

Para notebooks y PCs tiene además las **Specs técnicas** (procesador, memoria, pantalla, disco, sistema operativo, placa de video y, en PCs, gabinete, fuente, mother y refrigeración), para poder filtrar por ellas.

## Cómo se usa

1. A la izquierda está la lista de productos, ordenada por stock. Arriba elegí **Todos**, **Notebooks** o **PCs** (cada uno con su cantidad), buscá por nombre, EAN o código en **Buscar** o filtrá por **Marca**. **Specs incompletas** deja solo las notebooks y PCs a las que les falta algún dato. Debajo, **Bases, variantes y el resto** deja **Solo bases**, **Solo variantes** o las bases **Con variantes que no siguen a la base**, que son las que quedan por pasar (los sobrantes con FreeDOS no cuentan). Una base es una notebook que tiene variantes, las mismas que muestra su pestaña **Variantes**: una notebook sin variantes no es una base. Cada base dice cuántas variantes tiene y cuántas no la siguen. Los filtros se combinan entre sí y con la búsqueda, y se mantienen al abrir o guardar un producto. La columna **Specs** dice cuántos campos tiene completos cada una; la barra se pone verde cuando están todos. **Ver más** trae los siguientes.
2. Tocá un producto: a la derecha se abre su ficha con el nombre y, debajo, el item, la categoría, la marca y cuántas publicaciones de Mercado Libre tiene.
3. Cambiá lo que necesites y tocá **Guardar** (dice cuántos cambios va a guardar). Se guardan juntos los cambios de **General** y de **Specs técnicas**.

### Pestaña General

- **Identidad**: **Nombre**, **EAN**, **Código del fabricante**, **Marca**, **Categoría** y **Subcategoría**. La marca y la categoría se eligen de los maestros de marcas y categorías.
- **Logística y garantía**: **Garantía** (días), **Peso** (g), **Ancho**, **Largo** y **Alto** (cm) y **Unidades por caja**.
- Cada campo dice de dónde viene: **GBP** (el valor de GBP), **Overrideado** (lo cambiaron acá y es distinto de GBP) o **Sin dato**. Un campo overrideado muestra debajo **GBP:** con el valor de GBP y **Volver al valor de GBP**, que deja de nuevo el de GBP en el momento. Si vaciás un campo y guardás, también vuelve al de GBP.
- **Unidades por caja** es el mismo dato que se carga en **Gestión Full**: cambiarlo acá lo cambia allá. Para editarlo hace falta el permiso de Depósitos de Gestión Full; sin él se ve pero no se puede cambiar.
- **Tienda Nube**: el producto de Tienda Nube vinculado, con su nombre, id, SKU, precio y si está publicado. **Automático por SKU** quiere decir que lo vinculó la sincronización por SKU; **Manual**, que alguien lo eligió acá. **Cambiar** abre un buscador con sugeridos (**Mismo EAN** primero, después **Nombre parecido**) y la búsqueda por nombre o SKU; **Vincular** lo vincula al toque. **Desvincular** lo deja sin vínculo. Un vínculo manual no lo cambia la sincronización de TN.
- **Títulos y descripciones**: **Título ML**, **Título web**, **Descripción ML** y **Descripción web**. En **Tomar de** elegís de dónde sale cada texto: la publicación ganadora de Mercado Libre, **Tienda Nube**, **GBP**, el **Nombre** del producto o **Texto propio**. Un texto tomado de otro lado lo sigue cuando cambia; si lo escribís a mano pasa a **Texto propio** y queda fijo.
- **Precio, stock y canales · solo lectura**: costo de lista, **Costo SI** (el promedio con sell in que usan los cálculos; si el producto no tiene costo SI muestra el de lista con "(de lista)", y **Sin costo** si no hay ninguno), IVA, stock, precio de lista ML, proveedor, publicaciones vinculadas y si está publicado en Tienda Nube. El costo de lista (el de GBP) nunca se edita acá. El IVA viene de GBP: un cambio de IVA hecho en GBP llega a Pricing en alrededor de una hora (de 6 a 21 h). El campo **Costo** (el costo crudo de GBP) solo se ve con el permiso de ver costos (productos.ver_costos): sin él aparece «—». El **Costo SI** lo ve cualquiera que abra la ficha, también cuando muestra el de lista con "(de lista)".

### Pisar el costo SI

El **Costo SI** se puede pisar desde la ficha, como una carga manual de costo en GBP, pero sin tocar GBP: el costo de lista de GBP no cambia nunca. Desde el día que elegís, el costo SI del producto pasa a ser el valor que cargás (es el costo SI final: no se le descuenta nada más) y desde ahí sigue según lo que tildes.

- Al lado del **Costo SI**, una etiqueta muestra el override que rige, por ejemplo «Override desde 01/11 · fijo · Gabe».
- **Pisar costo SI** (solo con el permiso `costo_si.override`) abre el panel:
  - **Valor**: el costo SI nuevo, en la moneda del producto. Tiene que ser mayor a cero.
  - **Desde**: el día desde el que rige. Puede ser hacia atrás, pero no antes del arranque del costo SI del producto, ni una fecha futura. Rige por día: desde ese día entero.
  - **Se actualiza solo** (tildado de entrada): después del override, los cambios manuales de costo en GBP, las compras y los sell in que apliquen siguen moviendo el costo SI, como siempre. Sin tildar queda **Fijo hasta la próxima modificación**: nada mueve el costo SI (ni los cambios manuales de GBP, ni las compras, ni los sell in) hasta el próximo override o hasta que se quite. Las compras igual suman sus unidades al stock.
  - **Sell in que aplican** (solo con **Se actualiza solo**): un tilde por cada forma de cargar un sell in (**Productos**, **Marca**, **Categoría** y **Factura**) y, debajo, cada línea de sell in que alcanza al producto con su propio tilde.
  - **Sell out que aplican**: un tilde por cada tipo de campaña (**Por unidad**, **Porcentaje** y **Monto total**) y, debajo, cada campaña que alcanza al producto con su propio tilde.
  - Todo arranca tildado, que es lo de siempre. Destildar quiere decir «no aplica a este producto» mientras rija el override: un sell in destildado no baja el costo SI de este producto ni usa su tope con las facturas de este producto; un sell out destildado no cuenta las ventas de este producto (no suma ganancia ni usa su tope, que queda para los otros productos de la campaña). Destildar una forma de carga o un tipo deja afuera todas sus líneas o campañas.
  - **Motivo** es obligatorio. **Guardar** carga el override; si algo no se puede, el panel dice por qué.
- El costo SI se recalcula en unos minutos, con toda su historia desde el día del override. Las ventas de Mercado Libre de esos días se vuelven a congelar con el costo nuevo (con copia de respaldo del costo anterior), y se actualizan los markups y las métricas.
- **Historial**: cada override con su fecha desde, valor, si es fijo o se actualiza solo, el costo SI anterior, quién lo cargó y cuándo, el motivo y qué sell in y sell out quedaron afuera. **Quitar** (con el mismo permiso) pide un motivo y lo quita: es como si nunca hubiera existido, y el costo SI se recalcula sin él. Uno quitado sigue en el historial como **Quitado**, con quién, cuándo y por qué.

### Pestaña Specs técnicas (notebooks y PCs)

- Los campos van agrupados por componente, cada grupo con cuántos tiene completos. Cada campo dice de dónde salió: **ML** (la publicación ganadora), **ERP** (el nombre del producto), **Combo** (los componentes de la PC) o **Manual** (cargado a mano). Mientras no guardes, lo que escribiste dice **Manual · sin guardar**.
- Marcá **No aplica** en un campo que no corresponde (por ejemplo, la placa de video dedicada de una notebook que no tiene): queda vacío pero cuenta como completo.
- **Fijar** deja un dato como está: la carga automática ya no lo toca. Se guarda en el momento, sin **Guardar**, y debajo queda el candado con quién lo fijó y cuándo. Lo que se escribe a mano queda fijo al guardarlo. **Fijo · a mano** es un dato cargado antes de que se anotara quién lo hizo.
- **Soltar** lo deshace: el dato vuelve a ser automático y toma en el momento lo que dicen hoy las publicaciones y el título. Si ya nadie lo dice, vuelve el dato automático que tenía antes; si quedaría vacío, no se suelta y avisa.
- Fijar y soltar un dato de una base también vale para las variantes que la siguen, que muestran **Fijo en la base**. En la variante no se fija: se hace en la base.
- **Fijar** y **Soltar** requieren el permiso de editar specs.
- **Precargar de nuevo** vuelve a leer el producto de Mercado Libre, del nombre del ERP y del combo. Lo cargado a mano y lo marcado como **No aplica** no se pisa.
- Si el título de GBP dice **FDOS** o **FreeDOS**, el sistema es **FreeDOS**, aunque Mercado Libre diga otra cosa. Solo lo cambia una carga a mano.
- La carga automática de cada noche **nunca vacía un dato** que ya estaba: si la publicación o el título dejan de decirlo, queda el que había. La excepción es el dato de otro componente: si cambia el procesador, el sistema o la placa de video, no queda el modelo o la edición del anterior.
- En la **memoria**, el **disco** y el **sistema con su edición**, el **título** de GBP vale siempre más que las publicaciones.
- En los demás datos, el título decide cuando las publicaciones **se contradicen entre sí**. Si todas dicen lo mismo, valen las publicaciones. Una publicación finalizada o borrada solo le gana al título si otra que sigue activa o pausada dice lo mismo.
- Si las publicaciones se contradicen y el título no dice nada, queda el dato que había.
- Decir lo mismo con menos detalle no es contradecir: DDR5 en el título no reemplaza a LPDDR5, ni 15 pulgadas a 15,6, ni FHD a 1920x1200, ni LED o LCD a IPS, TN o VA.
- En una variante, lo que dice el final de su código (memoria, disco y Windows) vale más que su título y que sus publicaciones, siga o no a la base.
- La **pantalla** de una variante es la de su base, siga o no a la base: nunca se toma de sus publicaciones. Donde la base no tiene el dato, o lo tiene con menos detalle, la variante conserva el suyo. Lo cargado a mano en la variante no cambia.
- **FreeDOS** no lleva edición: la carga automática nunca deja «FreeDOS Pro».
- Una pantalla de **15** con resolución 16:9 (por ejemplo, 1920x1080) se guarda como **15,6**, que es la medida real.

### Notebooks base y sus variantes

Una variante es una notebook armada sobre otra: su código es el de la base más un guion y lo que cambia (por ejemplo, `-32WH` es 32 GB de RAM y Windows Home). Todo lo demás es **igual a la base**, incluido el sistema.

- **Corregir la base corrige sus variantes** en el mismo guardado. Antes de guardar, el aviso **Al guardar también se corrigen las variantes** muestra cada dato que cambia, en cuáles y cuáles **No cambian** porque su código o su título ya dicen otra cosa.
- Vaciar un dato de la base no borra el de la variante: cada una vuelve a su propio dato, si lo tiene.
- La pestaña **Variantes** de la base las lista con su RAM, disco y sistema; lo que cambia está resaltado.
- En la ficha de una variante, cada dato dice **Base** o **Código** y no se edita ahí: **Abrir la base** lleva a donde se corrige (este botón está en ABM de productos).
- **No se entiende «…»** quiere decir que el final del código no se puede leer. Con **Cargar a mano** se completan la RAM, el disco y el sistema de esa variante.
- **El título dice FreeDOS**, en una variante cuyo código dice Windows, marca una contradicción: hay que cargar el sistema a mano.
- **Sigue a la base**, en la pestaña **Variantes**, dice si la variante toma los datos de la base. Las que ya existían, y las que alguien cargó a mano antes de que llegara su base, empiezan sin tildar: conservan sus datos y se editan como siempre.
  - Al tildarla aparece **Qué va a cambiar**: cada dato, hoy y después, si sale de su código o de la base, y lo que **Se pierde**, con el motivo. Un dato vacío en la base no borra el de la variante: solo se pierde el que era de otro procesador, sistema o placa de video, o el que en la base figura como **No aplica**. No se guarda nada hasta tocar **Confirmar**; se cambian todas las tildadas juntas o ninguna. La tilde del título de la columna marca toda la familia.
  - Al destildarla, la variante conserva los datos que tiene y se vuelve a editar sola: corregir la base ya no la cambia. Los datos que tenía vacíos quedan vacíos hasta que alguien los cargue: ninguna precarga los completa.
  - Si el final del código no se entiende, no se puede tildar y dice qué datos perdería. Con **Cargar a mano** se cargan la RAM, el disco y el sistema en su ficha, y después se puede tildar.
  - Los **sobrantes** con FreeDOS no siguen a la base.
  - El **Historial**, debajo de la tabla, dice quién lo cambió y cuándo. **Deshacer** devuelve los datos anteriores del último cambio, mientras nadie haya cargado algo a mano después.
  - Cambiarlo requiere el permiso de editar specs.
- Una variante nueva aparece sola, ya con los datos de la base, a los pocos minutos de entrar en Pricing.

### Pestaña Imágenes (notebooks base)

Arma la imagen de la base y la de cada variante a partir de una sola foto: el logo del procesador, y la RAM, el disco, la pantalla y, si lo tiene, el Windows. Cada variante lleva sus datos; una variante nueva aparece sola. Verlas y descargarlas lo puede hacer quien ve Productos; subir la foto o un logo y marcar la pantalla requiere el permiso de editar specs.

1. **Subir foto**: una foto de frente de la notebook, con fondo blanco (JPG, PNG o WebP, hasta 10 MB).
2. Arrastrá los 4 puntos a las esquinas de la pantalla (también se mueven con las flechas del teclado), elegí si en la foto la pantalla está **En negro** o **Con Windows** y tocá **Guardar pantalla**. Se hace una sola vez; si después usás **Cambiar foto**, hay que marcarla de nuevo.
3. **Descargar zip** baja todas las que están listas, cada una con el código del producto como nombre.

- Con FreeDOS la pantalla sale en negro. Con Windows, si la foto tiene la pantalla en negro, se usa la de otra foto ya cargada que muestre Windows y tenga la misma forma. Si no hay ninguna, la imagen lo dice: alcanza con cargar una foto **Con Windows** en otra base.
- El **Logo** del procesador ya viene cargado para las líneas más usadas (**De fábrica**). **Cambiar logo** pone otro para todas las notebooks de esa línea y **Volver al de fábrica** lo deshace. Si una línea no tiene, **Subir logo**.
- La versión de Windows (10 u 11) sale del título de GBP. Si el título no la dice, la imagen dice solo **Windows Home** o **Windows Pro**.
- **El procesador no cuadra** quiere decir que la marca, la línea y el modelo no pueden ser los tres correctos (por ejemplo, Intel con Ryzen 3, o Core i5 con modelo 120U, que es Core 5). Esa imagen no se arma, para no mostrar un logo equivocado: hay que corregir las specs de la base.
- Una imagen en rojo dice qué le falta y no va en el zip. **Cargar a mano** lleva a las specs donde se completa.
- Los datos salen de las specs: al corregirlas, las imágenes cambian. Una variante que no sigue a la base se arma igual con la regla: lo que dice su código y, para lo demás, la base.
- Las imágenes solo se descargan: no se suben a Mercado Libre ni a Tienda Nube. Mercado Libre no acepta textos ni logos agregados en la foto de portada.

### Pestaña Mercado (con permiso Ver datos de mercado)

- Muestra cuánto vende **todo MercadoLibre** de este producto según Nubimetrics, al lado de nuestro **Stock** y **Precio lista ML**. Las cifras son aproximadas (**Aprox.**) y dicen la ventana que miden.
- La búsqueda viene cargada con el modelo (código de fabricante) y la marca; si el producto no tiene modelo, con el nombre. Se puede cambiar antes de buscar.
- No pide nada hasta tocar **Buscar en el mercado**. Repetir una búsqueda ya hecha no gasta cupo.
- **En el mercado** suma los modelos del mercado que son este producto: mismo EAN (sin importar los ceros adelante) o mismo modelo. Nunca se compara por el título.
- Si ningún modelo coincide, lo dice y muestra los que más venden en esa búsqueda: probá otro título o la marca.
- Si no hay datos (Nubimetrics apagado, sin cupo, sin respuesta, o la búsqueda no trae ninguna publicación), aparece **Sin datos de mercado** con el motivo. La ficha sigue funcionando igual.
- **Ver en Mercado** abre **Reportes → Mercado** con la misma búsqueda cargada; se busca al tocar **Buscar**.

## Preguntas frecuentes

- **¿Cambiar un dato acá lo cambia en GBP?** No. GBP no se toca: el maestro guarda su propio valor y muestra el de GBP al lado.
- **¿Por qué no puedo editar?** Ver la pantalla solo requiere acceso a Productos. Editar la parte general, las specs y las unidades por caja requiere cada uno su permiso; pedíselo a un administrador.
- **¿Pisar el costo SI cambia el costo en GBP?** No. Solo cambia el costo SI que usa Pricing; el costo de lista de GBP queda igual.
- **¿Por qué no veo Pisar costo SI?** Hace falta el permiso `costo_si.override`, que de entrada tienen solo los administradores.
- **¿Dónde más está esta ficha?** En **Publicaciones ML**, en el panel de un producto, pestaña **Ficha**.
