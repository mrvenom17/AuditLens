# 11 — Pilot: onboarding and disclosure

For a first pilot with a few independent auditors. Isolation between them is ADR-016.

## Onboarding a tester

1. Issue an invite code, one per channel so you can compare them (ADR-017):
   ```
   python -m app.scripts.seed_admin invite-code create --max-uses 5 --expires-days 30 \
       --note "LinkedIn Sept post"
   ```
   The code is printed once and cannot be looked up again. Signup always creates a **Reviewer**, because finalization, gap acknowledgement and re-review are Reviewer-only and a solo Auditor could never finish an audit. A tester therefore approves and finalizes their own work — separation of duties is knowingly off for the pilot (ADR-016 item 10).
   To create an account directly instead: `seed_admin create --email <tester> --name "<Name>" --role reviewer --clone-starter-corpus`.
2. Send the invite code and the `/signup` link together with the disclosure below, so they read it **before** uploading anything. Include a copy of the pilot terms in [`LICENSE`](../LICENSE) (sections 3–7 in particular) — the repository is private, so testers cannot read it there.
3. Walkthrough: sign up → "Get started": use the starter set or import their own ruleset → create an audit → scope → upload evidence → review findings → finalize. Changing a single control's rules is still API-only (`POST /api/control-definitions/{id}/supersede`).
4. Testers cannot see each other's audits, controls or client documents, whatever their role. An Admin can see neither either — only accounts and log metadata.

What to watch:
- How often `INSUFFICIENT_EVIDENCE` / `CONFLICT` appears on real, messy evidence. Too rare may mean extraction is guessing; too common may mean the fact/rule definitions need work.
- Whether testers open the citation before approving a PASS, or click through. That tells you whether the trust model works in practice.

Known pilot limits: superseding a control and managing invite codes are API/CLI only; an import must still be PCI DSS–shaped (family 1–12, control_id prefix matching family); no email verification.

## Disclosure — send to testers

> This is a first pilot, not a finished product. Before you put anything into it:
>
> - **Logs** (logins, access denials) go to container stdout with size-based rotation. They are debugging output, not a durable audit trail.
> - **Evidence files** are stored on the server's disk **without encryption at rest**.
> - **Uploads** are checked for type, size and file signature, but **not scanned for malware** — each file is recorded as `not_scanned`.
> - **Backups:** the database is dumped daily to the same machine. **Uploaded evidence files are not backed up**, and no off-machine copy exists. This runs on a single small server with no redundancy — assume anything you upload could be lost.
>
> Please use **de-identified or redacted evidence** for this round: real structure and the real shape of values, but no live client's actual secrets or identifying details. That gets honest feedback on whether the tool's judgments are right without putting client data on infrastructure that isn't ready for it.

Operator: before sending, fix or re-word any bullet that has changed. Add "restore has been tested" only once you have actually restored a dump (see `deploy/README.md` → Backups), and add evidence-file backups before claiming them.

## $0 configuration

- `LLM_API_KEY` blank — the deterministic core is unaffected; scope suggestion and explanation drafting fall back to templates.
- `OCR_PROVIDER=tesseract` (installed in the worker image).
- `FILE_STORAGE_PATH` on local disk.
- Deploy with the existing `deploy/README.md` production recipe on self-hosted infrastructure (ADR-007). Running on the same host as other apps gives only container-level isolation — acceptable for a short, disclosed pilot. A separate free VM (e.g. an Oracle Cloud Always Free ARM instance) isolates it properly but needs multi-arch images; check that provider's current free-tier limits before relying on them.
