# Screenshots

Save each image in this folder under the file name shown. [README.md](../README.md) shows the first one, and links to the build-moment images below.

## The working product

| File | What it shows |
|---|---|
| `01_product_answer.png` | The chat window, signed in as a claims executive. A payable-amount answer (e.g. claim CL-26-0002263, ₹31,590) with its working steps and the clauses they cite. |
| `02_followup.png` | A follow-up without an id in the same chat ("And how much will it pay once it is approved?" after a status question) answered from the history: ₹19,940. |
| `03_voice.png` | A spoken question: the transcript, the provider label (Sarvam or Gemini) and the answer, with read-aloud on. |
| `04_refusal_and_masking.png` | A customer asking about another customer's claim (declined), and a phone number masked to its last 4 digits. |

## Key moments in the build

| File | What it shows |
|---|---|
| `10_ingest_quarantine.png` | The ingest report: `_archive/README.md` quarantined (4 planted sentences), circular 44 flagged because its embedded OCR (₹1,60,000) disagreed with the page image (₹1,00,000), the SIU PDF restricted, the fax unreadable. |
| `11_score_70_to_107.png` | The scorer going from 70/110 (no model keys) to 93 (first pipeline) to 107 (LangGraph pipeline, Docker image). |
| `12_recall_table.png` | `eval/recall.py` output: recall@1 and recall@5 by source kind, with and without the wording-version filter (recall@5 0.82 → 0.89). |
| `13_bug_fixed.png` | A failure we fixed, e.g. the Docker warm-up crash on Python 3.12 (a field named `date` shadowing the type), or F2 coming back once yes/no values were enforced. |
| `14_cloud_run.png` | The Cloud Run service page and `/health` on the live URL. |

## How to capture them

- **Windows:** press Win + Shift + S to capture a region.
- **The app:** run it with `docker run ... ragnarok:dev`, or open the live URL.
- **Scores and recall:** take them from the terminal after these commands:
  ```
  python tools/score.py --answers answers.jsonl
  python eval/recall.py --misses
  ```
