# Credifyer

**Intelligent Certificate & Credential Verification System**

Credifyer verifies an uploaded certificate the way a careful reviewer would: it
reads the document, confirms the issuing organisation actually exists, tests
whether the claims hold together, checks any cryptographic integrity signal, and
inspects the image for signs of manipulation. Every conclusion traces back to a
specific piece of evidence.

> **The architectural guarantee:** the authenticity verdict is computed by
> rule-based checks over a structured evidence record. A language model is used
> only to turn that record into readable prose — it never decides the outcome.
> Disable the model entirely and the verdicts are identical.

---

## Why this exists

Existing automated approaches solve one layer each:

| Approach | Verifies | Blind to |
| --- | --- | --- |
| Blockchain issuance | That a *pre-registered* credential matches what was issued | Certificates issued outside the system — i.e. almost all of them |
| Image forensics | That the document's pixels were not manipulated | Whether the claims printed on a clean document are true |

Neither asks whether the organisation named on the certificate **exists at
all**. The Axact "diploma mill" case — hundreds of fraudulent degree-issuing
websites operating for years — is exactly that gap.

Credifyer closes it by combining document-level forensics with external,
evidence-based verification of the organisation and the claim.

---

## The six checks

| Check | What it establishes | Needs network |
| --- | --- | --- |
| **Text extraction** | Organisation, recipient, role, dates, certificate ID — with per-field confidence | No |
| **Organisation verification** | The named organisation exists and has a legitimate, discoverable presence | Yes |
| **Role plausibility** | The claimed role or programme is credible *for that organisation* | Reuses the above |
| **Internal consistency** | The certificate does not contradict itself on dates, duration or parties | No |
| **Integrity signals** | Digital signature, QR code, published SHA-256 hash | No |
| **Image forensics** | Copy-move, splicing, removal and retouching | No |

### How organisation verification actually works

This is the check that closes the gap above, so it does real work rather than
guessing a domain. Three phases, all using free sources with no API key:

**1. Discovery — find the organisation's real website**

| Source | Gives |
| --- | --- |
| Curated registry | Known issuers, instantly and offline |
| **Wikidata** | Authoritative official website, founding year, entity type |
| **Web search** | Keyless DuckDuckGo (or a configured API), aggregators filtered out |
| Derived domains | Guessed names — last resort only, skipped when a real source answered |

**2. Probing — establish what is actually there**

DNS resolution and mail records · HTTP reachability and TLS validity ·
page title and content · **parked / for-sale placeholder detection**

**3. Legitimacy — weigh the evidence**

| Signal | Why it matters |
| --- | --- |
| **Domain age (RDAP)** | The strongest single signal from the phishing literature. Infosys: registered 1992. A fictitious "Global Institute": registered 5 months ago. |
| **Wikidata entry** | Real institutions have one. Invented ones do not. |
| **LinkedIn company page** | Strong corroboration that an employer actually operates |
| **Other social profiles** | Read from the organisation's own site footer |
| **Mail records** | An organisation with no MX is not running email |
| **Name agreement** | A *gate*, not a weighting — see below |

Two rules keep this honest:

- **Name agreement is a gate.** A reachable domain proves a website exists, not
  that it belongs to the named organisation. A fictitious issuer once resolved
  to a real, unrelated software company on 48% name agreement.
- **A tool outage is never evidence.** A throttled search, a timed-out lookup
  or a WAF-blocked page is reported as reduced coverage, never as "this
  organisation does not exist".

Repeat issuers are cached, so a second certificate from the same organisation
resolves with no external calls at all.

Checks run concurrently — the slow network branch overlaps the CPU-bound ones,
so a verification costs roughly `max(network, CPU)` rather than their sum.

### Absence of evidence is not evidence of absence

A check that finds nothing conclusive reports `insufficient`, which is
**excluded from the score** and its weight redistributed. A small training
provider with no website is not a forger, and scoring it as one would
manufacture false accusations. This is enforced in `scoring.py` and pinned by
tests.

---

## Quick start

Two terminals. No system packages, no GPU, no API keys required.

### 1. Backend

```bash
cd backend
python -m venv .venv
```

```bash
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate
```

```bash
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload
```

The API is at `http://localhost:8000`, with interactive docs at
`http://localhost:8000/docs`.

### 2. Frontend

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`.

### 3. Create an account

Register through the UI, or set an initial admin in `backend/.env`:

```bash
FIRST_ADMIN_EMAIL=admin@credifyer.app
FIRST_ADMIN_PASSWORD=ChangeMe123!
```

### Sample certificates

```bash
cd backend
python scripts/generate_samples.py --out ../samples
```

Generates genuine, tampered, date-inconsistent and fictitious-issuer
certificates that exercise every pipeline path. They are watermarked as samples
and are not real credentials.

---

## What runs out of the box

Credifyer degrades rather than failing. `GET /api/v1/health/capabilities`
reports exactly what is active, and the UI shows a banner when anything is
reduced.

| Component | Default | To upgrade |
| --- | --- | --- |
| OCR | RapidOCR (pip-only, ONNX) | Install Tesseract for higher accuracy on clean print |
| Forensics | ELA, copy-move, noise residual, JPEG ghost — no training needed | Train MFAN (below) |
| Reports | Deterministic template — provably cannot hallucinate | Run Ollama for natural prose |
| Database | SQLite, zero setup | PostgreSQL via `DATABASE_URL` |

### Optional: local LLM reports

```bash
ollama serve
ollama pull llama3.1:8b
```

Credifyer detects it automatically. Certificate evidence never leaves your
machine. Cloud providers are also supported — set `LLM_PROVIDER` to
`anthropic` or `openai` with the matching API key.

### Optional: the MFAN forensic model

The project's base paper is Xu et al., *"MFAN: Multi-Level Features Attention
Network for Fake Certificate Image Detection"*, Entropy 24(1):118, 2022. The
architecture is implemented in `backend/app/ml/mfan/model.py`.

```bash
pip install -r requirements-ml.txt

# With a labelled corpus (authentic/ and manipulated/ subfolders)
python -m app.ml.mfan.train --data-dir data/certificates --epochs 40

# Or synthesise forgeries from authentic certificates alone
python -m app.ml.mfan.train --synthetic-dir data/authentic --epochs 40
```

The best checkpoint by validation ROC-AUC is written to
`app/ml/weights/mfan.pt` and picked up on the next restart. Until then the
classical methods run alone, and every report says so.

> A model trained on synthetic manipulations detects *synthetic* manipulation.
> Evaluate against real forged certificates before quoting its accuracy.

---

## Theming

The entire visual system lives in one file:
[`frontend/src/styles/tokens.css`](frontend/src/styles/tokens.css).

It is organised in two layers, and the separation is the point:

- **Primitives** — a raw palette (`--cf-indigo-600`). Never used in a component.
- **Semantics** — role names (`--color-primary`, `--surface-raised`,
  `--text-muted`). Components bind only to these.

Because components reference *roles* rather than colours, re-theming means
repointing the semantic layer. Two alternate palettes ship ready to use:

```html
<html data-palette="trust-blue">   <!-- or "teal-graphite" -->
```

Spacing, radii, shadows, typography, motion, z-index and layout widths are all
tokenised too. Collapsing the `--duration-*` tokens disables every animation in
the app at once, which is exactly how `prefers-reduced-motion` is honoured.

**Rule:** no raw hex, rgb or px value appears in a component stylesheet. If a
value is missing, add a token first.

---

## Project layout

```
backend/
  app/
    core/          config, security (JWT, bcrypt), database, logging
    models/        SQLAlchemy — users, verifications, organisation cache
    schemas/       Pydantic request/response contracts
    api/routes/    auth, verifications, reports, health
    pipeline/
      evidence.py      the structured evidence record  ← the architectural boundary
      scoring.py       rule-based verdict derivation   ← NOT the LLM
      orchestrator.py  execution order and concurrency
      stages/          ingest, ocr, extraction, organization, role,
                       consistency, integrity, forensics
    ml/
      mfan/        base-paper model, dataset, training script
      registry.py  lazy, fail-soft model loading
    llm/
      narrator.py  the guardrails around report generation
      providers/   ollama, anthropic, openai, template
  tests/
  scripts/         sample certificate generator

frontend/
  src/
    styles/        tokens.css ← single source of truth
    theme/         TypeScript mirror (breakpoints, verdict vocabulary)
    lib/           API client, auth, polling hook, formatters
    components/    ui primitives, layout, verification views
    pages/         landing, auth, dashboard, verify, result, history
```

---

## How the LLM is constrained

Three mechanisms, not one request in a prompt:

1. **Ordering** — the narrator runs only after `scoring.py` has written the
   verdict. No code path lets narration precede or influence scoring.
2. **Input restriction** — the prompt contains the serialised evidence record
   and nothing else. No image, no network, no tools.
3. **Output verification** — `_verify_narration()` checks the prose against the
   record and rejects anything contradicting the computed verdict, falling back
   to the deterministic template.

The worst case for an LLM failure is a plainer report.

---

## Testing

```bash
cd backend
pytest -q
```

The suite pins the behaviours that are costly to regress:

- Insufficient evidence never reduces a score (`test_scoring.py`)
- A disqualifying finding overrides a high score
- **Genuine certificates are never flagged as copy-move** (`test_forensics.py`)
  — documents are adversarial for naive duplicate detection: repeated glyphs
  and decorative borders both self-match, and an earlier revision flagged every
  genuine sample as a critical forgery
- OCR word-boundary repair fixes merged words without corrupting proper nouns
  (`test_ocr_repair.py`) — "Infosys" must not become "In fosys"

```bash
cd frontend
npm run build        # type-checks and builds
```

---

## Configuration

Everything is declared in `backend/app/core/config.py` and overridable from
`.env`. See `.env.example` for the annotated list. Notable knobs:

| Setting | Default | Purpose |
| --- | --- | --- |
| `SCORE_WEIGHT_*` | 0.25 / 0.25 / 0.20 / 0.15 / 0.15 | Relative check importance |
| `VERDICT_*_MIN` | 88 / 70 / 45 / 25 | Score bands → verdict |
| `OCR_REVIEW_THRESHOLD` | 0.62 | Below this, flag for manual review |
| `ORG_TOTAL_BUDGET_SECONDS` | 12 | Cap on organisation lookups |
| `ORG_CACHE_TTL_HOURS` | 168 | Repeat issuers resolve instantly |

`GET /api/v1/health/scoring` exposes the live weights and thresholds, so a
verdict can always be explained from the running configuration.

---

## Production notes

- Set `SECRET_KEY` explicitly. The app refuses to start in production without
  one at least 32 characters long.
- Use PostgreSQL (`DATABASE_URL=postgresql+asyncpg://...`) and Alembic
  migrations; `create_all` will not apply column changes.
- The built-in rate limiter is per-process. Put a real gateway in front.
- Serve the frontend build (`npm run build` → `dist/`) from a static host or
  reverse proxy, with `/api` proxied to the backend.

---

## Base paper and scope

Forensic detection follows Xu et al. (Entropy, 2022). The contribution here is
the surrounding workflow: combining OCR extraction, organisation-existence
verification and role-plausibility checking against open-web evidence with
document forensics, in a single auditable pipeline that works on certificates
whose issuer never joined any verification scheme.

Organisation-legitimacy techniques (URL, TLS and site-structure signals) are
adapted from the e-commerce and phishing-detection literature, where they are
mature but have not previously been applied to credential verification.
