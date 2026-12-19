# Hesba — rules for every AI coding assistant

This is the one shared rules file for **every** assistant that touches this repository
(Claude Code, Codex / ChatGPT, or any other). Read it in full before you change anything.
Codex reads it directly; Claude Code reads it through `CLAUDE.md` (`@AGENTS.md`).
Where an older document disagrees with this file on how assistants work together, this file wins.

Product: **حِسْبَة / Hesba** — "Developed by NuzmTech" («تطوير نُظُم تك») — parent brand **نُظُم تك (NuzmTech)**, official domain `nuzmtech.com`.
Owner and only final approver: **Ahmed**.

## 1. Where things are
| What | Where |
|---|---|
| What is actually built on `develop` | `docs/PROJECT_STATE.md` |
| Task board and approved decisions (palette, numbers, currency, navigation) | `docs/HESBA_ROADMAP.md` — sections «قرارات معتمدة» and «قواعد العمل». It is maintained by Main Control and can lag behind the code |
| Round 2 order of work | `docs/R2_PRODUCT_PLAN.md` |
| Protected-logic questions and decisions (HG-xxx) | `docs/AGENT_HARD_GATES.md` |
| Design tokens and type | `docs/DESIGN_TOKENS.md`, `static/hesba/css/tokens.css` |
| Two-agent handoff details and the nightly Maestro delegation | `docs/AI_TEAM_PROTOCOL.md` (read only for cross-agent or quota work) |
| Model choice by risk tier T0–T3 | `docs/AI_TEAM_MODEL_POLICY.md` (read only when choosing a model) |

Read only the docs and code your task needs. Docs can be dated: check the code on the current branch before trusting an old status.

## 2. Stack (verified from the repo)
- Python 3.12, Django 5.2, server-rendered templates, gunicorn + whitenoise.
- PostgreSQL in production: one database per client on Supabase, deployed on Render (`render.yaml`, `render.clients.yaml`, `docs/SUPABASE_SETUP.md`). Locally the default is SQLite; set `DATABASE_URL=postgresql://...` to test on PostgreSQL. Row locks (`select_for_update`) only behave on PostgreSQL.
- `LANGUAGE_CODE = "ar"`, `TIME_ZONE = "Africa/Cairo"`. Arabic RTL first, English LTR supported.
- Config through `python-decouple`; see `.env.example`. Never commit `.env`, keys, passwords or client data.
- CI (`.github/workflows/django-tests.yml`) runs on every PR, on SQLite and on PostgreSQL 16.

Check before you push (same as CI, `scripts/ci_local_check.sh`):
```bash
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test <app_or_test_label>   # focused first; widen for accounting, stock, permission or cross-app changes
```
On Codex Cloud, use `/workspace/hesba-venv/bin/python -B manage.py ...` when that path exists (verified in issue #289). Do not assume that path anywhere else.

## 3. Product rules
- **One core for many activities** (retail, mobile shops, services, contracting, manufacturing, restaurants, medical/pharmacy…). Prefer configuration and activity presets over hard-coding one activity.
- Modules that are not built yet show as **«قريبًا»**, locked. Never show a half-built module as working.
- **One currency per company**, chosen and changeable by the user. No multi-currency transactions in this phase.
- Numbers: comma = thousands, dot = decimal, always. Quantities drop trailing zeros. Empty shows `—`, not `0.00`. Use the shared money/number filters (`config/money.py`), not ad-hoc formatting.
- Reuse the balance and accounting wording already in the templates. Do not invent new Arabic accounting terms without asking.
- **Developer credit (standing decision, Ahmed, 17 Dec 2026).** Wherever users see who developed the product (login, setup screens, printed documents, reports, About, brochures, the calls app), it reads «تطوير نُظُم تك» in Arabic and "Developed by NuzmTech" in English. Never put a person's name there. Copyright and ownership records, licences, internal logs and user data are not part of this rule and stay as they are. Official domain: `nuzmtech.com`.
- **Sales and purchases stay separate** in navigation and permissions.
- Cost, profit, supplier finance and balances are protected by backend permissions, not only hidden in the UI.

## 4. Design rules
- Arabic RTL first with real layout support; English LTR must also lay out correctly. Web, tablet landscape and mobile.
- Identity: Navy `#092851` for structure and headings, Teal `#02AEB7` for primary actions (navy text on top), Gold as an accent only, quiet off-white ground, white rounded cards, soft shadows. Take colours from the `--hs-*` tokens; never type new colour literals into stylesheets.
- **Approved designs and assets are locked.** Do not redesign or regenerate an approved screen, logo, icon, background, wave or layout without Ahmed's explicit «موافق». Keep supplied assets in their original format (do not replace a supplied PNG/SVG). Never invent or redraw the Hesba logo.
- Design comes one step before build: no visual work on a screen whose design is not approved.

## 5. Scope and protected logic
- Do only the task you were given. No unrelated refactors, hidden fixes, model changes, migrations, DB structure changes or screen changes. Preserve the existing architecture: business and accounting behaviour lives in the service layer.
- **Protected logic** — never change it just to unblock UI: models/schema/migrations, permission core, purchase posting, sales posting, inventory movement and average cost, cashbox movement, customer/supplier ledgers, payroll postings, collections, report calculations, closing logic.
- If a protected change is genuinely needed: write it up in `docs/AGENT_HARD_GATES.md` (reason, files, risk, proposed fix, tests), put it in its own PR for Ahmed, and continue the unaffected work.
- **Push back.** If an expected value, test, figure or instruction looks wrong, say so with the evidence and stop on that point. Never quietly pick a value to make a test pass.
- Task size: batch low-risk mechanical steps together. Anything that touches calculated or stored values, accounting logic, or a merge into `develop` is its own step with its own tests.

## 6. Two assistants on one repo
1. **Roles (Ahmed's decision, 16 Dec 2026).** Claude (Claude Code) implements. Codex (ChatGPT) reviews: it reviews a PR when the PR moves from draft to ready, and leaves its comments on the PR. Codex does not start implementation tasks on its own; it implements only when Ahmed hands it a specific task or Claude is unavailable (see `docs/AI_TEAM_PROTOCOL.md`). Only Ahmed changes these roles.
2. **One branch per task, one owner per branch.** Cut from an up-to-date `develop`. Prefix by assistant: `claude/<task>` or `codex/<task>`. Never work on the other assistant's branch unless the PR hands it to you.
3. **Never edit the same files at the same time.** Before starting, check open PRs for the files you plan to touch. If another open PR changes them, stop and say so.
4. **Never commit to `develop` or `main`.** One PR per task into `develop`.
5. **Merging is Ahmed's.** No assistant merges unless Ahmed approved that merge in writing. The only standing exception is the nightly Maestro delegation recorded in `docs/AI_TEAM_PROTOCOL.md`, and it never covers protected logic or approved designs.
6. **Reviewing.** The reviewer comments on the PR: bugs, scope creep, protected-logic risk, missing tests. The reviewer does not push fixes to the implementer's branch; the implementer applies them. Disagreements go to Ahmed with both positions in one line each.
7. **Status lives in the PR.** Keep the PR description current using the handoff block in `docs/AI_TEAM_PROTOCOL.md`. Do not rewrite `docs/HESBA_ROADMAP.md` unless Ahmed asks.
8. **Nothing is shared except Git.** Neither assistant sees the other's chat or uncommitted work. Push before you hand off.
9. **No "done" without evidence.** Paste the exact commands you ran and their results.

## 7. End-of-task report (in the PR and to Ahmed)
Short, in plain Egyptian Arabic when talking to Ahmed:
- What changed and why (files).
- How to run and test it locally on the task branch (exact commands).
- Tests run and results; what was not run.
- Risks, open questions, any Hard Gate.
- One next recommended step.
Then stop. Do not start the next task on your own.

## 8. Business information stays out of this repository
- This repository is **public**. Never put prices, financial figures, customer data or business decisions in it: not in code, comments, docs, PR text, screenshots or demo data.
- Those live in the separate **private** repository `hesba-business` (team board, decision memos `NT-xxx`). Read and write them there.
- If a task needs a price or a figure, ask Ahmed in the chat and do not copy it into this repository.
