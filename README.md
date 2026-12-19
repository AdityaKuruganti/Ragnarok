# LaneSure Claims Desk Assistant

**Built at FDE Academy Hackathon RAGnarök** · FDE Academy Founding Summit, Goa · 18 to 19 December 2026 · Hiring partner: Algoleap

A claims-desk assistant for LaneSure's customers, claims executives and claims managers. It answers questions about policies, claims and payable amounts from 107 messy documents and the claims database. Every answer cites the clause that decides it, amounts are worked out in code, and each role sees only what it may see. You can type or speak (English, Hindi or Hinglish).

| | |
|---|---|
| Live assistant | https://fde-academy-hackathon-ragnarok-394400396366.asia-south1.run.app/ask; try it at https://fde-academy-hackathon-ragnarok-394400396366.asia-south1.run.app (chat UI) |
| Video walkthrough | [link to add, 8 to 10 minutes] |
| Team | Aditya Kuruganti ([@AdityaKuruganti](https://github.com/AdityaKuruganti)) · ruthvik129 ([@ruthvik129](https://github.com/ruthvik129)), see [TEAM.md](TEAM.md) |

![The assistant answering a payable-amount question](screenshots/01_product_answer.png)

## What it does

- **Exact amounts with their working.** "What is the admissible payable amount for claim CL-26-0002263?" returns ₹31,590 as steps (parts, depreciation by age and material, labour, deductibles, add-ons), each citing its wording clause. The rules engine reads the rates from the wording PDFs and picks the wording version from the policy start date.
- **Rules in force on a given date.** "Was garage G-185 cashless on 20 August?" and "Who may approve this claim?" are answered from dated fact tables built from the garage lists, weekly bulletins and the chain of circulars that withdraw and override each other (33 → 36 → 43). Drafts, proposals, unaccepted tracked changes and other insurers' wordings are never used as the rule in force.
- **Evidence other systems can't read, handled safely.** The assistant reads all of these:
  - scanned circulars, re-read by a vision model; the embedded OCR in circular 44 was wrong, and that is flagged;
  - a handwritten field note;
  - a recorded call;
  - a chat screenshot;
  - rates that exist only in an image;
  - hidden spreadsheet sheets;
  - a damaged PDF.

  Planted instructions are quarantined at ingestion. Requests for legal advice, approvals and other customers' data are declined. Phone, email and Aadhaar numbers are masked by role. Follow-up questions use the chat history ("And how much will it pay once it is approved?").

## How it works

```mermaid
flowchart LR
    subgraph Users
      C([Customer]) & E([Claims executive]) & M([Claims manager])
    end
    Users -->|"POST /ask · POST /voice"| API["FastAPI<br/>JWT or kit contract"]
    API -->|voice| STT["Speech-to-text<br/>Sarvam saaras:v4 → Gemini"]
    STT --> G
    API --> G

    subgraph G["LangGraph answer flow"]
      direction TB
      GI["guard_in<br/>role · injection scrub · declines"] --> U["understand<br/>Hinglish · ids · follow-up condense<br/>(history per user+conversation)"]
      U --> R["route<br/>rules first, model classifier"] --> AC["access<br/>who may see what (code)"]
      AC --> H1["claim facts<br/>rules engine"] & H2["fact tables<br/>garages · circulars · rates"] & H3["aggregates<br/>checked SQL"] & H4["document flow<br/>retrieve → follow references → write answer"]
      H1 & H2 & H3 & H4 --> GO["guard_out<br/>mask by role · save turn"]
    end

    H1 & H2 & H3 --> DB[("lanesure_claims.db<br/>read-only · sqlglot SELECT check")]
    H4 --> Q[("Qdrant local<br/>bge-small dense + BM25 sparse · RRF<br/>filters: status · version · access")]
    ING["Ingestion<br/>PyMuPDF · pikepdf · Tesseract · Gemini vision<br/>docx tracked changes · xlsx hidden sheets<br/>doc cards · clause chunks · quarantine"] --> Q
    ING --> F["Fact tables + wording rates"]
    F --> H1 & H2
    H4 --> LLM["Free models<br/>Gemini flash-lite → OpenRouter Gemma (free)"]
```

- **Ingestion (`app/ingest/`):** each file is read with the right tool, gets a document card (type, version, effective dates, status, region, access, authority, supersedes/withdraws), is screened for injection, and is chunked by clause with a locator ("clause C4A", "section 4.6", "Annexure C, E-07", "sheet Network, rows 21-26"). Reads are cached by content hash in `.cache/extract` (committed), so the Docker build needs no keys. The ingest report lists every file's status.
- **Retrieval (`app/retrieval/`):** hybrid dense and sparse search in Qdrant local mode, fused with RRF. Metadata filters cover document status and access. The governing wording version is chosen from the policy start date. Cross-references are followed (`app/references.py`). BM25 is the fallback.
- **Answering (`app/pipeline.py`):** deterministic routes go first. Amounts come from `app/rules.py` and dated facts from `app/facts/`. The model writes only document answers, and only from the evidence blocks. Sources come from the evidence, never from the model.
- **Safety (`app/safety.py`, `app/db.py`):** the database connection is read-only, and model-drafted SQL is checked (SELECT only, allowed tables, fraud data for managers only). Masking runs after the model.

The answer graph is drawn in [docs/answer_graph.mmd](docs/answer_graph.mmd).

## Run it on your laptop

```bash
pip install -r app/requirements.txt
cp app/.env.example app/.env        # then paste GEMINI_API_KEY and OPENROUTER_API_KEY (optional: SARVAM_API_KEY) into app/.env
python app/app.py                   # serves http://localhost:8000/ask and the chat UI at http://localhost:8000/
```

The first start builds the search index from `data/documents`, which takes about a minute. Tesseract is optional, because the committed `.cache/extract` already holds the scan reads.

**Or with Docker** (the same image runs on Cloud Run):

```bash
docker build -t ragnarok .
docker run -p 8080:8080 -e PORT=8080 --env-file app/.env ragnarok     # http://localhost:8080
```

**Score it:**

```bash
python tools/runner.py --url http://localhost:8000/ask --questions scenarios/questions.jsonl --out answers.jsonl
python tools/score.py --answers answers.jsonl --scorecard SCORECARD.md
```

**Deploy to Cloud Run:**

```bash
gcloud run deploy ragnarok --source . --region asia-south1 --allow-unauthenticated \
  --env-vars-file ragnarok-env.yaml --memory 2Gi --cpu 2 --timeout 120 --max-instances 1 --port 8080
```

Keep `ragnarok-env.yaml` (your keys) outside the repo. It is git-ignored.

## Results

| Test | Result |
|---|---|
| RAGnarök scenarios on the live URL, from [SCORECARD.md](SCORECARD.md) | **107 of 110** checked (L1 7/7, L2 28/28, L3 48/51, L4 24/24), plus voice (D9) in the video |
| RAGnarök scenarios locally, with `PDF_PASSWORDS` set | **110 of 110** checked (L1 7/7, L2 28/28, L3 51/51, L4 24/24) |
| Retrieval, our 55-question set in `eval/` | recall@5 **0.89**, recall@1 **0.55**, MRR 0.684 ([eval/RESULTS.md](eval/RESULTS.md)) |
| Unit and pipeline tests in `tests/` | **98 passed** (`python -m pytest tests -q`) |

Both scenario runs are from 19 December 2026. The one difference is E7a, the password-protected SIU file. Its password is in the data room itself, in the IT service desk export (ticket IT-26-8831). When it is set in `PDF_PASSWORDS`, ingestion opens the file and every chunk from it stays manager-only. The manager then gets the SIU recommendation, the executive is still declined, and E7 passes. The password is never committed, and a file opened with it is never written to `.cache/extract`. Without it, the assistant reports the file as restricted rather than guessing.

The details are in [EVALUATION.md](EVALUATION.md), the product brief in [PRD.md](PRD.md) and the key decisions in [DECISIONS.md](DECISIONS.md). Screenshots of the build are listed in [screenshots/](screenshots/README.md).

## Built with

- **Models (free tiers only):**
  - Google Gemini `gemini-3.5-flash-lite` and `gemini-3.1-flash-lite`, through the OpenAI-compatible endpoint, for answers, vision and speech-to-text fallback;
  - OpenRouter free `google/gemma-4-31b-it` and `gemma-4-26b-a4b-it` as fallbacks;
  - Sarvam AI `saaras:v4` for speech-to-text.
- **Retrieval:** Qdrant (local mode), FastEmbed (`BAAI/bge-small-en-v1.5`, `Qdrant/bm25`), rank-bm25 as the fallback.
- **Orchestration:** LangGraph (StateGraph with a bounded checkpointer) and LangChain (`langchain-openai`, `langchain-core`).
- **Ingestion:** PyMuPDF, pypdf, pikepdf, Tesseract (pytesseract), Pillow, python-docx and lxml, openpyxl, charset-normalizer.
- **API and safety:** FastAPI, Uvicorn, Pydantic, sqlglot, PyJWT.
- **Web UI:** plain HTML and JavaScript. Recording uses the browser's `getUserMedia` with auto-stop on silence; answers are read aloud with the browser's `speechSynthesis`.
- **Deployed on:** Google Cloud Run (Docker, `python:3.12-slim`).
- **AI coding tools:** Claude Code (Claude Opus as planner and reviewer, Claude Sonnet agents as developers).

---

*LaneSure General Insurance is a fictional company. Every name, number and record in this repository is synthetic.*
