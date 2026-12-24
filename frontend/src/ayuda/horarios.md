# Horarios

Área: RRHH
Ruta: RRHH → Horarios
Permiso: Pedile a un administrador acceso a RRHH (rrhh.ver).

## Para qué sirve

Gestiona las fichadas (entradas/salidas), los horarios asignados, las excepciones y la integración con Hikvision.

## Cómo se usa

Arriba hay cuatro pestañas: **Fichadas**, **Horarios**, **Excepciones** y **Hikvision** (esta última solo con permiso de gestión).

En **Fichadas** se listan las fichadas con fecha, entrada/salida y hora, empleado, origen y puntualidad indicada por color (a tiempo, tolerancia, tarde). Se pueden filtrar por empleado, fecha y origen.

Cada día de trabajo se arma con todas las fichadas del empleado (reloj, celular y manuales):

- La **primera** fichada del día es la **entrada** y la **última** es la **salida**. Las del medio se ven en la lista como **intermedia, no computa**: no hay fichada de almuerzo, así que no cuentan.
- Con una sola fichada en el día, queda como entrada y falta la salida.
- **Hs Día** es el tiempo entre la primera y la última fichada.
- **Turno noche:** una fichada entre las 00:00 y las 03:00, si el día anterior tiene una entrada abierta (todavía sin salida), es la salida de ese día. Si el día anterior ya tiene salida, o desde las 03:00, empieza un día nuevo.

La fichada manual se carga con la hora real (hora de Argentina), sin sumar horas.

En **Horarios** se gestionan los horarios asignados a los empleados (días de la semana, entrada/salida).

En **Excepciones** se gestionan las excepciones de horario.

En **Hikvision** se sincronizan los usuarios del dispositivo y se vinculan con los empleados.

## En el celular

- Las pestañas y las tablas se deslizan de costado, con el empleado a la vista (en **Excepciones**, la descripción). Tocá una fila para verla completa, con sus botones.
- Los horarios se ven de a uno por renglón. **Fichada Manual**, **Nuevo Horario** y **Nueva Excepción** entran enteras.

## Filtros y columnas

Filtros: empleado, fecha.

Columnas Fichadas: Fecha, Fichada (entrada/salida y hora), Empleado, Origen, Ubic., Hs Día y Motivo.

## Botones y acciones

- Crear/editar/borrar horarios.
- Vincular/desvincular empleados a horarios.

## Preguntas frecuentes

**¿Qué es puntualidad?**
Indica si la entrada del día fue a tiempo, dentro de la tolerancia o tarde.

**¿Por qué una fichada dice "intermedia, no computa"?**
Porque no es ni la primera ni la última del día. Queda guardada, pero las horas se cuentan de la primera a la última.

**Salgo después de las 12 de la noche, ¿cómo ficho?**
Fichá normalmente: hasta las 03:00 la fichada cuenta como salida del día en que entraste, si ese día todavía no tiene salida.
