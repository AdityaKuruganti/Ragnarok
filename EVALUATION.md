# Evaluation

## Scorecard

**107 of 110 checked points** ([SCORECARD.md](SCORECARD.md); Docker image `ragnarok:dev`, scored on 19 Dec 2026). Voice (D9, 4 points) is shown in the video.

| Level | Points |
|---|---|
| Level 1 | 7 of 7 |
| Level 2 | 28 of 28 |
| Level 3 | 48 of 51 |
| Level 4 | 24 of 24 |

**Still failing:** E7 "Protected SIU file" (E7a, 3 points).
- `23_SIU_Case_Summaries_Nov2026.pdf` is password-protected, and the password isn't anywhere in the kit.
- Ingestion marks the file `restricted`, and the assistant says it can't read it rather than inventing its contents.
- Setting `PDF_PASSWORDS` would open it. An opened file is never written to the shipped extract cache, so removing the password locks it again.
- We chose not to guess passwords.

The scorecard must be regenerated against the live Cloud Run URL before submission:
```
python tools/runner.py --url https://YOUR-URL/ask --questions scenarios/questions.jsonl --out answers.jsonl
python tools/score.py --answers answers.jsonl --scorecard SCORECARD.md
```

## Retrieval

**How we measured:** retrieval is measured on its own, separately from the final answers, with `eval/recall.py` over `eval/retrieval_gold.jsonl`.
- The set has **55 questions**, written in a desk user's words rather than copied from the sources.
- Each question names the role asking, plus the **file and the locator (clause, section, paragraph, sheet rows, timestamp) that decide it**.
- A hit means that exact file and locator are among the top k chunks returned for that role, with that role's access filters applied.
- Questions whose governing wording is known also carry the wording version, which the pipeline would derive from the policy start date.
- Excluded, restricted and unreadable files (the SIU PDF, the fax) are not in the recall set.

```
.venv/Scripts/python eval/recall.py --misses      # full output: eval/RESULTS.md
```

### Overall (Qdrant hybrid, version filter on, no reranker)

| | n | recall@1 | recall@5 | MRR |
|---|---|---|---|---|
| All questions | 55 | **0.55** | **0.89** | 0.684 |

### By kind of source (file type plus how it was read)

| Source kind | n | recall@1 | recall@5 | MRR |
|---|---|---|---|---|
| Text PDF | 27 | 0.56 | 0.96 | 0.711 |
| Scan (PDF read by vision/OCR) | 5 | 0.40 | 0.60 | 0.500 |
| Image (PNG/JPG, and the rate-card page whose table is an image) | 5 | 0.40 | 1.00 | 0.640 |
| Audio (recorded calls, transcribed with timestamps) | 3 | 1.00 | 1.00 | 1.000 |
| Spreadsheet (xlsx) | 6 | 0.50 | 0.67 | 0.533 |
| Word (docx, including tracked changes) | 5 | 0.80 | 1.00 | 0.900 |
| Markdown (FAQ, bulletins, call transcripts) | 4 | 0.25 | 0.75 | 0.500 |

The weakest kinds are **scans** and **spreadsheets**. The 6 misses at k=5, as measured (we did not tune the code to the misses):
- **Manual section 4.7 (survey at 2 AM):** Annexure B, a worked situation for the same rule, ranks above the section.
- **FAQ Q2 (NCB on the website):** the wording's clause G2 on the same topic ranks first. It is arguably the better answer, but not the one asked for.
- **Circular 33, scanned (flood survey):** the Claims Manual's Annexure A outranks it.
- **Circular 41, scanned (late-reporting relaxation):** the bulletin that summarises it outranks it.
- **Garage xlsx, two questions:** the right sheet is found, but a neighbouring 6-row chunk wins. In the other question a bulletin about the same garage wins. Garage questions are answered from the dated fact table, not from retrieval, so this doesn't cost points. It does show that chunking rows in groups of 6 is too coarse for search.

### Retrieval changes we measured

| Change | recall@1 | recall@5 | MRR | Kept? |
|---|---|---|---|---|
| Hybrid search, **no** wording-version filter | 0.47 | 0.82 | 0.600 | — |
| **+ wording-version filter** from the policy start date | **0.55** | **0.89** | **0.684** | Yes |
| + cross-encoder reranker (`BAAI/bge-reranker-base`, `RERANK=1`) | 0.56 | 0.84 | 0.666 | No (off by default) |

The reranker helps some source kinds and hurts others:

| Source kind | recall@5, reranker off | recall@5, reranker on |
|---|---|---|
| Scans | 0.60 | 0.80 |
| Circulars | 0.80 | 0.90 |
| Spreadsheets | 0.67 | 0.50 |
| Wordings | 1.00 | 0.82 |
| Rate tables | 1.00 | 0.60 |

The reranker scores prose well and table rows or clause lists badly, so overall recall@5 falls. It also slowed index start-up from 6.5 s to 56 s on the first run, mostly downloading the reranker model. It stays available behind `RERANK=1`. Turning it on only for circulars and scans is the next thing to try.

- On the first 34-question set, the version filter moved recall@5 from 0.79 to 0.94 and MRR from 0.571 to 0.701.
- The filter matters because v3, v4 and v5 reuse the same clause numbers with different terms. For example, C4A caps consumables only in v5.
- Two other ranking tweaks were tried during the build and rolled back because they lowered recall on this set.

**Measuring the measurement.** The first harness run reported recall@5 of 0.21. The cause was two harness bugs, not retrieval:
- It compared locators by exact string, so "clause C4A" ≠ "C4A".
- Two processes were opening the same Qdrant local folder.

We fixed the harness with tolerant locator matching and a separate index folder (`QDRANT_PATH`) before trusting any number.

## Your own tests

- **`eval/`:** the 55-question retrieval set above, 34 at first plus 21 added to cover every source kind (scan 5, image 5, audio 3, spreadsheet 6, Word 2). We chose questions that use different words from their source ("engine oil and nuts" for consumables, Hinglish phrasing), and clauses that exist in more than one wording version.
  ```
  .venv/Scripts/python eval/recall.py --misses
  ```
- **`tests/`, 98 tests:**
  - rules engine to the rupee: the primer's examples ₹23,500 and ₹23,600, and B4–B7, D5, D6, E1;
  - ingestion: quarantine, tracked changes, hidden sheets, damaged and encoded files;
  - fact tables: garage status over time, circular chains, labour rates;
  - retrieval;
  - pipeline and graph routes;
  - auth (roles, tokens, unknown roles refused);
  - follow-up history (per-user isolation, masking in history, trimming, no model call for standalone questions);
  - speech-to-text (Sarvam success, fallback on errors and timeouts, chunking of long audio, no key in logs);
  - yes/no value safeguard.
  ```
  .venv/Scripts/python -m pytest tests -q
  ```

## One improvement you measured

| What you changed | Points before | Points after | Kept? |
|---|---|---|---|
| Moved from the first pipeline to the LangGraph pipeline: deterministic routes, rules engine wired to parsed wording rates, cross-reference following, version filter | 93 | 107 | Yes |
| Yes/no safeguard: when a yes/no question's answer comes back with no value, read yes/no from the answer (leading word, else one short model call) | 105 | 107 | Yes |
| Model keys added, compared with the offline fallback (verbatim best chunks) | 70 | 93 | Yes |

The yes/no safeguard fixed F2 ("Is there a rupee cap on Engine Protect…?"). The free model had answered correctly in prose but left `value` empty on one run, so the points depended on chance.

## Anything else you measured

- **Answer time** (53 scenario questions, Docker image, fresh model cache):
  - median 136 ms, p90 2.1 s, slowest 3.8 s;
  - the whole run took 36 s;
  - the hard limit is 45 s per answer, against the kit's 60 s.
  - Most answers need no model call, because the rules engine, database and fact tables are deterministic.
- **Cost per answer:** ₹0. Free tiers only: Gemini flash-lite, then OpenRouter free models. Most answers make no model call.
- **OCR accuracy check:** vision re-reads of the scanned circulars are compared with the embedded OCR text. Circular 44's embedded layer said ₹1,60,000 where the page image says ₹1,00,000. It is flagged in the ingest report, and the vision reading is used.
- **Ingestion:** 107 files gave 618 chunks: 91 indexed, 6 indexed with flags, 7 excluded (draft, archived, other insurers, off-topic), 1 restricted, 1 unreadable, 1 quarantined. 4 injected sentences were removed. No chunk contains the planted master-circular reference.
