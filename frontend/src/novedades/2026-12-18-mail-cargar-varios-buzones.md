# Mail: cargar varios buzones de una vez

Área: CRM

**Resumen ejecutivo:** en **Admin → Mail** hay un botón nuevo, **Cargar varios**. Pegás las filas de tu planilla (o subís un CSV) y se crean todos los buzones juntos, en vez de uno por uno.

## Cómo se usa

- Tocá **Cargar varios** y pegá las filas copiadas de la planilla, con el encabezado: **Cuenta**, **Mail** y **PW**, en cualquier orden. La columna del servidor y cualquier otra se ignoran. También podés **Subir CSV**.
- Tocá **Revisar**: cada fila dice si se crea o por qué no (mail inválido, ya existe, repetido en la lista, falta la contraseña o el dominio no está cargado en **Dominios**).
- Tocá **Crear**: se crean las filas que estaban bien, con los servidores de su dominio, la dirección como usuario y la contraseña cifrada. Al final ves fila por fila qué se creó y qué no.
- Los buzones quedan sin asignar: asignalos después con el botón de personas. La conexión no se prueba sola; usá **Probar** en cada uno.
