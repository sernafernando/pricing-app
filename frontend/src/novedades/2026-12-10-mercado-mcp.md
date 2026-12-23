# Datos de mercado desde el MCP de Pricing

Área: Reportes

## Resumen ejecutivo

El Claude conectado al **MCP de Pricing** ya puede consultar el mercado de Nubimetrics, con las mismas cifras aproximadas de **Reportes → Mercado**. Para que nadie gaste el cupo de todos, cada usuario tiene un máximo de **búsquedas nuevas por hora** (10 de entrada). Repetir una búsqueda ya hecha no gasta nada. Si no hay datos, Claude recibe **Sin datos de mercado** con el motivo y sigue trabajando sin esos datos.

## Cómo se usa

1. Conectar Claude al MCP de Pricing con un usuario que tenga **Ver datos de mercado**.
2. Pedirle, por ejemplo, "¿cuánto vende el mercado del hEX S de Mikrotik?" (usa **mercado_buscar**) o "compará nuestro EAN 4752224009753 con el mercado" (usa **mercado_producto** junto con las herramientas de productos).
3. Los administradores cambian el máximo en **Reportes → Mercado**, panel **Nubimetrics**, campo **Búsquedas nuevas por usuario por hora**, y tocan **Guardar**. El máximo vale también para las búsquedas desde la pantalla.
