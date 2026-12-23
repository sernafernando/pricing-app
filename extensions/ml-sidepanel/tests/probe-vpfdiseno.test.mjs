import { test } from 'node:test'; import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs'; import { createRequire } from 'node:module'; import vm from 'node:vm';
const require = createRequire(import.meta.url); const { JSDOM } = require('jsdom');
// vpfdiseno's probe (review of b1263ae), kept as is: a marked seller row without a readable price must drop the list.
const dir = new URL('..', import.meta.url).pathname;
function read(html){ const dom=new JSDOM(html,{url:'https://www.mercadolibre.com.ar/p/MLA61813247/s'}); const c=vm.createContext({URL,document:dom.window.document,console:{warn(){}}}); vm.runInContext(readFileSync(dir+'/sellers.js','utf8'),c); return JSON.parse(JSON.stringify(c.readCatalogSellers(dom.window.document))); }
const row=(p,id)=>`<tr><td><span class="andes-money-amount"><span class="andes-money-amount__currency-symbol">$</span><span class="andes-money-amount__fraction">${p}</span></span></td><td>${id}</td></tr>`;
const inp=id=>`<form><input type="hidden" name="item_id" value="${id}"></form>`;
test('probe: marker row whose price is not an andes current amount (e.g. struck/other markup) must drop list', () => {
  const html=`<html><body><table><tbody>${row('95.000',inp('MLA2000000001'))}<tr><td><span class="price">$ 80.000</span></td><td>${inp('MLA2000000003')}</td></tr>${row('120.000',inp('MLA1000000001'))}</tbody></table></body></html>`;
  assert.equal(read(html), null);
});
test('probe: marker row whose only amount is previous (struck) must drop list', () => {
  const html=`<html><body><table><tbody>${row('95.000',inp('MLA2000000001'))}<tr><td><s><span class="andes-money-amount"><span class="andes-money-amount__fraction">80.000</span></span></s></td><td>${inp('MLA2000000003')}</td></tr>${row('120.000',inp('MLA1000000001'))}</tbody></table></body></html>`;
  assert.equal(read(html), null);
});
