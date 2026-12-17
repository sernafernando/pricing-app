# Mail domains (server data per domain)
Branch feat/mail-dominios, stacked on feat/mail-firmas (#2765). Migration 20270157 ← 20270156. Tests on CT109 via run_tests.sh.

## Specs
- S1 Owner (verbatim): "haceme un sistema para cargar los datos del servidor por dominio sino me vuelvo puto cada vez que tengo que cargar un mail, dirección y usuario permitimelo unificar también así no tengo que escribir todo dos veces. (ponele cuando creo el dominio con el server imap y smtmp y los puertos, un tilde que diga si dirección y usuario son iguales)"
- S2 Domain = IMAP server + port + security, SMTP server + port + security, checkbox "La dirección y el usuario son iguales". Permission mail.administrar.
- S3 New mailbox: picking the domain or typing the address (@domain) fills the servers; with the checkbox the user is the address. Everything stays editable.
- S4 Existing mailboxes: 0157 creates one domain per @domain with mailboxes (most used servers); flag on only if every mailbox logs in with its address. Editing/deleting a domain never touches loaded mailboxes ("editing a domain fills only new mailboxes", owner OK).
- S5 Security tied to the port (993 SSL; 465 SSL; 587 STARTTLS); no column on mail_buzones (owner OK).
- S6 Direction A look (title + count line, side panel), light+dark captures in handoffs/mail-dominios-capturas/.

## Tasks
- T1 S2,S4,S5 backend model/migration/router — inline — done (a49963687)
- T2 S3,S6 frontend panel + mailbox prefill + docs — inline — done

## Log
- L1 owner quote: see S1 (handoffs/mail-dominios-servidor-tarea.md L1).
- L2 Esto entendí posted; owner "Sí, así". Adjustment (security = port, no mail_buzones column) approved.
- L3 RED→GREEN: backend 9 router + 3 migration (real Postgres); frontend 5 panel + 4 prefill; visual 6 (light/dark).
