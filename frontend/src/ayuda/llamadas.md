# Llamadas

Área: CRM
Ruta: CRM → Llamadas
Permiso: Ver el registro completo de llamadas (clientes.ver_registro_llamadas), de fábrica solo para administradores. Para escuchar: Escuchar grabaciones de llamadas de clientes (clientes.escuchar_llamadas). Para ver el nombre de los clientes: Acceso a Clientes (clientes.ver).

## Para qué sirve

Muestra **todas** las llamadas de la central telefónica (Anura): entrantes, salientes, internas, perdidas y las que fueron al buzón, tengan o no un cliente. Se ve quién habló, con quién, cuánto duró, y se puede escuchar la grabación.

## Cómo se usa

- **Período:** abre en los últimos 7 días. El botón del calendario permite elegir cualquier rango.
- **Cliente o número:** desde 3 caracteres. Busca por el nombre del cliente o por cualquier parte del número.
- **Dirección, Quién, Resultado, Tiempo hablado** y **Con grabación** se combinan entre sí. En **Quién** están las personas y también los internos y grupos que todavía no son de nadie.
- Los **totales** de arriba son de todo el filtro, no solo de la página.
- **Fecha y hora, Hablado** y **Espera** ordenan la lista al hacer clic en el título.
- **Exportar a Excel** baja todas las llamadas del filtro, sin las grabaciones.

## Cómo leer cada fila

- **Una llamada es una fila**, aunque haya pasado por el preatendedor, un grupo y un interno. El camino se ve debajo de **Quién**: por ejemplo, Preatendedor → VENTAS → la persona que atendió.
- **Quién:** la persona del legajo que tiene ese interno. Si el interno no es de nadie, se ve su nombre en Anura. Con permiso sobre los legajos, **Vincular a una persona** lo suma al legajo.
- **Con quién:** el cliente, con enlace a su ficha; si no es de un cliente, el número. **Vincular a un cliente** suma el número a sus teléfonos, y todas las llamadas de ese número quedan a su nombre. Cuando cada uno trabaja en Odoo a su nombre, hace falta tu clave de Odoo: si no tenés una activa, tocá **Activar mi clave** en el aviso y vinculá de nuevo.
- **Número privado:** quien llamó ocultó su número.
- **Interna:** entre dos internos. **Quién** es el que llamó y **Con quién** el que recibió.
- **Resultado:** **Atendida** es una conversación con una persona. **Menú/preatendedor** solo escuchó el menú, y **Buzón** cayó en el correo de voz: ninguna de las dos suma tiempo hablado.
- **Hablado:** solo la conversación. **Espera:** el resto de la llamada, es decir el menú y el tiempo que sonó.
- **Tramo sin unir:** Anura la registra como parte de otra llamada, pero no hay certeza de cuál. Se muestra aparte en lugar de adivinar y no suma en los totales: arriba se dice cuántos hay.

## Escuchar una llamada

El botón de reproducir abre la grabación en la misma fila: pausa, adelantar o retroceder y velocidad (hasta 2x). Suena una por vez. Cada escucha queda registrada con quién y cuándo. Si dice **Sin grabación**, Anura no la grabó; si dice **Grabada**, falta el permiso para escuchar.

## Cada cuánto se actualiza

Las llamadas nuevas se leen de Anura cada 5 minutos y aparecen solas. Mientras suena una grabación, o en períodos de más de 3 meses, la lista no se actualiza sola.

- **Lectura detenida desde…:** Pricing no está pudiendo leer Anura desde esa hora. Las llamadas posteriores no se pierden: aparecen cuando la lectura vuelve.
- Una vez por día se compara la cantidad de registros con el informe de Anura. Si algún día no coincide, se avisa arriba. Ese número cuenta los registros de Anura, que son más que las llamadas: una llamada transferida son tres.
