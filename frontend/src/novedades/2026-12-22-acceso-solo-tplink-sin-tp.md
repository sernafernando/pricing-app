# Acceso solo TP-Link: sin "TP" y sin filtros de tienda y marca

Área: Ventas ML

## Resumen ejecutivo

Para el usuario con **Acceso solo TP-Link**, **Métricas ML**, **Ventas ML** y **Auditoría de stock** ya no muestran la palabra "TP" ni los filtros de tienda y de marca. Las cifras no cambian: siguen siendo las de la tienda TP-Link, calculadas con el costo de lista 8.

- **Nombres sin "TP":** **Total TP**, **Markup TP**, **Costo TP** y **TP incompleto** pasan a llamarse **Total**, **Markup**, **Costo** e **Incompleto**, también en las ayudas emergentes y en el detalle de la venta y del pack.
- **Sin el aviso del costo:** ya no aparece la línea "Usa el costo TP en las operaciones de la tienda TP-Link".
- **CSV:** las columnas `costo_tp`, `total_tp`, `markup_tp` y `tp_incompleto` pasan a llamarse `costo`, `total`, `markup` e `incompleto`. En el CSV de Métricas, **Total TP** pasa a **Total** y **TP incompletas** a **Incompletas**.
- **Sin filtro de tienda:** siempre ve la tienda TP-Link. El sistema no le devuelve datos de otra tienda aunque los pida.
- **Sin filtro de marca:** solo ve TP-Link.
- **Para el resto de los usuarios no cambia nada.**

## Cómo se usa

No hay que hacer nada. Al entrar con un usuario que tiene **Acceso solo TP-Link**:

1. En **Métricas ML** las tarjetas dicen **Total** y **Markup**, sin "TP".
2. En **Ventas ML** la columna dice **Total** y el detalle de una venta dice **Costo**.
3. En las tres pantallas no aparecen los filtros **Tienda** ni **Marca**.
