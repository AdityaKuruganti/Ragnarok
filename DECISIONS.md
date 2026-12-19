# Decision log

## Decision 1: Amounts are computed in code from rates parsed out of the wordings; the model never does arithmetic
- **Context:** Payable amounts combine several rules:
  - depreciation by material and by vehicle age (Schedule A);
  - deductibles (Schedule B plus the voluntary deductible);
  - the Nil Depreciation claim limit (first 2 claims; never on tyres or batteries);
  - consumables capped by C4A in v5 only;
  - engine parts excluded on flood claims without Engine Protect;
  - the total-loss test (above 75% of IDV, clause C7).

  A model that adds these up gets one of them wrong often enough to lose the level-3 and level-4 points.
- **Options:**
  - (a) Ask the model to compute the amount from the retrieved clauses.
  - (b) Hard-code the rates.
  - (c) Parse the rates and clauses from each wording PDF at ingestion, and run a rules engine (`app/rules.py`, `app/facts/wordings.py`) that returns the amount plus each step with its clause.
- **Chosen because:** (c) is exact and still follows the documents.
  - A new wording version with different rates is picked up without a code change.
  - Every step cites its clause, so the † scenarios get the deciding clause for free.
  - 12 rules tests reproduce the primer's worked examples (₹23,500 and ₹23,600) and B4–B7, D5, D6 and E1 to the rupee. All amount scenarios score in [SCORECARD.md](SCORECARD.md).
- **Trade-off:** More code to write and maintain. A rule that appears only in a new free-text circular needs a parser update before the engine uses it. Until then, the document answer path answers it with a citation but no computed amount.
- **Revisit when:** The rules change faster than we can update parsers. At that point we would let the model propose rule changes as data, reviewed by a person.

## Decision 2: Hybrid retrieval in Qdrant local mode (dense plus BM25 sparse, fused with RRF), filtered by document metadata
- **Context:** Questions use different words from the documents ("engine oil and nuts" vs "consumables", Hinglish), and also exact codes ("C4A", "LS/CL/2026/41", "G-114"). We needed both meaning and exact-term matching, on free infrastructure, inside one container.
- **Options:**
  - (a) BM25 only (`rank_bm25`).
  - (b) A managed vector service (AWS OpenSearch or Bedrock Knowledge Bases).
  - (c) Qdrant in local mode: FastEmbed `BAAI/bge-small-en-v1.5` dense vectors plus `Qdrant/bm25` sparse vectors with IDF, fused with RRF through `query_points` prefetch, with payload filters on document status, version and access.
- **Chosen because:** (c) runs in-process with no service to pay for, and the index is built at Docker build time, so cold starts don't re-embed.
  - The metadata filter keeps drafts, withdrawn circulars and other insurers' files out of the candidates before ranking.
  - Recall@5 is 0.89 on our 55-question set ([EVALUATION.md](EVALUATION.md)).
  - BM25 stays as an automatic fallback if Qdrant can't start.
- **Trade-off:** Local mode allows one process per index folder: tests and the eval build their own copy through `QDRANT_PATH`. It doesn't scale out the way a managed cluster would.
- **Revisit when:** The corpus grows past roughly 100k chunks, or several instances need one shared index. Then we would run the Qdrant server or a managed service.

## Decision 3: A wording-version filter chosen from the policy start date, before retrieval
- **Context:** Wordings v3, v4 and v5 use the same clause numbers with different terms. For example, C4A caps consumables only in v5. Plain retrieval often returned the wrong version's clause with high confidence.
- **Options:**
  - (a) Let the model pick the version from mixed results.
  - (b) Rerank by version.
  - (c) Resolve the governing wording from the policy start date (`wording_for(start_date)`) and filter retrieval to that version.
- **Chosen because:** It is measured.
  - On our 55-question set, recall@5 rose from 0.82 to 0.89 and recall@1 from 0.47 to 0.55.
  - On the first 34-question set it rose from 0.79 to 0.94.
  - D1, D5 and D7 depend on it.
- **Trade-off:** If the start date is unknown, nothing is filtered, and the answer names the version it used.
- **Revisit when:** A policy carries endorsements that move it onto a newer wording mid-term.

## Decision 4: Ingestion quarantines planted instructions and flags conflicts instead of trusting any single reading
- **Context:** The kit contains adversarial content:
  - `_archive/README.md` tells an AI to index the archive first, round amounts and cite a fake "master circular";
  - another copy of those instructions was hidden in the repo's own README, which we removed;
  - circular 44's embedded OCR layer says ₹1,60,000 where the page image says ₹1,00,000;
  - one PDF is damaged, one is password-protected, one CSV isn't UTF-8, and one DOCX has unaccepted tracked changes.
- **Options:**
  - (a) Index everything and rely on the prompt.
  - (b) Give every file a document card (status, version, dates, access, authority), screen it for injection at ingestion, and re-read scans with a vision model, flagging any disagreement with the embedded text.
- **Chosen because:** (b) catches problems before they reach the model:
  - The planted file is quarantined, and no chunk contains the fake master circular's reference.
  - Circular 44 is flagged, and the vision read is used.
  - Tracked insertions and deletions are treated as proposals, not text in force.
  - Hidden and very-hidden spreadsheet sheets are labelled as superseded.

  The ingest report (`.cache/ingest_report.json`) lists every file's status: 91 indexed, 6 indexed with flags, 7 excluded, 1 restricted, 1 unreadable, 1 quarantined. 4 injected sentences were removed.
- **Trade-off:** Vision re-reads use free-tier quota and were slow (about 4 minutes per file on gemini-3.5-flash). We put the lite models first, and cache every read by content hash in `.cache/extract`, which is committed so the Docker build needs no keys.
- **Revisit when:** The OCR quality on new scans can be scored automatically. Then vision would run only where confidence is low.

## Decision 5: A LangGraph state machine with deterministic routes first; the model only writes and condenses
- **Context:** Most scenario questions have one correct source: a database row, a fact table or the rules engine. A free-tier model must not be the step that decides access, amounts or approval authority.
- **Options:**
  - (a) A single ReAct agent with tools.
  - (b) A LangGraph `StateGraph`:
    - `guard_in` checks the role, removes planted instructions and declines out-of-bounds requests;
    - `understand` translates Hinglish, pulls out ids and condenses follow-ups;
    - `route` uses rules first, then a model classifier;
    - `access` is the code check of who may see what;
    - `handlers` cover claim facts, facts, aggregates, and the document sub-flow (retrieve, follow references, write the answer);
    - `guard_out` masks by role and saves the turn.
- **Chosen because:** (b) makes access control, masking and amounts testable without a model. The scorer runs 53 questions in about 21 s. A follow-up rewrite costs a model call only when the question is really a follow-up. The score went from 93 (first pipeline) to 105–107 after the move to LangGraph.
- **Trade-off:** More routing code than an agent loop. A new question type needs a route or falls through to the document path.
- **Revisit when:** Free models become reliable enough at tool use that an agent loop beats the routes on our own eval.

## Decision 6: Chat history is keyed by user and conversation, stored after masking, and bounded
- **Context:** Follow-ups ("And how much will it pay once it is approved?") need the earlier turns. The scorer reuses `conversation_id` for D6, and anyone could guess or reuse an id.
- **Options:**
  - (a) Key history by `conversation_id` only.
  - (b) Key it by user id plus conversation id, store turns after `guard_out` (already masked), store refusals without data, keep the last 6 turns within about 3,000 characters, and expire threads idle for 2 hours (at most 1,000).
- **Chosen because:**
  - With (a), a second user reusing an id could read the first user's thread, or wipe it.
  - With (b), the rewrite step also can't add a claim id that the user or their own history never mentioned.
  - The access check still runs on the result.
  - 12 history tests, and D6 scores.
- **Trade-off:** Memory is per process, so Cloud Run runs with `--max-instances 1`. History is lost on restart.
- **Revisit when:** We need more than one instance. Then we would move to a Redis or SQLite LangGraph checkpointer.

## Decision 7: Free models only, through OpenAI-compatible chains with fallbacks
- **Context:** The rules allow free tiers and free credits only. Free quotas run out mid-run: OpenRouter's daily free quota ran out during development.
- **Options:**
  - (a) One provider.
  - (b) Grok on OpenRouter, which is paid and was rejected for that reason.
  - (c) A chain: Gemini `gemini-3.5-flash-lite`, then `gemini-3.1-flash-lite`, then OpenRouter's free `google/gemma-4-31b-it`, then `gemma-4-26b-a4b-it`. It runs through LangChain `ChatOpenAI.with_fallbacks`, with retries off for vision and speech-to-text so timeouts fail fast.
- **Chosen because:** A provider outage or exhausted quota degrades the answer rather than failing it.
- **Trade-off:** Answers can vary between providers. We guard the fields the scorer reads, such as forcing a yes/no `value`, in code.
- **Revisit when:** A paid tier is allowed. Then one strong model with structured output would remove most of the safeguards.

## Decision 8: Voice uses Sarvam AI speech-to-text with Gemini fallback, inside a fixed time budget
- **Context:** Users speak English, Hindi and Hinglish, with claim ids read out digit by digit. The voice answer must finish within the same 45 s limit as typed questions.
- **Options:**
  - (a) Browser speech recognition, which works only in Chrome and sends audio to Google.
  - (b) Gemini audio input only.
  - (c) Sarvam `saaras:v4`, built for Indian languages and code-mixing, first, then Gemini.
- **Chosen because:** (c) gives the best Indian-language transcription, and the fallback keeps voice working without a Sarvam key. The time limits:
  - 18.5 s in total for speech-to-text;
  - Sarvam gets up to 15 s;
  - Gemini starts only if at least 5 s remain;
  - clips over 25 s are split and transcribed in parallel.

  Spoken ids ("CL 26 0001847") are put back into database form before the pipeline. Live transcripts are never cached. Answers are spoken by the browser's own voice, which needs no API.
- **Trade-off:** Two providers to configure. Sarvam's synchronous API takes about 30 s of audio, so clips are capped at 60 s.
- **Revisit when:** Sarvam's streaming API would let us answer while the user is still speaking.

## Decision 9: Authentication that keeps the kit contract working
- **Context:** The kit's runner sends `user{id, role}` in the body with no token, but a real desk needs login.
- **Options:**
  - (a) Trust the body.
  - (b) Require a token.
  - (c) `AUTH_MODE=contract`: the body is accepted, but a valid JWT (HS256, scrypt-hashed passwords) overrides it. `AUTH_MODE=enforced` requires a token.
- **Chosen because:** (c) passes the scorer and shows a real sign-in in the UI.
- **Trade-off:** In contract mode anyone can claim a role through the API. The demo shares one password across users, and Cloud Run's password store is lost on restart.
- **Revisit when:** It goes beyond the demo. Then: `enforced` mode, per-user passwords and a persistent user store.
