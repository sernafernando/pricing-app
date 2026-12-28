# Sync ERP de Pedidos Pendientes avisa cuando no pudo traer los pedidos

Área: Preparación

**Resumen ejecutivo:** el botón **Sync ERP** de **Pedidos Pendientes** ya no dice que salió bien cuando no trajo nada.

## Qué cambió

- Si los pedidos ya se están sincronizando, el botón espera hasta 25 segundos y después avisa **Ya se están sincronizando los pedidos. Probá de nuevo en un minuto.**
- Si GBP no contestó o algo no se pudo guardar, también lo dice.
- La sincronización automática y el export de pedidos ya no chocan entre sí.
