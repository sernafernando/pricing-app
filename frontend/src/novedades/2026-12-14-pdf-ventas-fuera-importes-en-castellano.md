# Los PDF de ventas por fuera se leen con cualquier formato de números

Área: Ventas por fuera

## Resumen ejecutivo

La carga de PDF de GBP ahora lee los importes tanto con el formato **18,388.00** como con el formato en castellano **18.388,00**. Ya no aparece el error "Importe ilegible" por el formato de números de la PC desde la que se exportó.

## Qué cambia

- Los dos reportes (Detallado y resumen) se leen igual con cualquiera de los dos formatos, también las notas de crédito en negativo.
- No hace falta cambiar la configuración de GBP ni volver a exportar: si una carga falló por este error, subí los mismos PDF otra vez.
