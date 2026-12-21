"""Shadow of "Pricing creates each Tienda Nube order in GBP" (tn-pedidos-sombra).

For every TN order it builds the GBP order Pricing would send (`builder`), compares it with the order GBP's own TN
module created (`comparison`, read from Pricing's mirror of GBP's order tables by `gbp_lookup`) and stores both in
`tn_order_gbp` (`runner`). Nothing is ever written to GBP or Tienda Nube: no WS client and no HTTP call lives here.
"""
