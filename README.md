# CertDesk

An open-source tracker for Australian product compliance, IP deadlines and
install-compliance evidence — built around an editable YAML rules knowledge base.

## The problem

If you import or make electronics for the Australian market you juggle RCM/labelling,
ACMA supplier codes, EEE/recycling schemes, safety standards and IP statutory clocks
(12-month complete/PCT, ~30-month national phase, 5-year design renewals) — usually in
spreadsheets with no evidence trail. CertDesk answers one question: *what must this
product do before it can legally be sold or installed here, what's in flight or
expiring, and where is the evidence?*

## Features

- **Rules engine** — `rules/*.yaml`, one file per regulatory framework. Each rule has
  `applies_when` predicates over a product profile; obligations may carry conditions.
  Edit a rule = git commit; the engine re-expands every product's obligations when its
  profile changes (statuses survive, dropped obligations stay visible for audit).
- **Products** — intake questionnaire → obligation matrix (green/amber/red/grey),
  evidence vault with sha256 hashes, printable compliance dossier, RCM label generator.
- **IP register** — patents/designs/trademarks with statutory clocks auto-computed.
- **Installs** — per-job AS/NZS-based checklists and commissioning sheets.
- **Watch** — quarterly source-check workflow per rule, with dated stamps and source links.
- **Deadlines** — daily timer: 90-day horizon + overdue, desktop notifications.
- Single-file Python server (`certdesk.py`) + CLI (`status`, `expiring`, `selftest`).

## Install

```bash
pip install flask pyyaml
python3 certdesk.py serve       # or wire the provided timer into systemd --user
python3 certdesk.py selftest    # verify rules + engine + clocks
```

Rules marked **VERIFY** carry unconfirmed fees/dates — always check the source link on
the Watch tab before relying on them. This is a tracking tool, not legal advice.

## Licence

MIT — see [LICENSE](LICENSE).

## Support & consulting

CertDesk is free. Paid options for businesses:

- **Setup service** — your product range profiled, obligations expanded, evidence vault
  structured, deadline timer wired in. [GitHub Sponsors](https://github.com/sponsors/badboy99090) to start a conversation.
- **Custom rule packs** — a framework not in `rules/` yet? Sponsored rules development.
- Priority bug fixes and feature work via Sponsors.

The rules knowledge base improves with every user — PRs against `rules/*.yaml` welcome.
