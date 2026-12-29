# Seriar productos

Área: Operaciones
Ruta: Operaciones → Seriar productos
Permiso: Pedile a un administrador el permiso para seriar productos (deposito.load_serials). También hace falta el PIN de operador.

## Para qué sirve

Sirve para cargar la serie del fabricante de cada unidad que llegó, antes de venderla. Solo aparecen los productos que llevan serie; los demás se cuentan en Compras, Depósito.

La cantidad en stock no se escribe: es la cantidad de series cargadas. Una unidad que llegó y no tiene serie se ve como **Falta la serie** y todavía no se vende.

> La carga de series está apagada hasta que se decida usarla. Mientras tanto la pantalla lo avisa y no hay nada para cargar: las series se siguen cargando en GBP.
>
> También se puede encender **solo para los productos de prueba** (los PRUEBA-): entonces aparecen acá las compras y las ventas de esos productos, y las reales siguen igual que con la carga apagada.

## Cómo se usa

1. Ingresá tu PIN de operador.
2. Elegí la compra: **Seriar 6** quiere decir que hay 6 unidades sin serie. Podés buscarla por número o proveedor.
3. Pistoleá la serie de la caja. Cada una suma una unidad al producto que dice arriba.
4. Para pasar a otro producto de la compra, pistoleá su EAN o tocá su nombre.

Podés dejarla por la mitad: lo cargado queda guardado, y la compra sigue en la lista hasta que no falte ninguna. Con la última serie, si no faltan unidades, la compra queda **Controlada** sola.

## Cargar muchas de un archivo

1. Tocá **Subir un TXT** o **Subir un Excel** y elegí el producto. El TXT lleva una serie por renglón; el Excel, una por fila en la primera columna.
2. Para varios productos a la vez, en el Excel marcá **Subida múltiple**: cada columna es un producto, con el EAN en la primera fila y sus series abajo.
3. Elegí el archivo. Se ve **cómo quedaría**, producto por producto, sin guardar nada todavía.
4. Si pregunta **¿De qué compra son?**, el producto espera series en más de una compra: elegí la que corresponde. Hasta entonces no entra ninguna de esa columna.
5. Tocá **Cargar**. Las que quedaron afuera se bajan con su motivo: corregí el archivo y volvé a subirlo, las que ya entraron no se cargan dos veces.

Se lee solo la primera hoja del Excel. Para un producto tiene que haber **una sola columna**, sin números de fila al lado. Las celdas tienen que ser **texto**: si son números, Excel le saca los ceros de adelante y cambia los números largos. **Bajar un ejemplo** ya viene preparado.

Si un producto trae más series que unidades sin serie, no entra ninguna de ese producto hasta que saques las que sobran, aunque estén repartidas en varias columnas.

## Pistolear una venta

En **Ventas** están las que esperan sus unidades antes de facturarse, de la más vieja a la más nueva. Elegí una: dice qué buscar, cuántas faltan y por dónde sale. No se ven los precios.

1. Pistoleá la serie de cada caja, o el EAN si el producto no lleva serie. Las PC se pistolean parte por parte, o con el código de su prearmado (PRE-2026-7), que trae todas.
2. Si quedan varias iguales sin serie, escribí cuántas y tocá **Sumar iguales**. Si la caja no tiene EAN, tocá **No tiene EAN**.
3. Si la lectura no corresponde, dice qué es y no suma nada. Una serie que nadie cargó en Pricing se le pregunta a GBP: entra solo si está libre ahí.

Cuando está todo pistoleado, la venta sale de la lista y se puede facturar. La explicación completa está en **Venta por fuera**.

Una serie que ya está en una venta no se puede sacar de la compra: primero hay que sacarla de esa venta. Al deshacer el control de una compra con sus series, si alguna ya está en una venta dice cuáles son y en qué venta, y no toca nada. Lo mismo si el cliente la devolvió.

## Qué dice cada producto

- **Seriar 6**: llegaron 6 y ninguna tiene serie.
- **Faltan 4 de 6**: ya hay 2 cargadas.
- **6 de 6**: están todas.

## Si algo no se carga

- **Esa serie ya está cargada**: dice qué producto la tiene, quién la cargó y cuándo.
- **Leíste el EAN**: se leyó el código del producto en vez de la serie. Pistoleá la otra etiqueta de la caja.
- **Tiene un carácter que no se ve**: el lector agregó algo que no es de la serie. Leela de nuevo o escribila a mano.
- **Sobra 1**: ya tienen serie todas las unidades que llegaron de ese producto.
- Si cargaste una por error, tocá la cruz de la serie: la unidad sale del stock y vuelve a faltar.

- Para sacar **todas** las series de una compra juntas: en Compras → Depósito, abrí la compra y tocá **Deshacer el control y sacar las series**. Lo puede hacer un administrador, o quien tenga ese permiso.

Si la serie se carga y además avisa que **en GBP es de otro producto** o **ya salió**, revisá que sea la de esa caja. El aviso no la frena.

Para corregir una compra que ya tiene todas sus series, buscala por número o proveedor.

No se pueden seriar las compras sin orden en GBP ni las unidades sueltas: no se sabe cuántas llegaron de cada producto.

Un producto que lleva serie y no aparece, o al revés, está mal marcado: se corrige en la ficha del producto en GBP.
