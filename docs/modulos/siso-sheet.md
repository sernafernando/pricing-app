# Sell in / sell out report sheet

Rebuilds Ale's sell in / sell out report as a Google Sheet from the tacticals (`app/services/siso_sheet.py`).

## Run

From `backend/` on the app server:

```bash
python -m app.scripts.siso_sheet_generar --dry-run          # print every tab, write nothing
python -m app.scripts.siso_sheet_generar <TARGET_SHEET_ID>  # drop every tab of the target and rebuild it
```

- Pricing is read inside a READ ONLY transaction (`tacticals.serializar`, the Tacticals screen's own figures).
- The target sheet must be shared as **Editor** with the service account of `GOOGLE_SERVICE_ACCOUNT_FILE`.
- The script refuses Ale's own report sheet: that one is only read, to copy its layout.

## Layout (Ale's sheet, 18/12)

| Tab | Content |
|---|---|
| Resumen mensual | One row per campaign by closing month: Fecha de inicio, Fecha de cierre, Nombre de campaña (link to its section), Marca, Tipo, Monto ARS, Monto USD (formulas to the brand tab's "Total campaña"), Pagada, Activa al &lt;corte&gt;, Estado, ID campaña. Subtotals and "Total visible" follow the filter. |
| resumen rodo | Same rows without "Activa al" and without the GAUSS brand, then "Pendiente de cobro por marca" in ARS and USD (brand × closing month, unpaid rows only). |
| One per brand | Per campaign: header row, its lines, "Total campaña". A sell out line is opened per SKU (its products, or the SKUs that consumed a brand/category line); a sell in line is one row unless it is a single product. "Estado de pago" reads "Pagada" from the Resumen by campaign ID. Caps (¹) can cover several SKUs. |

Campaigns: every tactical except voided ones and the ones that apply to an invoice. A payment checked "Verificado"
in Pricing paints its payment cells green.
