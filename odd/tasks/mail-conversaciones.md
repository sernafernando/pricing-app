# mail-conversaciones: mail grouped by conversation

Branch `feat/mail-conversaciones` on top of #2838. One PR (size:exception). Runner: `handoffs/run_tests.sh backend|frontend <files>`.
Design: `handoffs/mail-conversaciones-plan.md`.

## Specs (task file, verbatim)
### Behaviour (as in Thunderbird)
- **S1** The list groups each conversation in one row: subject, participants, count, unread count, date of the newest mail; sorted by the newest. A small arrow opens the tree underneath, with the replies indented by who answers whom; closed by default. Arrow keys open/close and move.
- **S2** The conversation includes the Enviados mails and other folders of the SAME mailbox (each marked), so our answer sits under the customer's mail.
- **S3** Opening a conversation shows its mails in order in the reader, old read ones folded, the unread or newest open; quoted text folded with a button to show it. Reply answers the chosen mail.
- **S4** Actions on a closed row apply to the whole conversation (read/unread, move, archive, delete, tags: only the ones that exist today) and say how many mails; on an open one, to that mail. Deleting a conversation asks first.
- **S5** Switch "Agrupar por conversación", ON by default, remembered per user.
- **S6** Threading as Thunderbird: Message-ID, In-Reply-To and the whole References chain (not only its first id), tolerant of missing parents. NO grouping by subject alone. Late arrivals attach to their conversation without moving the list under the user.
- **S7** Filters and search: a conversation shows if any of its mails matches, the matching ones highlighted. Pagination counts conversations.
- **S8** Live arrival, unread counters, customer/supplier link and "sin responder" keep working; a mailbox the user cannot see never adds mails to a conversation.
Performance: server-side grouping, state the query time with the real mailbox sizes ("## Queries for gbs": mails per mailbox, conversations, longest one, mails whose References chain disagrees with hilo_id). If hilo_id must be recomputed for old mails: script with dry-run; running it on prod needs the owner's OK.

### Owner (23/12, verbatim): replaces point 5
"igual me gustaría que se active como una opción, con un tilde o algo así, porque por ejemplo a mí no me gusta verlo así pero hay gente que sí"
=> "Agrupar por conversación" is a checkbox in the Mail list toolbar, OFF by default: nobody sees a change until they tick it. Remembered per user (also on another computer). With it OFF the list, reader, counters and actions stay EXACTLY as today (pin it with tests). Switching keeps the selected mail, filters and position.
- Orchestrator (23/12): moving a closed conversation leaves our sent mails in Enviados; "the confirmation says how many mails move and that the sent ones stay".

## Tasks (inline)
- [x] T1 threading at store time, migration 20270183, recalculation script (S6)
- [x] T2 conversation list, tree, selection, position and preference endpoints (S1, S2, S5, S7, S8)
- [x] T3 the list and the reader, switch off by default (S1-S5, S7, S8)
- [x] T4 volume measure, visual tests, help and novedad

## Log
- L1 (owner, 23/12): "al mail le falta un sistema de conversaciones como arma por ej thunderbird"
- L2 (owner, 23/12): "igual me gustaría que se active como una opción, con un tilde o algo así, porque por ejemplo a mí no me gusta verlo así pero hay gente que sí"
- Risk: item 1 (new persisted column and migration on stored mail).
- Measured on PostgreSQL with 140,000 mails (35,000 in the biggest mailbox, ten times production), in ms: one mailbox 161, all 815, received 326, search 386, a tree 44, storing one mail 150, dry-run recalculation 3,007; the plain list 109. A covering index and a GIN index over the ids were tried and dropped: they saved nothing worth their writes.
- The counters come from the server (`no_leidos`), as in the plain list; the live fix of the unread circle is another PR.
- Below 1100px the plain view shows no reader (as before, untouched); grouped, the open conversation covers the list.
- Review of the first two commits: approved, 12 non-blocking observations; all handled in the follow-up commit, without another round. Decision: grouped, our own mail never leaves Enviados (not even a conversation made only of it); the plain list still moves it.
- Menu review (23/12) PASS with A1: linking a conversation now lists its addresses with a checkbox each (`POST /mail/acciones/direcciones`); ticked only who wrote from outside our domains and is linked to nobody; our mailboxes cannot be ticked, and the server drops them too. A2 (delete says how many are ours) and A7 (another's sent mail fails as not found) done. A3 NOT applied (gbs: 2 threads, no mixing). A6 measured at 140,000 mails: a batch of 100 mails with 30 references each takes 3.9 s (night backfill only). A4, A5 left as they are.
- To do when rebasing: `PanelLector` (PR #2846) replaces this branch's own narrow CSS; the counters use the source of the unread-circle PR; re-chain 20270183.
- Rebased on main after #2838 and #2846. The reader's pane is `PanelLector` (this branch's own narrow CSS is gone): checked grouped at 360, 390, 768 and 1099 (cover, back button, browser back, search). The actions panel scrolls when it is taller than the list's column. Still to do at its turn: re-chain 20270183 after 20270184, and the counters if the unread-circle PR is merged.
- On top of #2852 (@53ca6a10e): grouped, the unread circles use the same store (`useMailUnread`) and change at once on reading, marking, moving and deleting; each conversation now brings the folder of each of its mails (`carpetas`). Queue: 20270183 hangs from ecc2's 20270185, to re-chain when it is on main.
- Rebased on main with #2849: 20270183 hangs from 20270185_control_deposito_viejos, main's single head.
