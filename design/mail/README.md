# Mail: design directions (S2 / S2b)

Open `index.html` in a browser: BEFORE captures plus three directions, light and dark.
Each direction page takes `?theme=light` or `?theme=dark`.

- `antes/`: current screens on main, captured with invented data in real Chromium (CT109).
  `antes/capturar-antes.visual.test.jsx.txt` is the capture script; copy it to `frontend/src/test/visual/` to re-run.
- `a-tres-paneles.html`, `b-tabla.html`, `c-por-cuenta.html`: artboards built only with the Tesla tokens
  (`frontend/src/styles/theme.css` + `design-tokens.css`) and lucide icons. PNGs in `a/`, `b/`, `c/`.

All three cover the same ground: inbox list, message, compose, the link menu, and Admin → Mail. In all three,
unread is clearly different (bold, color mark, surface tint, count per folder). The link menu is anchored and
never reflows the table. The admin actions cell keeps `display: table-cell`, with the flex on an inner div.

No app code. The owner picks a direction before S3.
