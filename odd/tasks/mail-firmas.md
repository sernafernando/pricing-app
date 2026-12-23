# Mail signatures
Objective: per-user and per-mailbox mail signatures, picked in the composer. Branch feat/mail-firmas, one PR (size:exception if big).
Tests: CT109 via handoffs/run_tests.sh backend|frontend <files>; CI for the rest. Migration 20270156_mail_firmas (down 20270155).

## Specs
- S1 Owner: "falta un sistema de firmas para los mails".
- S2 Each user has their OWN signature and edits it themselves. An admin can view and change everyone's.
- S3 Each general mailbox (ventas@, compras@, etc.) has its own signature. Owner, verbatim: "Que las casillas generales se pueda seleccionar una o la otra". From a general mailbox the user chooses their own or the mailbox's. From a personal mailbox, the user's own signature is used.
- S4 Mailbox signatures: only an admin edits them (owner: "sí puede ser").
- S5 Content: formatted text (bold, links, colors) plus a logo.
- S6 Inserted automatically in new mails, replies and forwards. It can be changed or removed before sending.
- S7 Base template: owner's ~/firma-email.html (logo | grey divider | name, title, mailto, web). Email-client safe: tables + inline styles, remote https logo, no external CSS. New design allowed.
- S8 Phone: optional field (owner: "dale").
- S9 The template is prefilled for each user from their data (name, title, mail, phone). The user can then edit it.
- R Sanitize server-side (allowlist; no script, on*, javascript:; only https images). Permissions: own = any mail user (mail.ver); others' and mailboxes' = mail.administrar. Tesla design, centered headers, no emoji, ayuda + novedades.

Assumptions: a mailbox is "general" when its address is no user's email; otherwise personal. The app has no Forward today: the signature goes into new mails and replies (said in the plan).

## Tasks
- T1 S1-S9,R backend: migration + model + sanitizer/composer + /mail/firmas endpoints + send/drafts carry firma (multipart text+HTML) — inline — done eee61c5de (RED import errors → GREEN 66 tests CT109)
- T2 S2-S6,S9 frontend: SignatureEditor (TipTap), Mi firma in Mail, Admin→Mail→Firmas, composer selector — inline — done
- T3 docs ayuda + novedades, captures, PR — inline — done

## Log
- L1 (17/12) "New feature (owner approved): read /mnt/kingston/sistema/dev/handoffs/mail-firmas-tarea.md fully and build it. Migration 0156 is yours. First post a one-line plan (...). Then implement test-first."
- L2 (17/12) Plan posted; orchestrator: "Plan OK. Go."
- L3 Backend: 66 tests green on CT109 (firmas service/router/migration + mail_envio). test_migration_mail_envios_postgres fails on CT109 (unscoped information_schema query on crm_clasificaciones: shared-DB leftover, unrelated).
- L4 Frontend: RED 6 composer tests + 2 missing modules → GREEN 32 (Redactar, FirmaForm, PanelMailFirmas, MailBandeja) + Admin 11; visual mailFirmas light/dark (captures in handoffs/mail-firmas-capturas). First capture showed the signature pushing Enviar out of the docked composer: message + signature now scroll together, asserted in the visual test.
- L5 GGA round 1 (3 findings, all fixed, test-first): N+1 general per mailbox in admin list (one users' mails query, shared general_para rule); reopened draft always said 'Mi firma' (now matches mine/mailbox's or offers 'Firma del borrador'); two first saves at once → UNIQUE 500 (savepoint + update the row created meanwhile). RED 5 → GREEN backend 67, Redactar 12.
- L6 CI run 50065638921 red in 3 jobs, fixed: MCP lectura guard (5 new GETs → tools.EXCLUDED_ROUTES with reasons), 20270155 head test pinned its own revision as head (now lineage of the single head), css-guard rule 2 (.colorInput hand-rolled box → composes input inputSm). Merged origin/main (0 behind). CT109: 641 backend + css-guard 8 + visual 6 green.
- L7 CI run 50067947198 17/17 green at d3b122127, 0 behind main. READY posted.
- L8 Owner: Admin mail not in 'estilo A' (direction A, mail-diseno/design/mail/a-tres-paneles.html a5). Fixed in this PR: count line per group, dot+word state, edit in the right side panel (560px) instead of a centered modal; tests RED→GREEN (unit 4, visual 6). Captures refreshed.
