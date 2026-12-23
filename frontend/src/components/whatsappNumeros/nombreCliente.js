/** How a GBP customer is named in the WhatsApp linker: its code, then its name. */
export const nombreCliente = (c) => `${c.cust_id} ${c.cust_name ?? ''}`.trim();
