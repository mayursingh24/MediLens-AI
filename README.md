# MediLens AI 2.0 — AI-Assisted Medication Reconciliation & Safety Platform

[![Live Production](https://img.shields.io/badge/Production%20Live-medilens--ai.up.railway.app-111111.svg?style=for-the-badge&logo=railway&logoColor=white)](https://medilens-ai-production-d76e.up.railway.app/)
[![Python Version](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-222222.svg?style=flat-square)](https://www.python.org/)
[![Framework](https://img.shields.io/badge/framework-Flask%203.1.3-333333.svg?style=flat-square)](https://flask.palletsprojects.com/)
[![Database](https://img.shields.io/badge/database-MySQL%208.0%2B-444444.svg?style=flat-square)](https://www.mysql.com/)
[![AI Vision](https://img.shields.io/badge/AI%20Vision-Gemini%203%20Flash%20%2B%20Groq-555555.svg?style=flat-square)](https://aistudio.google.com/)
[![Deployment](https://img.shields.io/badge/deployment-Railway%20Cloud-111111.svg?style=flat-square&logo=railway)](https://medilens-ai-production-d76e.up.railway.app/)
[![License](https://img.shields.io/badge/license-MIT-666666.svg?style=flat-square)](LICENSE)

> **Helping patients and caregivers verify prescriptions, reconcile hospital discharge changes, screen active-ingredient risks, and coordinate home medication care safely.**

MediLens AI 2.0 upgrades the repository from a single-document prescription scanner into an **AI-assisted medication reconciliation and safety continuity platform** built for Indian prescriptions, brand variations, fixed-dose combinations (FDCs), and post-discharge transitions.

---

## Table of Contents

1. [Clinical Focus & Safety Boundaries](#1-clinical-focus--safety-boundaries)
2. [How MediLens AI 2.0 Works End-to-End](#2-how-medilens-ai-20-works-end-to-end)
3. [Phase 0 Safety Architecture (Core Engineering Fixes)](#3-phase-0-safety-architecture-core-engineering-fixes)
4. [Platform Capabilities](#4-platform-capabilities)
5. [System Architecture & End-to-End Flow](#5-system-architecture--end-to-end-flow)
6. [Database Schema & Audit Model](#6-database-schema--audit-model)
7. [Design System & Accessibility](#7-design-system--accessibility)
8. [Repository Structure](#8-repository-structure)
9. [Routes & Blueprint Reference](#9-routes--blueprint-reference)
10. [Local Windows Setup Guide](#10-local-windows-setup-guide)
11. [Environment Variables (`.env`)](#11-environment-variables-env)
12. [Railway Cloud & Docker Deployment](#12-railway-cloud--docker-deployment)
13. [Automated Verification & Synthetic Validation Benchmark](#13-automated-verification--synthetic-validation-benchmark)
14. [Author & License](#14-author--license)

---

## 1. Clinical Focus & Safety Boundaries

> [!IMPORTANT]
> **Scope & Safety Statement**:
> MediLens AI is an **AI-assisted medication verification, reconciliation, and care coordination tool** — NOT an autonomous clinical system, diagnostic engine, or prescribing authority. It never auto-generates active dose schedules prior to human confirmation, never invents missing prescription fields, never declares a medication batch authentic from absence on an alert index, and never advises changing or stopping therapy without clinician or pharmacist confirmation.

In real-world hospital discharges and multi-doctor OPD visits, patients often leave with overlapping prescriptions, altered strengths, swapped Indian brand names (for example, `Telma 40` at baseline vs. `Telmikind 40` at discharge), fixed-dose combinations sharing paracetamol or NSAIDs, and omitted chronic home medicines that were neither explicitly continued nor stopped. MediLens AI structures these transitions into reviewable ledgers while preserving every raw source extraction and flagging gaps for human confirmation.

---

## 2. How MediLens AI 2.0 Works End-to-End

1. **Upload Document (`/prescriptions/upload`)** or **Reconcile Two Documents (`/reconciliation`)**:
   - Accepts handwritten prescriptions, hospital discharge summaries, prior medication lists, and pharmacy bills (`.jpg`, `.jpeg`, `.png`, `.webp`, `.pdf` up to 16 MB).
   - Multi-page PDFs are rendered with **Poppler** (`pdf2image`), enhanced with **OpenCV** (blur, contrast, lighting quality checks + CLAHE), tokenized with **Tesseract OCR**, and parsed by **Google Gemini (`gemini-3-flash-preview` / `gemini-3.1-flash-lite`)** via strict `null`-preserving JSON rules.
2. **ABDM Active-Ingredient Normalization (`app/services/drug_registry/abdm_service.py`)**:
   - Maps Indian trade names and FDCs to canonical generic ingredients, ABDM reference codes, strengths, and dosage forms (for example, mapping `Combiflam` to `["ibuprofen", "paracetamol"]` and both `Telma 40` / `Telmikind 40` to `["telmisartan"]`).
3. **MedGuard Safety Screening (`app/services/safety/medguard_service.py`)**:
   - Runs three deterministic screens without relying on the discontinued NLM RxNav DDI API:
     - **Curated Source-Backed DDIs (`CURATED_DDI_DATABASE`)**: e.g., Clopidogrel + Omeprazole (CYP2C19 inhibition), Antiplatelet + NSAID bleeding risk, ARB/ACEi + NSAID renal strain.
     - **Active-Ingredient & Therapeutic Class Overlap**: flags same-class duplications and hidden ingredient overlap across FDCs (e.g., `Dolo 650` + `Combiflam` duplicating `paracetamol`).
     - **Allergy Cross-Sensitivity Screening (`ALLERGY_CLASS_TREE`)**: checks structured patient `AllergyRecord` classes against active ingredients (e.g., `Penicillin` allergy flagging `Augmentin 625` containing `amoxicillin`).
4. **Verification Gate Before Scheduling (`/prescriptions/<id>/result`)**:
   - Immediately after upload, **zero reminder schedules are activated**.
   - A side-by-side document viewer lets a patient, caregiver, or clinician inspect original scans alongside extracted fields (`strength`, `dosage`, `frequency`, `duration_days`, `food_instruction`) and either confirm or escalate (`escalated_to_clinician`).
   - Only orders with `transcription_confirmed`, non-discontinued status, and complete `name`, `strength`, `dosage`/`frequency`, and `duration_days > 0` unlock active reminder slots (`app/services/medication/schedule_service.py`).
5. **Discharge-to-Home Reconciliation (`/reconciliation`)**:
   - Compares a patient's baseline regimen against a newer discharge summary by canonical active ingredients, grouping differences into 6 explicit states and surfacing combined cross-document MedGuard warnings before export to a printable **Unified Care Report** (`/reconciliation/<id>/care-report`).

---

## 3. Phase 0 Safety Architecture (Core Engineering Fixes)

Before adding new capabilities, MediLens AI 2.0 resolved five foundational safety failure modes identified in prescription scanners:

| Safety Fix | Previous Unsafe Behavior | MediLens AI 2.0 Architecture |
|---|---|---|
| **01. Schedule Verification Gate** | Auto-created daily dose reminders immediately upon upload | Reminders stay blocked (`schedule_blocked_reason`) until human verification confirms complete `name`, `strength`, `dosage`, `frequency`, and `duration_days`. |
| **02. Zero Fabricated Defaults** | Invented `5 days`, `1 tablet`, `1-0-0`, or `After food` when omitted | Omitted values stay SQL `NULL` / Python `None` and display `"Not specified — verification required"`. |
| **03. Canonical Reconciliation** | Matched medicines by raw brand string and labeled omitted drugs `"Discontinued"` | Matches via ABDM active ingredients and categorizes strictly into 6 classes; unmentioned prior drugs become `not_mentioned_review_required`. |
| **04. Separated Verification State** | Equated high OCR word similarity with human verification and inflated scores `>= 90%` | Tracks machine OCR agreement (`ocr_matched`, `ocr_partial`, `ocr_mismatch`, `ocr_unavailable`) separately from human confirmation (`pending_review`, `transcription_confirmed`, `escalated_to_clinician`) while keeping raw extractions immutable. |
| **05. Ingredient-Level Screening** | First-token word splitting (`name.split()[0]`) missed FDC overlaps and relied on discontinued endpoints | Screens normalized active ingredients via `CURATED_DDI_DATABASE`, FDC duplication checks, and `ALLERGY_CLASS_TREE`, escalating to clinicians instead of giving prescribing commands. |

### The 6 Reconciliation Classifications
- `unchanged` — Same canonical ingredient(s), matching strength and dosing schedule (even across brand name changes such as `Telma 40` -> `Telmikind 40`).
- `dose_changed` — Matching active ingredient(s) with altered strength, slot frequency, or duration.
- `newly_prescribed` — Active ingredient introduced in the newer document.
- `explicitly_discontinued` — Explicit `STOP` / `DISCONTINUE` / `HOLD` directive documented.
- `not_mentioned_review_required` — Present on prior medication record, absent from newer document without a stop instruction (flagged for doctor/pharmacist clarification).
- `conflicting_instructions` — Duplicate/contradictory dosing entries requiring resolution.

---

## 4. Platform Capabilities

- **Smart Discharge Reconciliation (`/reconciliation`)**: Compare existing uploads or upload a prior list + discharge summary together; includes an illustrative **Synthetic Discharge Demo** (`POST /reconciliation/synthetic-demo`) with interactive item resolution (`confirmed_active`, `confirmed_discontinued`, `escalated_to_clinician`) and printable Unified Care Report (`/reconciliation/<id>/care-report`).
- **Side-by-Side Verification Workspace (`/prescriptions/<id>/result`)**: Displays the original document image alongside editable verification fields, logging field amendments cleanly into `verification_events`.
- **ABDM Drug Registry Explorer (`/registry`)**: Search normalized Indian formulations, fixed-dose combinations, ABDM codes, and manufacturers (`GET /registry/api/search`).
- **FamilyCare Continuity & Caregiver Access (`/familycare`)**: Multi-profile adherence monitoring (`Profile`), structured allergy management (`AllergyRecord`), and revocable role-scoped caregiver access (`viewer`, `dose_logger`, `care_coordinator`) producing low-bandwidth, print-ready shared care reports (`/care-report/<share_token>`) containing **only** human-verified active medications.
- **RecallGuard Batch & QR Checker (`/recallguard`)**: Parses GS1 / Schedule H2 packaging QR strings or manual drug/batch entries against imported CDSCO Not-of-Standard Quality (NSQ) and spurious drug alert records (`Seed + custom BatchAlertRecord`), returning strictly one of three outcomes:
  1. `alert_match_found`
  2. `insufficient_information`
  3. `no_matching_alert_found` *(explicitly states absence from the index does NOT verify authenticity)*
- **Smart Affordability Comparison (`/affordability`)**: Exact active ingredient + strength + dosage form + pack size PMBI Jan Aushadhi MRP comparisons (`PMBI Official Product & MRP Schedule`, date-stamped `Nov 2026`), monthly regimen cost estimates, explicit `unavailable` reporting when unmatched, and a mandatory prescriber/pharmacist switch caution notice.
- **Patient Health Timeline (`/timeline`)**: Reverse-chronological continuity audit ledger of uploads, discharges, reconciliation decisions, allergies, and field verifications with preserved document sources and dates.
- **Read-Only Document Explainer (`/assistant`)**: Explains saved document entries and verified reminder slots in English, Hindi, or Hinglish; automated symptom triage (`POST /assistant/triage`) is explicitly disabled with HTTP `410`.
- **Accessible Audio & Readability Tools**: Global `A+` large-print mode toggle and Web Speech API English/Hindi spoken summaries for verified care instructions.
- **Nearby Pharmacy Finder (`/pharmacy`)**: Public map discovery via Google Places or OpenStreetMap Nominatim with explicit confirmation notice for in-store stock.

---

## 5. System Architecture & End-to-End Flow

### High-Level System Architecture

```mermaid
flowchart LR
    subgraph UI["Frontend Layer (Jinja2 + Alabaster UI)"]
        U1["Landing (WebGL 3D) & Auth"]
        U2["Side-by-Side Verification Workspace"]
        U3["Discharge Reconciliation & Care Report"]
        U4["Schedule Gate, FamilyCare & RecallGuard"]
    end

    subgraph WEB["Flask Blueprints (12 Modules / 58 Routes)"]
        R1["prescriptions, reconciliation, schedule"]
        R2["familycare, recallguard, registry, profiles"]
        R3["medicines, assistant, pharmacy, dashboard, auth"]
    end

    subgraph SVC["Core Services & Deterministic Safety Engines"]
        S1["Poppler + OpenCV + Tesseract OCR + Gemini 3 Flash Preview"]
        S2["ABDM Active-Ingredient Registry"]
        S3["MedGuard Engine (Curated DDIs, FDC Overlap, Allergy Tree)"]
        S4["Verification Gate + 6-Class Reconciler"]
        S5["PMBI MRP Engine + RecallGuard CDSCO Matcher + Groq Explainer"]
    end

    subgraph DB["Persistence Layer (MySQL 8.0 / SQLite Testing)"]
        D1["prescriptions, medicines, schedules, profiles"]
        D2["documents, extraction_runs, medication_orders"]
        D3["reconciliation_sessions, safety_alerts, verification_events"]
        D4["allergy_records, caregiver_access, batch_alert_records"]
    end

    UI --> WEB
    WEB --> SVC
    SVC --> DB
```

### Multimodal Extraction & Verification Pipeline

```mermaid
flowchart TD
    U["Upload Scan or PDF (JPG, PNG, WEBP, PDF)"] --> V["MIME & Extension Validation"]
    V --> P{"PDF?"}
    P -- Yes --> POP["Poppler PDF Rendering (300 DPI)"]
    P -- No --> CV["OpenCV Quality & CLAHE Preprocessing"]
    POP --> CV
    CV --> OCR["Tesseract OCR (Independent Baseline Tokens)"]
    CV --> VLM["Gemini 3 Flash Preview Vision Extraction (google-genai)"]
    OCR & VLM --> PARSE["Strict Null-Preserving Parser & OCR Match Validator"]
    PARSE --> ABDM["ABDM Brand-to-Ingredient Normalization"]
    ABDM --> MG["MedGuard Screening (DDIs, FDC Overlaps, Allergies)"]
    MG --> DB["Persist Document, ExtractionRun, MedicationOrder & SafetyAlerts"]
    DB --> GATE{"Human Verification Gate"}
    GATE -- "Pending / Incomplete / Escalated" --> HOLD["Schedules Blocked (Verification Required)"]
    GATE -- "Confirmed + Complete Fields" --> SCHED["Activate Daily Reminder Slots"]
```

---

## 6. Database Schema & Audit Model

Supported on **MySQL 8.0+** (production / Railway) and **SQLite in-memory** (automated pytest suite via `TestingConfig`), synced cleanly via `app/utils/db_sync.py`.

```mermaid
erDiagram
    users ||--o{ profiles : "owns"
    users ||--o{ prescriptions : "uploads"
    users ||--o{ reconciliation_sessions : "runs"
    users ||--o{ caregiver_access : "grants"
    profiles ||--o{ prescriptions : "receives"
    profiles ||--o{ allergy_records : "documents"
    profiles ||--o{ schedules : "tracks"
    prescriptions ||--o{ medicines : "extracts"
    prescriptions ||--o{ documents : "anchors"
    documents ||--o{ extraction_runs : "logs"
    prescriptions ||--o{ medication_orders : "snapshots"
    medicines ||--o{ schedules : "activates when verified"
    schedules ||--o{ medication_logs : "records taken/skipped"
    reconciliation_sessions ||--o{ reconciliation_items : "compares"
    reconciliation_sessions ||--o{ safety_alerts : "flags"
    reconciliation_items ||--o{ verification_events : "audits"
    medicines ||--o{ verification_events : "tracks edits"
```

| Table / Model | File | Purpose |
|---|---|---|
| `users` (`User`) | `app/models/user.py` | Scoped credentials, preferred language, audit ownership |
| `profiles` (`Profile`) | `app/models/profile.py` | Family member profiles (`age_category`, weight, pregnancy context, allergies list) |
| `prescriptions` (`Prescription`) | `app/models/prescription.py` | Uploaded document metadata, `document_type`, `facility_name`, `verification_gate_status` |
| `medicines` (`Medicine`) | `app/models/medicine.py` | Extracted & nullable fields, `abdm_drug_code`, `ocr_agreement_status`, `human_verification_status`, `schedule_blocked_reason` |
| `schedules` & `medication_logs` | `app/models/schedule.py`, `medication_log.py` | Verified-only active daily slots and `taken`/`skipped`/`snoozed` dose history |
| `documents` & `extraction_runs` | `app/models/v2_models.py` | Immutable document & OCR/VLM latency/raw output audit records |
| `drug_references` (`DrugReference`) | `app/models/v2_models.py` | Cached/curated ABDM drug ingredient & strength lookup table |
| `medication_orders` (`MedicationOrder`) | `app/models/v2_models.py` | Raw normalized medication order snapshots per document |
| `reconciliation_sessions` & `reconciliation_items` | `app/models/v2_models.py` | Cross-document baseline vs. discharge comparison state & resolution audit |
| `allergy_records` (`AllergyRecord`) | `app/models/v2_models.py` | Structured allergen name, drug class, severity, and reaction log |
| `safety_alerts` (`SafetyAlert`) | `app/models/v2_models.py` | Persisted DDI, duplicate FDC, allergy, and age-context alerts |
| `verification_events` (`VerificationEvent`) | `app/models/v2_models.py` | Immutable per-field edit and clinician escalation history |
| `caregiver_access` (`CaregiverAccess`) | `app/models/v2_models.py` | Role-scoped permissions, revocable `share_token`, consent status |
| `batch_alert_records` (`BatchAlertRecord`) | `app/models/v2_models.py` | Indexed CDSCO NSQ and spurious batch records for RecallGuard |
| `notifications` & `audit_logs` | `app/models/notification.py`, `audit.py` | Verification prompts & security event trail |

---

## 7. Design System & Accessibility

- **Visual Direction**: Calm alabaster clinical ledger (`#F4F4F0` page surface, `#FFFFFF` cards, `#111111` ink, 1px hairline borders `#E4E4E0`) engineered to eliminate decorative clutter, neon gradients, and UI emoji chrome.
- **Typography**: `Space Grotesk` (display headers), `Inter` (readable body & sentence-case controls), `JetBrains Mono` (drug codes, timestamps, batch numbers).
- **Accessibility & Responsive Design**: Global `A+` large-print toggle persisted in `localStorage`, mobile bottom navigation bar, stacked responsive tables on narrow viewports, print stylesheets on care reports, and interactive 3D protein hero model on `/` (`static/js/protein-3d.js`).

---

## 8. Repository Structure

```text
MediLens-AI/
├── app/
│   ├── __init__.py                         # Application factory, schema sync & session context
│   ├── extensions.py                       # SQLAlchemy, Migrate, CORS setup
│   ├── models/
│   │   ├── medicine.py, prescription.py, profile.py, schedule.py, user.py, ...
│   │   └── v2_models.py                    # MediLens 2.0 reconciliation, allergy, recall, caregiver tables
│   ├── routes/
│   │   ├── prescription_routes.py          # Upload, side-by-side result, verify gate, doctor handover report
│   │   ├── reconciliation_routes.py        # Multi-doc reconciliation, synthetic demo, Unified Care Report
│   │   ├── schedule_routes.py              # Verification-gated schedule timetable & dose logs
│   │   ├── recallguard_routes.py           # CDSCO batch & QR lookup UI + JSON API
│   │   ├── familycare_routes.py            # FamilyCare dashboard, revocable caregiver reports, affordability, timeline
│   │   ├── registry_routes.py              # ABDM Drug Registry explorer + /evaluation synthetic benchmark view
│   │   ├── medicine_routes.py, profile_routes.py, assistant_routes.py, pharmacy_routes.py, auth_routes.py, dashboard_routes.py
│   ├── schemas/                            # JSON serializers for medicine & prescription APIs
│   ├── services/
│   │   ├── ai/                             # gemini_service.py (google-genai), groq_service.py, extraction_validator.py, safety_engine.py, patient_context.py
│   │   ├── drug_registry/abdm_service.py   # ABDM brand-to-ingredient catalog & lookup
│   │   ├── medication/                     # reconciliation_service.py, schedule_service.py, comparison_service.py, medicine_info_service.py, adherence_service.py
│   │   ├── safety/                         # medguard_service.py, recallguard_service.py
│   │   ├── pricing/price_service.py        # Exact PMBI Jan Aushadhi MRP index
│   │   ├── ocr/, pdf/, vision/, pharmacy/, voice/
│   └── utils/                              # db_sync.py, json_parser.py, file_handler.py, security.py, validators.py
├── evaluation/
│   └── benchmark_runner.py                 # 60-case reproducible synthetic safety & reconciliation benchmark
├── static/                                 # Alabaster CSS, WebGL 3D hero, speech & schedule JS
├── templates/                              # Jinja2 HTML views (reconciliation, familycare, recallguard, registry, evaluation, prescriptions, schedule, medicines, profiles, assistant, pharmacy)
├── tests/                                  # 29 automated pytest unit & HTTP integration tests
├── config.py                               # Config, ProductionConfig, TestingConfig (SQLite in-memory)
├── Dockerfile, Procfile, nixpacks.toml, railway.json, requirements.txt, wsgi.py, app.py
└── README.md
```

---

## 9. Routes & Blueprint Reference

| Blueprint | Key Endpoints | Function |
|---|---|---|
| `dashboard` | `/`, `/dashboard`, `/preview` | Landing page & patient safety overview |
| `auth` | `/register`, `/login`, `/logout`, `/api/auth/language` | Authentication & language preferences |
| `prescriptions` | `/prescriptions/upload`, `/prescriptions/<id>/result`, `/prescriptions/<id>/verify`, `/prescriptions/history`, `/prescriptions/<id>/doctor-report` | Upload, side-by-side human verification gate, archive & doctor handover |
| `reconciliation` | `/reconciliation/`, `/reconciliation/compare`, `/reconciliation/synthetic-demo`, `/reconciliation/<id>`, `/reconciliation/item/<item_id>/resolve`, `/reconciliation/<id>/care-report` | Discharge reconciliation, resolution workflow & Unified Care Report |
| `schedule` | `/schedule/`, `/schedule/log`, `/schedule/<id>/edit-time`, `/schedule/<id>/toggle` | Verified-only daily schedule & adherence log |
| `medicines` | `/medicines/`, `/medicines/<id>`, `/medicines/shopping-list`, `/medicines/check-food` | Documented medicine list, monographs & refill checklist |
| `recallguard` | `/recallguard/`, `/recallguard/api/check` | Batch/QR checker against CDSCO alerts |
| `familycare` | `/familycare`, `/familycare/invite`, `/familycare/<id>/revoke`, `/care-report/<share_token>`, `/affordability`, `/timeline` | Caregiver consent, shared low-bandwidth reports, PMBI affordability, health timeline |
| `profiles` | `/profiles/`, `/profiles/create`, `/profiles/<id>/edit`, `/profiles/<id>/select`, `/profiles/<id>/allergies/add`, `/profiles/allergies/<id>/delete` | Family profiles & structured `AllergyRecord` entries |
| `registry` | `/registry`, `/registry/api/search`, `/evaluation` | ABDM Drug Registry search & benchmark runner view |
| `assistant` | `/assistant/`, `/assistant/ask` (`/assistant/triage` returns HTTP `410`) | Read-only Medication Document Explainer |
| `pharmacy` | `/pharmacy/`, `/pharmacy/search` | Public GPS/address nearby pharmacy lookup |

---

## 10. Local Windows Setup Guide

1. **Install Prerequisites**:
   - Python 3.11+ (`python --version`)
   - MySQL Server 8.0+ (or run pytest locally with `TestingConfig` SQLite in-memory)
   - [Tesseract OCR](https://github.com/UB-Mannheim/tesseract/wiki) (`C:\Program Files\Tesseract-OCR\tesseract.exe`)
   - [Poppler for Windows](https://github.com/oschwartz10612/poppler-windows/releases) (only required for multi-page PDF uploads)
2. **Create Virtual Environment & Install Dependencies**:
   ```powershell
   git clone https://github.com/mayursingh24/MediLens-AI.git
   cd MediLens-AI
   python -m venv venv
   .\venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. **Initialize Schema & Run Dev Server**:
   ```sql
   CREATE DATABASE IF NOT EXISTS medilens CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
   ```
   ```powershell
   flask --app app.py init-db
   python app.py
   ```
   Open `http://127.0.0.1:5000`.

---

## 11. Environment Variables (`.env`)

```ini
SECRET_KEY=replace_with_32_byte_random_secret

# MySQL (or set MYSQL_URL directly on Railway)
MYSQL_HOST=localhost
MYSQL_PORT=3306
MYSQL_DATABASE=medilens
MYSQL_USER=root
MYSQL_PASSWORD=your_mysql_password

# AI Vision & Text Models
GEMINI_API_KEY=your_gemini_api_key
GROQ_API_KEY=your_groq_api_key

# Optional Integrations
ABDM_DRUG_REGISTRY_URL=
ABDM_CLIENT_ID=
ABDM_CLIENT_SECRET=
MAPS_API_KEY=

# Local Windows Binary Paths
TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe
POPPLER_PATH=C:\poppler\poppler-26.02.0\Library\bin

PORT=5000
```

---

## 12. Railway Cloud & Docker Deployment

The application builds cleanly using [Dockerfile](Dockerfile) (`python:3.12-slim` with `tesseract-ocr`, `poppler-utils`, `libgl1`, `libglib2.0-0`), [railway.json](railway.json), [nixpacks.toml](nixpacks.toml), and [wsgi.py](wsgi.py):

- **Start command**: `gunicorn --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 120 wsgi:app`
- **Railway Variables**: Set `MYSQL_URL=${{MySQL.MYSQL_URL}}`, `SECRET_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, and `FLASK_ENV=production`.
- **Automated Schema Sync**: On startup (when not inside `pytest`), `app/__init__.py` invokes `sync_database_schema()` non-destructively to create missing tables and append MediLens 2.0 columns cleanly on MySQL.

---

## 13. Automated Verification & Synthetic Validation Benchmark

### Automated Test Suite
Run all unit and end-to-end Flask route/template tests (uses `TestingConfig` in-memory SQLite so no local MySQL daemon is required):

```powershell
$env:MEDILENS_NO_EAGER_APP='1'
python -m pytest -v
```

Latest verified run: **29 passed, 0 failed** across `tests/test_auth.py`, `tests/test_gemini.py`, `tests/test_ocr.py`, `tests/test_pharmacy.py`, `tests/test_prescription.py`, `tests/test_schedule.py`, `tests/test_security.py`, and `tests/test_medilens_v2.py`.

### Reproducible Synthetic Benchmark (`evaluation/benchmark_runner.py`)
Run the deterministic 60-case synthetic validation benchmark directly or visit `/evaluation`:

```powershell
$env:MEDILENS_NO_EAGER_APP='1'
python -c "import json; from evaluation.benchmark_runner import run_synthetic_benchmark; print(json.dumps(run_synthetic_benchmark(), indent=2))"
```

Latest observed synthetic benchmark results *(measured exclusively on deterministic synthetic test cases inside this repository — not a clinical trial or real-world hospital study)*:

| Evaluation Suite | Observed Result | Notes |
|---|---|---|
| Extraction Schema & Zero-Fabrication Fidelity | **12 / 12 (`100.0%`)** | Confirms omitted fields stay `NULL` and unclear orders remain unverified |
| Discharge Medication Reconciliation Accuracy | **16 / 16 (`100.0%`)** | Covers ABDM brand swaps, dose changes, explicit stops, conflicts & flagged omissions |
| MedGuard Curated Safety Detection (TP) | **12 / 12 (`100.0%`)** | Source-backed DDIs, FDC ingredient overlaps & allergy cross-sensitivity |
| False Alert Rate on Benign Regimens | **0.0% false alerts (8 / 8 controls)** | 0 false positives across 8 benign control combinations |
| Unsafe Schedule Verification Gate Blocking | **12 / 12 (`100.0%`)** | Safely holds unconfirmed/incomplete orders from reminder activation |
| Multilingual Hindi & English Summary Synthesis | **1 / 1 (`100.0%`)** | Generates clear Devanagari Hindi & English explanations from verified items |

---

## 14. Author & License

Crafted and maintained by **Mayur Singh** ([GitHub @mayursingh24](https://github.com/mayursingh24) · [LinkedIn](https://www.linkedin.com/in/mayursingh24)).  
Licensed under the **MIT License** — see [LICENSE](LICENSE).
