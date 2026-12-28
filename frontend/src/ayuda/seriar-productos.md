# Seriar productos

Área: Operaciones
Ruta: Operaciones → Seriar productos
Permiso: Pedile a un administrador el permiso para seriar productos (deposito.load_serials). También hace falta el PIN de operador.

## Para qué sirve

Sirve para cargar la serie del fabricante de cada unidad que llegó, antes de venderla. Solo aparecen los productos que llevan serie; los demás se cuentan en Compras, Depósito.

La cantidad en stock no se escribe: es la cantidad de series cargadas. Una unidad que llegó y no tiene serie se ve como **Falta la serie** y todavía no se vende.

> La carga de series está apagada hasta que se decida usarla. Mientras tanto la pantalla lo avisa y no hay nada para cargar: las series se siguen cargando en GBP.

## Cómo se usa

1. Ingresá tu PIN de operador.
2. Elegí la compra: **Seriar 6** quiere decir que hay 6 unidades sin serie. Podés buscarla por número o proveedor.
3. Pistoleá la serie de la caja. Cada una suma una unidad al producto que dice arriba.
4. Para pasar a otro producto de la compra, pistoleá su EAN o tocá su nombre.

Podés dejarla por la mitad: lo cargado queda guardado, y la compra sigue en la lista hasta que no falte ninguna.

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

Si la serie se carga y además dice **GBP ya tiene esta serie**, revisá que sea la de esa caja. El aviso no la frena.

Un producto que lleva serie y no aparece, o al revés, está mal marcado: se corrige en la ficha del producto en GBP.
