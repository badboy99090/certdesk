# CertDesk — AU product certification, IP and install-compliance program

Date: 2026-10-12 · Status: shipped v1

## 1. Purpose

One local program that answers, for every product you make or install
(consumer electronics, radio modules, client installs):

1. **What am I legally required to do before I sell/install this in AU?**
2. **What is in flight, missing, or expiring?** (tests, registrations, fees, annuities)
3. **Show the regulator the evidence** — one exportable dossier per product.
4. **Track the patent/design/TM pipeline** with the statutory clocks.
5. **Generate compliant install records** for each job (checklist + test sheet + handover).

Certification is evidence-gathering, not computation. CertDesk tracks,
generates paperwork, and times the clocks — it never replaces NATA lab tests,
the patent-attorney agent, or legal advice.

## 2. Scope

In: AU-only. Electronics hardware (ESP32/Pico-class, radio, Li-ion, DC power),
software/apps shipped with products, manufacturing/assembly records, and
installation work (marine/land). Patents, registered designs, trade marks.

Out (deliberate, v1): export marks (CE/FCC/UKCA), medical (TGA), industrial
control (IEC 62443), full text monitoring of legislation.

## 3. Regulatory map — the knowledge the program encodes

Every row = one rule file (`rules/*.yaml`). Fee figures are **approximate —
verify before relying**; CertDesk shows them with a "verify" flag until you
confirm each.

### 3.1 Product — before you can legally supply

| # | Framework | Bites when | Demands | Evidence kept | Fee (approx, verify) | Renewal |
|---|-----------|-----------|---------|---------------|----------------------|---------|
| 1 | ACMA EMC → RCM | any electrical/electronic product supplied | Responsible Supplier registered on ACMA national database; EMC test to AS/NZS CISPR 32 (or listed equivalent) by competent lab; RCM label + supplier ID on product | RS registration cert, EMC test report, label artwork | RS ~$178/yr; lab test ~$2–8k market | RS annual |
| 2 | ACMA Radio → RCM | product **transmits** (Wi-Fi/BLE on ESP32, LoRa 915 MHz, any RF) | equipment complies with radiocommunications equipment rules + operates under a class licence (2.4 GHz LIPD, 915 MHz ISM) — power/EIRP/duty limits per band | test or supplier declaration per rules, band config record | included in EMC lab visit usually | none; re-check on HW revision |
| 3 | Electrical safety (QLD ESR 2013, NEESS national) | mains 230 V connection, or rails above SELV (>50 VAC / 120 VDC ripple-free) | declared/prescribed equipment must be certified by recognised certifier before sale; low-voltage DC (<50 V) products generally outside scope | certification record (NEESS database entry) | varies; certifier fee | per cert |
| 4 | AS/NZS 62368.1 | mains-powered or network-powered ICT/AV equipment | safety standard behind the electrical-safety cert | test report | via certifier | per cert |
| 5 | GEMS (energy efficiency) | product **ships with a 230 V external power adapter** | adapter must meet GEMS determination (level VI) | adapter GEMS registration/proof | minimal | — |
| 6 | Button/coin battery standard | product contains or ships button/coin cells | Compliance Information Requirements (2022): secure compartment, warnings, packaging | compliance info sheet, design proof | nil | — |
| 7 | Lithium battery transport | shipping Li-ion anywhere | UN 38.3 test summary for the cell/pack; carrier rules | UN 38.3 summary from cell maker | usually free from maker | — |
| 8 | Cyber Security Act 2024 | "relevant connectable product" — anything internet/network connectable with a data connection | mandatory security standard (phasing in; based on ETSI EN 303 645): no default passwords, vuln disclosure policy, security update period stated, etc. | EN 303 645 assessment record, update policy | self-assessment possible | re-check each product revision + watch phase-in dates |
| 9 | Privacy Act | app/product collects personal data | small-business exemption may apply to small suppliers; reform pending — watch | data-flow map per product | nil | watch |
| 10 | ACL + ACCC | anything sold to consumers | consumer guarantees, warranty terms consistent with ACL, recall plan; mandatory report of serious injury within 2 days | warranty doc, incident log | nil | — |
| 11 | Labelling / origin | any "Made in Australia" claim | claims must be substantiated; RCM must be on product **before** supply | label artwork + substantiation | nil | — |

Note: software itself has no mandatory AU certification. Its obligations ride in
on rows 8–10 (connectable product security, privacy, ACL).

### 3.2 IP — the clocks

| Right | Path | Statutory clock | Fee (approx, verify) |
|-------|------|-----------------|----------------------|
| Patent | disclosure → provisional (priority date) → PCT or direct AU standard → examination → accept/seal | provisional 12 months to file PCT/complete; PCT national phase ~30–31 months from priority; annuities yearly after grant | provisional ~$110; complete ~$490; exam ~$500; annuities rising |
| Patent — **innovation patent abolished Aug 2021** | do not plan around it; standard patent only | — | — |
| Software patents | computer-implemented inventions patentable if more than a scheme (manner of manufacture) | same as patent | same |
| Registered design | enclosures, PCB shapes, CAD, UI icons | registration → certification; 5 yr + one 5-yr renewal | ~$250 |
| Trade mark | your business name and product names | classes: 9 (electronics), 42 (software/SaaS), 37 (installation services), 12 (vehicles, if relevant) | ~$250/class application |

### 3.3 Installation — per job

| Requirement | When | What |
|-------------|------|------|
| QLD electrical work licence | any fixed wiring work, esp. 230 V | licence details recorded + expiry tracked |
| AS/NZS 3004 (electrical installations — small craft) | boat wiring, 12/24 V DC systems | checklist: conductor size, fusing, overcurrent, bonding/isolation, battery location + ventilation, segregation |
| Marine VHF (if radio installed) | radio comm install | ship station class licence (no fee) + operator certificate (LROCP) — record both |
| Radio equipment integrity | any transmitter install | installation must not push equipment outside class-licence limits (antenna gain, power) |
| NMEA 2000 / 0183 | voluntary, not mandatory | follow NMEA install practice for warranty + liability |
| Commissioning standard | every job | dead/bump/live/limits/nameplate/handover sheet (house standard) |

## 4. Program design

### 4.1 Shape

Local web app, same pattern as the rest of the fleet: Python + SQLite + Flask
(already on box), one HTML page, no build step, systemd service, GUI on
`127.0.0.1:9380`. CLI alongside: `certdesk intake|status|dossier|expiring`.

```
~/certdesk/
  DESIGN.md          this file
  rules/*.yaml       regulatory knowledge base (one file per row above)
  certdesk.py        server + engine + CLI (~300 lines)
  templates/         single-page GUI
  data/certdesk.db   products, obligations, evidence, IP, installs
  vault/             evidence files (test reports, certs, declarations)
  gen/               generated: dossiers, labels, checklists, handover sheets
```

### 4.2 Engine — deterministic, not LLM

Intake questionnaire per product (answers stored as `profile_json`):

- mains 230 V connection? · DC rails above SELV? · transmitters + bands + power?
- Li-ion cells? button cells? ships with 230 V adapter?
- network-connectable? app collects personal data? sold to consumers?
- manufactured by us / imported / installed only?
- software update mechanism? support period promised?

Rule files declare `applies_when` predicates over those answers. Engine =
query: `profile × rules → obligation set`. Compliance status is a DB field a
human sets after evidence lands — never an LLM verdict. The resident model (via
the existing agent setup) only drafts declarations/labels and answers questions
over the KB.

Rule file shape:

```yaml
# rules/acma-emc.yaml
framework: ACMA EMC (RCM)
authority: ACMA
version: 2026-10
applies_when:
  product_type: [manufactured, imported]
  electronic: true
obligations:
  - id: rs-registration
    what: Responsible Supplier registration on ACMA national database
    evidence: registration certificate (PDF in vault)
    fee: "~$178/yr (VERIFY)"
    renewal: annual
  - id: emc-test
    what: EMC test AS/NZS CISPR 32, NATA lab
    evidence: test report + lab NATA scope
    fee: "market, $2-8k (VERIFY)"
    notes: re-test on any HW revision that changes emissions (PSU, clock, layout)
  - id: rcm-label
    what: RCM + supplier ID on product before supply
    evidence: label artwork (generated)
```

### 4.3 Modules

1. **Products** — profile, revisions (HW rev bumps re-open radio/EMC rules),
   obligations matrix red/amber/green per framework.
2. **Evidence vault** — file + sha256 + issued/expires; expiry feeds deadlines.
3. **Dossier export** — one PDF per product: profile, obligation table with
   status, every evidence doc, label artwork. This is the pack ACMA or the ESO
   asks for when they come asking.
4. **Label generator** — RCM SVG with your supplier code, sized per product
   (laser-engrave or PCB silk).
5. **IP pipeline** — inventions register (from the existing IP work pack
   format), provisional → PCT → national clocks as auto-deadlines, design and
   TM renewals, hook to `claude --agent patent-attorney` for spec review.
6. **Installs** — per-job checklist (AS/NZS 3004 items + VHF records + licence
   validity check) and commissioning sheet PDF (dead/bump/live/limits/nameplate/
   handover), linked to the asset in your ERP/job system.
7. **Watch** — quarterly review checklist per framework: ACMA changes page,
   ESO QLD bulletins, ACCC product-safety notices, IP Australia fee/fee dates,
   Cyber Act phase-in dates. Manual, one screen, "re-checked <date>" stamp per
   rule file. Versioned: every rule edit is a git commit, so "what changed and
   which products does it hit" is one diff.

### 4.4 Deadline path

Daily systemd timer scans obligations + IP + licences + evidence expiry;
anything inside its warning window alerts via the existing Hermes alert path
(same as ai-monitor). Wall-clock `--on-calendar` timer, `Persistent=true`.

### 4.5 Integrations

- **Your dashboard/ERP** — link product records + asset serials on install jobs.
- **A review agent or attorney** — disclosure/spec review from the IP module.
- **Desktop notifications** — deadline alerts.
- No external services. Nothing leaves the box.

## 5. Trade-offs

- **Rules as YAML data vs code vs pure-LLM.** YAML wins: regulator text
  changes; a non-lawyer can read and QC a rule file without a deploy; an LLM deciding
  "you're compliant" is a liability. LLM drafts, DB decides.
- **Build vs paid SaaS** (Assent, ComplianceMap, BSI tools): enterprise-priced,
  offshore, subscription — violates the no-paid-tools rule. Build local.
- **Paid items CertDesk cannot remove, only track:** NATA lab tests (EMC/radio,
  ~$2–8k/product), standards PDFs (Standards Australia — buy per standard,
  never bundled in the repo), certifier fees for declared electrical articles,
  IP Australia fees, patent attorney hours. Program flags each on the product's
  cost view.
- **Automated legislation scraping vs manual quarterly watch:** scraping
  federal registers is brittle and quietly rots. v1 = guided manual watch with
  dated stamps. Automate only the two feeds that matter most (ACMA changes,
  Cyber Act dates) later.
- **Software patent path:** modest — draft with the agent, file provisional
  directly with IP Australia (cheap), pay an attorney only for the PCT/complete
  step. Trade-off noted: attorney-drafted claims survive examination better;
  provisional self-filed buys 12 months of priority for ~$110.

## 6. Worked example — 12 V connected hub (worked example)

Profile: manufactured by you, ESP32-S3 (Wi-Fi/BLE), 12 V DC input from vessel
supply (SELV), Li-ion backup pack, no 230 V contact, ships with app, network
connectable, button-cell RTC battery, installed on boats by your installers.

Rules that fire: 1 (EMC+RS), 2 (radio/LIPD), 6 (button cell), 7 (UN 38.3 for
the pack), 8 (connectable product → EN 303 645 self-assessment), 10 (ACL),
11 (RCM label), AS/NZS 3004 + commissioning sheet on every install, electrical
licence tracked. Row 3/4/5 do NOT fire (no 230 V) — the matrix shows this at a
glance, which is itself half the value: knowing what you *don't* need.

## 7. Roadmap

| Phase | What | Size |
|-------|------|------|
| v0 | YAML rules for §3.1 + intake quiz + obligations matrix + vault + deadlines + IP register (plain table) | ~300 lines, one sitting |
| v1 | Dossier PDF, RCM label SVG, install checklists + commissioning sheet, hub card, Hermes alerts | short day |
| v2 | EN 303 645 assessment workflow, watch screen with dated stamps, ERP asset links | as needed |
| later | export marks (CE/FCC) only if a product sells offshore | only then |

## 8. Getting-started checklist

1. Verify fee figures flagged (VERIFY) — RS registration, IPAU fees, lab quotes.
2. Your electrical licence details + expiry (goes in the licence tracker).
3. Do any of your products touch 230 V (declared article path) or ship a
   wall adapter (GEMS)? Changes which rules fire at intake.
4. Confirm supplier code path: register as an ACMA Responsible Supplier when
   the first product ships.
5. Product list to seed the register: start with one real product and expand.

---

# §9 Trade-law extension — civilian, government, defence (added 2026-10-13)

Covers "all legal law for trading to civilian, government, military". Same
shape as §3: every row becomes a rule file. Fees/sections carry a verify flag
until confirmed. AU-only unless stated.

## 9.1 Civilian trade — B2C + B2B base law

| Instrument | Bites when | Key sections (verify current numbering) |
|---|---|---|
| Competition and Consumer Act 2010 (Cth) sch 2 = Australian Consumer Law | every sale to a person | guarantees ss 54–59 (can't be excluded), misleading conduct s 18, unfair contract terms Pt 2.3 + s 24 (small-business contracts now penalised), product safety Pt 3.3, mandatory injury report s 131 (2 days), product liability ss 138–139 |
| Fair Trading Act 1989 (Qld) | trading in Qld | applies ACL in Qld; mirrors most CCA consumer provisions |
| Sale of Goods Act 1896 (Qld) | B2B sale, contract silent | residual title/acceptance rules |
| Personal Property Securities Act 2009 (Cth) | selling on credit/retention of title/leasing gear | register security interest on PPSR ($ per registration) |
| Privacy Act 1988 (Cth) | personal data in apps (small-business exemption currently applies — watch reform) | APPs, NDB scheme |
| Spam Act 2003 / Do Not Call Register Act 2006 (Cth) | any email/SMS marketing, telemarketing | consent rules |
| Cyber Security Act 2024 (Cth) | network-connectable products (already rule 8 §3.1) | EN 303 645-based standard, phase-in |
| Insurance (contract-driven, not statute) | marinas, wholesalers, govt buyers demand it | public + product liability cover; CertDesk tracks certificates, not the law |
| Terms of trade | every B2B sale | attorney agent drafts; ACL caps what terms can say |

Electrical/install work (already §3.3, restated): Electrical Safety Act 2002
(Qld) + Electrical Safety Regulation 2013; Work Health and Safety Act 2011
(Qld) + WHS Regulation 2011; Building Industry Fairness (Security of Payment)
Act 2017 (Qld) — payment claims, adjudication, retention trust for
construction incl. electrical contracting; AS/NZS 3000/3004/3017 practice.

## 9.2 Government supply

| Buyer | Instrument / gate | What it demands |
|---|---|---|
| Cth (any) | Public Governance, Performance and Accountability Act 2013 + Commonwealth Procurement Rules (Finance) | value-for-money test; officials follow CPR process — supplier side: register, insure, comply with contract |
| Cth | AusTender Supplier Module (SMP) registration | free, required to bid |
| Cth | Procurement Connected Policies | payment ≤20 days under $1m, Black Economy Policy (ATO tax-clearance), Indigenous/other policies per contract |
| Cth building work | Building Code 2016 | electrical subbies on Cth-funded building projects can be captured — check per job |
| Cth info handling | Protective Security Policy Framework (PSPF) | contractual security obligations if touching official information |
| Qld | Queensland Procurement Policy + Ethical Supplier Mandate | QTenders registration; local-benefit weighting (regional advantage) |
| Qld building/electrical on state assets | QBuild prequalification (PQC) | graded prequal before tender on state buildings |
| Qld construction payment | BIFUPA 2017 (above) | payment claims/adjudication on gov construction too |
| Local gov (your council) | council supplier registration + own procurement policy | usually lightest gate |

## 9.3 Defence / military

| Activity | Instrument | Gate |
|---|---|---|
| Selling to ADF | AusTender ATMs (CASG), Defence Procurement Policy Manual process | bid + contract; often requires membership of the Defence Industry Security Program (DISP) + AGSVA clearances (Baseline/NV1) when security aspects exist |
| Defence industry conduct | Defence Industry Code of Conduct | signed as condition of many contracts |
| Exporting controlled goods/tech | Defence Trade Controls Act 2012 (Cth), as amended by DTC Amendment Act 2024, commenced 1 Sep 2024 | s 10 supply DSGL tech offshore; s 10A supply DSGL tech to foreign persons IN Australia; s 10B sensitive/very-sensitive re-supply; s 10C DSGL services offshore; s 14 publication. Permits from Defence Export Controls. AUKUS: licence-free AU↔UK↔US |
| Physical export of DSGL goods | Customs (Prohibited Exports) Regulations 1958 reg 13E | export permit (DECO) |
| Is the product even controlled? | Defence and Strategic Goods List (DSGL) | check DECO DSGL search tool per product. Typical maker items (ESP32, consumer sonar) almost certainly NOT listed — verify before any defence-style sale |
| Sanctions (any export) | Charter of the United Nations Act 1945 + Autonomous Sanctions Act 2011 (Cth) | end-user/end-use diligence, denied-party screening |
| Bribery of foreign officials | Criminal Code Act 1995 (Cth) s 70.2 | offence — distributors/agents overseas |
| US-origin parts | ITAR 22 CFR 120–130 / EAR 15 CFR 730–774 (US law, bites re-export) | only if controlled US content — unlikely at typical maker BOM level |
| Critical-infrastructure customers (ports, marinas) | Security of Critical Infrastructure Act 2018 (Cth) | SOCI obligations flow into supplier contracts |

## 9.4 IP (already §3.2) — Acts for reference

Patents Act 1990, Designs Act 2003, Trade Marks Act 1995, Copyright Act 1968
(firmware, docs), Circuit Layouts Act 1989 (Cth).

# §10 Document access — the corpus every agent reads

Goal: any agent quotes the actual clause, not from memory. Three tiers:

**Tier 1 — Acts and Regulations: free, legal, full text.**
legislation.gov.au (Cth) and legislation.qld.gov.au (Qld) are authorised
sources, CC BY 4.0, dated compilations with series numbers, PDF/DOCX/EPUB.
Download the ~30 instruments in §3.1/§3.3/§9.1–§9.4 — that is 95% of typical
exposure. Agents may store, quote, and cite them freely. Cite format:
instrument + section + compilation date.

**Tier 2 — Standards that are actually legislative instruments: free.**
Button-battery information standard, mandatory safety standards, codes of
practice, EMC/radio labelling notices — all on legislation.gov.au at $0.

**Tier 3 — AS/NZS/ISO copyright standards: paid per PDF, cheap legal reads.**
- Buy the handful that bite: AS/NZS 3000, 3004, CISPR 32, 4268, 62368.1 —
  one-off ~few hundred $ total; licence covers internal use (agent reading the
  local copy = internal use — confirm per licence text; never redistribute).
- Standards Australia **Reader Room** (standards.org.au): free account, 3
  standards/year, 24 h view each, personal non-commercial only — NOT for work.
- Some public/university libraries: read-only access terminals (e.g. State
  Library of Qld, university libraries) — fine for a look before buying.
- **Incorporated by reference on FOL**: where a Cth instrument incorporates a
  standard to be freely accessible (Senate scrutiny Principle (f)), the
  standard is viewable via that instrument's record on legislation.gov.au —
  check each instrument's "Incorporated documents" listing. Free, legal,
  patchy coverage.

**Corpus layout (no new program — existing stack):**

```
~/certdesk/corpus/
  acts/         tier 1 PDFs, named <instrument>_<compilation-date>.pdf
  instruments/  tier 2
  standards/    tier 3 purchased PDFs + IBR links file
```

1. One-time download script fills `acts/`.
2. `openviking add_resource` on the dir — /mcp already shared by Claude,
   Prime, Hermes, so every agent gets clause-level search.
3. attorney agent (Claude Code) already reads local files + cites Act/section
   — its brief points at the corpus dir.
4. RAGFlow (:9240) optional for GUI chat-with-PDF.
5. House rule: agent cites instrument + section + compilation version/date,
   never memory alone; watch screen (§4.3.7) re-pulls acts quarterly.
