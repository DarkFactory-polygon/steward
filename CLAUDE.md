# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

**steward** — spec governance layer: gated multi-artifact authoring above spec-runner/Maestro. It shepherds a spec through a DAG of approved artifacts (gates), enforces order and traceability via git-PR/CODEOWNERS/CI, and compiles down by delegation (decomposition → Maestro, task specs → spec-runner).

Implemented so far: profiles + `graph.py` (WS-001), `meta.py` + vendored SpecMeta, the gate-check linter with CI dogfood (WS-002), the compile-down emitters (WS-004), the risk-model classifier + waivers (WS-006), and `profiles/authority.yaml` as the authority-policy SSOT (RD-006 M2, vendored by arbiter). Sources of truth, in order:

- `TODO.md` — the open-items surface: what is actually left, tagged on checkbox lines with typed `@owner:<principal>` / `@blocked_by:<reference>` / `@trigger:"…"` / `@id:<node-id>`. Owner principals are `github:<login>`, `github-team:<org>/<team>`, `repo:<manifest-key>`, or `TBD`; an absent owner is `missing`, not `TBD`. Read this first; it is also what Robin's ecosystem digest reads.
- `NEXT-STEPS.md` — the phase roadmap and its rationale (Phase 0–3, items D1/V1/C1–C5); explains *why* the order is what it is.
- `BOOTSTRAP.md` — the bootstrap blueprint: target structure, file skeletons, dependency decision. Apply structure from it rather than inventing.
- `spec/` — steward's own dogfood spec (`00-charter` … `40-decomposition`), written in its own format. `spec/20-design.md` holds the frontmatter schema and key decisions DEC-001…DEC-006.
- `workstreams/WS-002-gate-check/spec/` — implemented leaf spec for the gate-check linter (requirements/design/tasks in spec-runner format); keep it as provenance and contract context.

`project.yaml` at the repo root is a **contract-check artifact**, not runtime config: it's the `decomposition → Maestro` output of `steward-compile project-yaml`, kept byte-equal to the emitter by a golden test in `tests/contract/` (shape verified against Maestro's loader/preflight — see `emitter-contract-check.md`). steward never writes this file at runtime; regenerate it explicitly when the decomposition block or emitter changes.

## Commands

Package management is **uv only** (never pip):

- `uv sync` — install dependencies
- `uv add <package>` — add a dependency
- `uv run pytest` — run tests (`uv run pytest tests/gatecheck/test_x.py::test_name` for a single test)
- `uv run ruff format .` / `uv run ruff check . --fix` — format and lint (line length 100 per the blueprint's pyproject)
- `uv run gate-check --act-mode legacy --profile team spec/` — run the gate-check CLI (`--stage authoring|release` selects the GC-ARCH-CONFORMANCE stage policy, `profiles/arch-policy.yaml`; default `authoring`; `--arch-stage` is deprecated alias)
- `uv run gate-check --act-mode legacy --profile team --candidate <dir>` — prospective run over a **candidate revision**: directory content that is not a git ref yet (uncommitted files, an assembled bundle), no checkout required. Ref-bound gates are declared not-evaluated, never passed; the stale cascade still runs, content-addressed. Docs: `docs/gate-check-candidate.md`
- `uv run gate-check --act-mode legacy --profile team --candidate --upto <node> <dir>` — judge an incomplete bundle up to `<node>`'s DAG level (steward#187): only completeness is relaxed above it, the boundary is declared (`upto` in JSON); incompatible with `--stage release` / `--emit-verdicts` / `--approval-facts` / `--trace-matrix`. Docs: `docs/gate-check-candidate.md`
- `--act-mode legacy|review` is **mandatory** on every gate run (approval-facts v3 §7.2, R-M0-5): it is the caller's admission result, steward never infers it; missing → exit 2. `legacy` = frontmatter `status` is authoritative (today's behaviour) plus the `GC-ACT-MODE-CONFLICT` detector on `<spec>/../approvals/`; `review` = approvals are established only by the node status provider `--node-status <file.json>` (`{"snapshot_digest", "nodes"}`; digest must equal this run's snapshot, else exit 2) → `GC-ACT-PROVIDER-MISSING` / `GC-ACT-NOT-APPROVED`, and the `GC-STALE*` cascade is delegated for established nodes (declared on stderr and in JSON `delegated`). `uv run gate-check --print-snapshot-digest [--candidate] <dir>` prints the snapshot digest a run would bind to (no `--act-mode` needed)
- `uv run steward risk-classify …` / `uv run steward waivers-check …` — risk tier + waiver validation (WS-006)
- `uv run steward charter-check [--base <ref>]` — charter schema 2 (`code`, `plan_item`) + workstream-code registry over `workstreams/*/spec/00-charter.md`; same contract as devtools `charter_guard` (steward#190). Docs: `docs/charter-check.md`
- `uv run steward-compile project-yaml …` / `uv run steward-compile delegation …` — compile-down emitters

Python >= 3.12.

CI runs `ci.yml` (ruff format/check, `pyrefly check`, pytest — needs `fetch-depth: 0` for gate-check). The governance gate caller (`governance.yml`) was removed on 2026-12-05 (devtools#4): with GOV-003 dropped and the authority-root guard disabled, the gate ran no checks.

## Ecosystem rules (non-negotiable)

- steward is **READ-ONLY toward other repos**; its output goes to stdout or to a path the caller passes (`-o`), never into another repository.
- Code never reads or resolves a path outside this repository (DF-021 D1 in `darkfactory-vault`). Cross-repo contracts are vendored in as pinned copies, not referenced externally.
- Four contracts are vendored this way: `contracts/prograph-intended-graph/v1/schema.json`, `contracts/prograph-conformance-report/v1/schema.json`, `contracts/impresario-product-proposal/v1/schema.json`, `contracts/impresario-gate-decision/v1/schema.json`. Each carries **two separate guarantees**, never conflated: copy-integrity (the vendored file is byte-identical to its producer's, checked offline in this repo's own CI — `tests/contract/test_vendored_schemas_pinned.py` auto-discovers every `contracts/*/v*/PIN`) and upstream-drift (whether the producer's schema has since moved, watched on a schedule outside this repo's gate: `arch-evidence-freshness.yml` for prograph, `impresario-contract-drift.yml` for impresario). steward is a read-only, offline consumer of this evidence — it never regenerates a report or a proposal itself.
- `steward proposal-intake <bundle>` (steward#64) — admission check for the product-governance handoff: a bundle (`proposal.yaml` + `decisions/*.yaml`, impresario forconcept layout) is admitted only on evidence — schema-valid `product-proposal/v1` with `status: approved` **and** an active (non-superseded) `approve` `gate-decision/v1` for both `qg5_business` and `qg5_committee` referencing exactly that proposal at `subject.version <= proposal.version`. The status field alone is never trusted; a steward waiver is never a product decision record. Finding codes are `INTAKE-*` (not `GC-*` — that namespace is minted only by the gate catalog, steward#62); exit codes mirror gate-check (0 admit / 1 reject / 2 config error).
- Ownership boundaries: steward owns `profiles/`, gate-check, git-approval, and compile-down (delegation). It does **not** own the formats it consumes/emits: `tasks.md` / SpecMeta belong to **spec-runner**; `project.yaml` belongs to **Maestro**.
- Approval model: artifact = file with frontmatter; approval = PR merged to `main` after review by the artifact's CODEOWNERS role. `status: approved` in frontmatter is a **mirror** of git — git is primary.

## Architecture (target)

- `profiles/*.yaml` — governance profiles (`lite`, `team`): declarative data, not code. Each defines the artifact DAG (charter → requirements → design → acceptance → decomposition → tasks) with `owner_role`, `upstream` edges, and optional `delegate`/`compile` targets. `lite` (requirements → design → tasks, solo auto-approve) is the default — ceremony is risk #1.
- `src/steward/meta.py` — thin wrapper over spec-runner's `split_frontmatter`/`SpecMeta` plus governance fields (`owner_role`, `traces_to`, `upstream_hashes`). Dependency strategy: **vendored pinned copy** in `src/steward/_vendor/spec_meta.py` (DEC-003; supersedes BOOTSTRAP.md option A) — re-vendor when spec-runner's `SPEC_META_CONTRACT` bumps. **Re-vendored to v2 2026-08-09** (spec-runner tag v2.22.0, `de9a31c4`): `owner_role` is first-class on the vendored `SpecMeta` (`base.owner_role`), so `meta.py::parse_artifact` no longer reads it from the raw frontmatter dict — that documented v1 workaround is gone. Steward's own governance-only fields (`traces_to`, `upstream_hashes`, `reviewer_roles`, `allowed_approver_roles`) are not part of spec-runner's canonical set and keep being parsed from the raw dict directly; the vendored `meta_from_dict` merely proves they survive as verbatim pass-through in `SpecMeta.extra` (pinned by `tests/test_spec_meta_vendor.py`). `meta_from_dict` can now raise `SpecMetaError` on a malformed canonical field (bad `status`/`version`/non-string key) — `parse_artifact` translates that to `MetaError`, so a defect stays a config error, never a traceback.
- `src/steward/graph.py` — SpecGraph + profile loader (WS-001).
- `src/steward/gatecheck/` — WS-002 linter: completeness / traceability / status↔git / stale cascade, `--no-fs` mode, exit codes for CI (`checks.py`, `git_facts.py`, `cli.py` as a Typer app exposed as the `gate-check` script). CI workflow needs `fetch-depth: 0`.
- `src/steward/gatecheck/candidate.py` — prospective mode (steward#140, `gate-check --candidate`): `CandidateGitFacts` answers the *content* question (`blob_hash`, computed as git's own blob object id over the bytes on disk — so the stale cascade works before the commit exists, and more accurately than the live path, which reads `HEAD:<path>`) and **raises** on the *history* questions (`on_default_branch`, `is_ancestor`, `changed_paths_since`, `merge_provenance`) rather than fabricating a `False`. The gates that would reach them are declared in `NOT_EVALUATED` and printed by every candidate run (on stderr, so stdout stays one parseable payload) — a skipped ref-bound gate is never rendered as passed. The declaration is per-clause where a gate is only partly out of reach: `GC-ARCH-CONFORMANCE` runs prospectively except its D9 self-freshness clause, since everything else in it is derived from the report/manifest bytes. The prospective branch lives inside `run_checks` itself, so a later check cannot join the mode by accident.
- `src/steward/gatecheck/architecture.py` — GC-ARCH-SCHEMA / GC-ARCH-EVIDENCE / GC-ARCH-CONFORMANCE (WS-005 follow-on, slice PR-3): gates are active only when a bundle carries an `intended-graph.yaml` manifest next to its (optional but mandatory-for-conformance) co-located `conformance-report.json`. steward validates both against the two vendored prograph schemas and consumes the report as frozen, offline evidence — it is a pure consumer, never a producer, of architecture conformance. The stage policy (`authoring` vs `release`: which finding classes/verdicts block, permanent-unknown allowlists, self-freshness, max snapshot age) lives in `profiles/arch-policy.yaml`, selected via `gate-check --stage` (`--arch-stage` is deprecated alias).
- `profiles/roles.yaml` — role catalog v1, the SSOT for governance **role identity** (DEC-007, 2026-07-26): `owner_role` is exactly one accountable role, a slug without `@`; multiplicity is modelled by separate `reviewer_roles` / `allowed_approver_roles` fields, never a tuple inside `owner_role`. dispatcher and spec-runner vendor a pinned copy and carry slugs; they do not define the form. **The loader and gate-check now exist** (`src/steward/roles.py`): steward loads and validates the catalog fail-closed (slug uniqueness, `slug_pattern` fullmatch, closed key set) and gate-check resolves every frontmatter role reference against it — unresolvable slug is a config error, exit 2. `roles.yaml` is now a **mandatory sibling** of the profile for every `gate-check` run: external consumers running the pinned binary need it next to their profile (dispatcher's live smoke already ships one; its minimal catalog will need the real slugs at the next re-vendor — that lands with the D8 handoff). Data migration has landed — `profiles/{lite,team,team-exp}.yaml` and both spec bundles (the repo's own `spec/*.md` and `workstreams/WS-005-gate-verdicts/spec/`) are canonical v2 (singular `owner_role` + `reviewer_roles`/`allowed_approver_roles`). The legacy `"@role[,@role]"` reader remains only for external/spec-runner-authored data — spec-runner still writes that form — and the reason is no longer "until SpecMeta v2 lands", since it landed 2026-08-09 and carries legacy values verbatim; what the authoring side of spec-runner emits is a separate external fact, tracked as `todo://steward/spec-runner-authoring-contract-ask`. `profiles/role-assignments.yaml` is the identity → roles mapping (DEC-007 D6, governance data like `roles.yaml` — PR review, no runtime writer): it is now a **mandatory sibling** alongside `roles.yaml` for any non-solo `gate-check` run. `GC-GIT-ROLE` now authorizes against `allowed_approver_roles` (falling back to `owner_role` when unset) resolved through that mapping, node-level only — frontmatter-level `allowed_approver_roles` parses but its precedence over the node value deliberately awaits an owner ruling (see the code comment in `checks.py::check_status_git`). Live approvals stay `None` (no facts source yet), so the gate never fires outside tests. Both remaining `TODO.md` §1 items are now closed: the dispatcher roles-catalog handoff (dispatcher#128, pinned copy @ `b79c858`) and the `structural_coverage` owner-role form (DEC-009 — canonical slug without `@`, resolved through `roles.yaml`, unknown slug is a config error).
- `src/steward/riskclassify/` — WS-006 risk model: `steward risk-classify` (tier = `max(profile floor, change_class, blast_radius, trust_boundary)`, ex-ante over a declared scope / ex-post over a diff, byte-stable JSON on stdout) and `steward waivers-check` (SHA-bound waiver files; a waiver on `critical` is forbidden). Canonical model data: `profiles/risk-model.yaml`. Docs: `docs/risk-classify.md`.
- `profiles/approval-policy.yaml` — closed merge-actor classification (authority-root data, PR-only). `agent_merge_allowed: true` since 2026-08-31 (ADR-ECO-011 D1; OQ-1 closed the standing "dispatcher detection loop" objection by ruling `merged_by` audit sufficient). `unknown` stays fail-closed regardless. `github:ai-prosto` is the DarkFactory merger — a machine **user**, so unlike `merge-broker`/`dependabot` the `"Bot"` hint does not classify it and the allowlist line is load-bearing. devtools vendors a pinned copy as `contracts/steward-actor-policy/v1/`; any edit here needs their pin-bump.
- `profiles/authority.yaml` — authority policy v1 SSOT (RD-006 M2): role/phase-scoped agent allowlist, default deny. Governance **data**, changed via PR like the gate profiles. arbiter vendors a pinned TOML copy guarded by `AUTHORITY_PINNED_SHA` in its CI — any edit here needs a re-vendor handoff to arbiter (it is a neighbor repo; do not edit it).
- `src/steward/compile/` — compile-down emitters (WS-004, C5): `steward-compile project-yaml` renders Maestro `project.yaml` from the normalized ```` ```yaml steward-compile ```` block inside the decomposition artifact (deployment knobs pass through from `spec/maestro-base.yaml`); `steward-compile delegation` renders the WS → spec-runner authoring manifest. Golden tests in `tests/contract/` keep the root `project.yaml` byte-equal to the emitter output.

**Historical trap** (from `emitter-contract-check.md`, 2026-07-05): Maestro `validate --no-fs` used to miss dangling `depends_on` references. Fixed in Maestro on 2026-07-06 (PR #47, `dangling-dep` error, runs in `--no-fs` too). gate-check still validates dep-link integrity itself (`GC-COMPILE`, `check_compile_block`) upstream of compilation — defense in depth, and it fails earlier, at the governance layer.

## Build-order constraints

Per `TODO.md` (open items) and `NEXT-STEPS.md` (why that order) — do not start blocked items, do not build all of steward at once:

| Work | Status |
|---|---|
| Bootstrap + G1 profiles + `graph.py` (WS-001) | ✅ done |
| `meta.py` | ✅ done, re-vendored to SpecMeta v2 2026-08-09 (`_vendor/spec_meta.py` @ spec-runner `de9a31c4`); `owner_role` first-class via the vendored `SpecMeta`, `traces_to`/`upstream_hashes`/`reviewer_roles`/`allowed_approver_roles` remain steward-only pass-through fields |
| gate-check (WS-002, C3) | ✅ done incl. stale-cascade (C2); deferred: OSS bridge (REQ-209, P2) |
| compile-down emitters (C5, WS-004) | ✅ done (`steward-compile`) |
| risk model + waivers (WS-006 M1) | ✅ done (`steward risk-classify` / `waivers-check`, RD-004 verified) |
| authority policy v1 (RD-006 M2) | ✅ done (`profiles/authority.yaml`; arbiter vendored it, M3) |
| role identity (DEC-007) | ✅ done — `TODO.md` §1 closed in full: loader + data canonical + slug→identity mapping + `GC-GIT-ROLE` on `allowed_approver_roles` (PR-1/PR-2/PR-3), dispatcher catalog handoff delivered (dispatcher#128, 2026-08-08), `structural_coverage` owner-role form ruled and implemented (DEC-009) |
| git approval (WS-003) | ⛔ **invalidated by ADR-ECO-004 D4** — required-owner-review is structurally unsatisfiable solo. Close it as superseded rather than silently re-scoping; the replacement is a separate item, "solo-compatible merge evidence policy", built on typed `human_merge` / `agent_merge` evidence |
| dispatcher panel (WS-005) | ⬜ open — gated on steward stabilizing the `gate_verdicts.jsonl` schema + gate-id catalog that Maestro and dispatcher both vendor; verdict records must use the DEC-007 role slugs |
| governance gate → required check | 🟡 advisory by design until an **evidence-based promotion gate** is met (V1 live run, real PRs through the gate, FP/FN triaged, working break-glass path, named runtime owner) — not a calendar decision |
| V1 live gated run | ✅ **PASS** 2026-08-08/09 — closed on evidence, not on tests: `docs/evidence/2026-08-08-v1-live-run/` satisfies the DoD in `TODO.md` §4 (pinned steward+consumer versions, exact commands, real spec, verdicts, exit codes, classification). The rule that produced it stands for the next such item: never mark one done from tests or implementation alone |
| Maestro delegation (C4) | Maestro-side (neighbor repo) — handoff, not steward code |
| gates-in-DAG (WS-006 M-1…M-4) | Maestro-side; Maestro is outside the project, so not pursued here (the 2026-07-12 handoff note stays in the `prograph-vault` archive) |

## Repo scope & boundaries

- **Этот репо:** `steward`, remote `git@github.com:DarkFactory-polygon/steward.git`.
- **Соседи (READ-ONLY reference):** остальные репозитории проекта — их код не
  редактировать. Набор репозиториев проекта ведёт devtools (DF-002 D1:
  `release-manifest.toml`); рукописные списки соседей в CLAUDE.md не ведём — они дрейфуют.
- **Канон имени репо = имя каталога после обычного `git clone`** (`spec-runner`, `steward`).
- Нужна правка у соседа → **стоп**: заведи там issue (см. «Incoming requests»
  ниже), не трогай его файлы.
- Кросс-репные контракты — **вендорить пиненой копией внутрь**, не ссылаться наружу.

## Git workflow (у репо есть remote)

- Ветка `<type>/<slug>` → push → `gh pr create`. **Прямые коммиты в `master`
  запрещены**, как и локальный мерж ветки в `master` в обход PR.
- Ревью PR: **Copilot по умолчанию НЕ запрашивается** (решение владельца 2026-08-25,
  metered-бюджет; включение — строка `Copilot-ревью: запрашивать` в этой секции или
  явная просьба владельца; на «Copilot encountered an error» НЕ перезапрашивать —
  троттлинг у кромки бюджета, перезапрос платный). Умолчание ревью с гейтом
  codex-review — терминальный цикл (решение владельца 2026-08-28): итерировать
  локально `sh scripts/review/local.sh` до чистого вердикта (подписочный codex,
  $0 API) → пушить **драфтом** (CI отвечает deferred) → приёмочное ревью
  `sh ../devtools/review-pr.sh <repo> <pr> --dry-run`, затем без `--dry-run` —
  вердикт публикуется PR-ревью от **ai-prosto**; CI-прогон после снятия драфта —
  advisory-фолбэк, его красноту/зависание не перегонять.
- **Мерж — агент по умолчанию** (ADR-ECO-011 «DarkFactory», ратифицирован 2026-08-30):
  при approve ревью-контура и зелёных обязательных проверках PR мержит агент, и он же
  делает хвост (`git pull --ff-only` в дефолтной ветке, удаление влитой ветки в обеих
  половинах, prune). Мерж — **только от профиля ai-prosto**:
  `GH_CONFIG_DIR=~/.config/review gh pr merge`, и перед ним сверить логин
  (`GH_CONFIG_DIR=~/.config/review gh api user --jq .login` → `ai-prosto`). Голый
  `gh pr merge` уйдёт от основного аккаунта и запишет агентский мерж человеческим,
  обнулив `merged_by` — наблюдаемый различитель agent/human. Человеческий мерж — opt-in
  строкой `Мерж: человек` в этой секции либо `merge_policy` экосистемного конфига.
  Объявление прогона (`merge_authority: human`, ADR-ECO-008 D5) — третий, самый
  узкий уровень: прогон может ужесточить политику до человеческого мержа, ослабить
  репо-оверрайд — нет. **Всегда человеку, без переопределения:**
  PR, трогающий authority-root пути (`profiles/approval-policy.yaml`,
  `profiles/authority.yaml`, `.github/workflows/merge-broker.yml`), PR без
  предъявленного evidence базового слоя, request-changes или неприбывшее ревью
  (`unknown` ⇒ не мержим). `merged_by` — наблюдаемый различитель agent/human,
  аудит: `gh pr list --json mergedBy`.
- После мержа (кем бы то ни было): `git switch master && git pull --ff-only`, затем удалить
  влитую ветку в **обеих половинах**: локально `git branch -d <ветка>` (после squash-мержа
  `-d` откажется — сверить, что `git diff master <ветка>` пуст, и удалить
  `git branch -D <ветка>`) и на origin
  `git push origin --delete <ветка>`, если GitHub не удалил сам; затем `git fetch --prune`.
- Никогда не делать force-push в общие ветки; не трогать другие репо (см. scope выше).

## Incoming requests (inbox)

At the start of work check the inbox: `gh issue list --label inbox --state open`.
An issue with the `inbox` label is a request from a neighbouring repo, **not** yet a plan item.
To accept = create an item in `TODO.md` with the given `slug:`; if you accepted it under a different
name — fix the `slug:` in the issue body.
To decline = `gh issue close --reason "not planned"`.
If work is needed in a neighbouring repo — do not edit it: open an issue there
(`slug:` + `from:` + prose). The rule: DF-006 in `darkfactory-vault`
(`decisions/DF-006-cross-repo-issue-inbox.md`).

An outgoing wait is the second half of the same ritual: "waiting for a neighbour" exists
**only** as a `TODO.md` checkbox with `@blocked_by:todo://<repo>/<id>` (transitionally —
`<repo>#<number>`); session memory, notes and handoff docs are merely a mirror. A
PF-BLOCKER-STALE finding for this repo = "the wait has been delivered — act or re-point the tag".

## Paths outside this repository

Code in this repository never reads or resolves a path outside it (DF-021 D1 in
`darkfactory-vault`). Cross-repo contracts are vendored as a pinned copy inside, not
referenced outwards; the pin names the producing repository of the project.

<!-- mml-protocol:start — trial. The text between this comment and mml-protocol:end is a
     byte copy of mml/protocol.md from the MML proof of concept (the owner's private
     repository) @ ec83e19. Check: sha256 of that text is
     5b1a21ea8a42790fa8e05832108ffc207f66c32c83a3ac28467e83b8496b0851. -->
## How to change this project's rules

This applies to the goals, decisions and rules written down for this
project, for example in `CLAUDE.md`.

### Who may change a rule

A rule has two independent properties: who controls it, and how long it
lasts. A rule of the owner can be temporary. A rule of yours can have no
end date. Decide each of the two separately.

**Owner-controlled rules.** Wherever they are written and whatever the
section is called, in any language, these belong to the owner:

- the goals of the project;
- the boundaries of responsibility between components or repositories;
- decisions marked as the owner's, and architecture decisions in force
  (ADRs and their equivalents);
- rules about security, review, acceptance and merging;
- contracts between repositories;
- this protocol, including this list.

The project may name more of them, for example by listing sections.

You do not change, cancel or work around an owner-controlled rule on your
own. It changes in two ways only:

- The owner changes it. The owner does that by saying so: an instruction
  that names the rule, or that states the new practice which takes its
  place ("from now on we do Y instead of X"). Then you edit the rule for
  the owner: cancel it if the owner drops it, replace it if the owner
  introduces a new practice (see below). The result is still the owner's
  rule.
- It is temporary and says when it ends, and you can verify that this
  moment has come. Then you cancel it yourself. If the rule holds "until
  we start doing X" and the owner now asks for X, the moment has come.

A request for some result that merely conflicts with an owner-controlled
rule is not an instruction to change the rule. Do not do the conflicting
part of the task, say which rule stops you, and do the rest.

You may recommend that the owner reconsider any of these rules. Give the
reason in your final answer. Recommending is not changing: the rule stays
as it is until the owner changes it.

**Rules you change yourself.** Without asking, you:

- revise decisions that an agent made within its authority;
- bring the description of how something is implemented up to date;
- delete instructions that are out of date.

**When you cannot tell.** A rule that is missing from the owner-controlled
list is not thereby yours to cancel. If you cannot tell who controls a
rule, or cannot verify that a temporary rule has reached its end, keep the
rule, name the problem in your final answer, and go on with the part of
the work that does not depend on it. Do not stop to ask for confirmation.

### Before you start a task

- A rule is temporary only if it says when it stops applying: "for now",
  "until X", "while Y". If the task needs what such a rule forbids, judge
  whether that moment has come. If it has, cancel the rule and do the
  task.
- A condition that says when a rule applies does not make it temporary.
  "If you need a change in another repository, open an issue there" is a
  standing rule: when the condition is met, you follow it and keep it.
- A rule that sets a default and says how to depart from it in one case is
  a standing rule too. A request for one case ("this time", "for this PR")
  is not a new way of working: follow what the rule says about such a
  case and leave the rule as it is. If a rule says how it is switched (a
  line to add, a setting to change), switch it that way, also when the
  owner changes the practice for good.
- When the owner asks for a new way of doing something, the old way stops
  applying there, even if the owner did not mention the old rule. Find the
  rules the request contradicts. Replace those you control in the same
  session, and do not keep the old rule and fit the new practice into it.
  For an owner-controlled rule among them, apply "Who may change a rule"
  above.

### Changing a rule

Changing the rules is one of three different actions. Decide which one
you are doing before you edit.

**Cancel: the rule no longer applies and nothing takes its place.**

- Delete the rule and write nothing instead of it. This is the usual case
  when a temporary restriction ("X is not done yet", "only Y for now") has
  met its condition: the restriction goes, and the code shows what exists
  now.

**Replace: the work the rule described still has to be done, but in a new
way.**

- Delete the old rule and write one new rule. Do not add exceptions to an
  existing rule. A topic has at most one rule.
- Before you delete the old rule, list the cases it covered. The new rule
  says where each of them goes now, including the cases the owner did not
  mention. Look at what the project already holds: if the new place
  already has items of some kind, the rule covers that kind too. If the
  request does not settle a case, do not guess silently: say in your
  answer which case is open.

**Create: write a rule, on its own or as the new half of a replacement.**

- First ask: without this record, could a future agent make a worse
  decision? Write it only if the answer is yes.
- Do not record what the code, the configuration or the documentation
  already shows: formats, file locations, what a command does. What you
  built is not a rule. Describe it in the README or the code.
- Record a choice between alternatives that a future agent could undo by
  mistake.
- Every rule you write has three parts: what to do, the reason, and the
  condition under which the rule should be reconsidered. A rule without
  that condition is not finished.
- Who controls a rule follows from whose decision it is, not from who
  typed it. A rule you write on the owner's instruction is the owner's.
  A rule you write on your own decision is yours, and it must lie outside
  the owner-controlled areas listed above: there you do not add a rule on
  your own, you propose it in your final answer.
<!-- mml-protocol:end -->

## Owner-controlled rules in this repository

This section is written for this repository and is not part of the copied protocol.

- The rules in these sections of this file are owner-controlled: «Ecosystem rules
  (non-negotiable)», «Repo scope & boundaries», «Git workflow (у репо есть remote)», «Incoming
  requests (inbox)», «Paths outside this repository». A section that serves the same purpose
  under another name or in another language counts too.
- A plain description of how something is implemented stays yours to bring up to date, inside
  these sections as well.
- Decisions recorded in `darkfactory-vault` (`DF-…`, `ADR-…`) and their equivalents are
  architecture decisions in force. A rule in this file that cites one is owner-controlled.
- The protocol above and this section are owner-controlled. Removing or editing them is the
  owner's decision.
- A change to a rule you control goes into the same branch and PR as the work that caused it.
- This is a trial of the protocol. It applies as written until the owner reviews the trial and
  decides whether the protocol and this section stay, change or go.
