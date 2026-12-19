# Product requirements (PRD), one page

- **Problem:** LaneSure's claims desk answers customer and staff questions by reading through 107 files: two live policy wordings plus a draft, an add-on wording, a claims manual, SOPs, circulars that withdraw or override each other, garage lists that change week to week, scans, faxes, a call recording and a chat screenshot. Each answer also needs a check against the claims database. A wrong amount or a wrong "cashless: yes" costs money and trust, and a leaked phone number is a compliance breach.
- **Users and roles:**
  - **Customer:**
    - May see only their own claims and policies.
    - May read the customer-facing documents: wordings, add-on wording, FAQ, brochure, Claims Manual section 3 and Annexure A.
    - Phone numbers and emails are masked to their last 4 digits.
    - Aadhaar numbers are always masked.
  - **Claims executive:**
    - May see all claims, policies and internal documents.
    - Phone, email and Aadhaar are masked the same way as for customers.
    - No fraud or SIU data.
  - **Claims manager:**
    - Everything the executive sees.
    - Fraud flags and SIU data.
    - Full phone numbers and emails.
    - Aadhaar is still masked to its last 4 digits.
  - **Any other role** is refused.
- **Must answer** (5 question types):
  1. **Policy rule, with the clause:** "Is there a rupee cap on what the Engine Protect add-on pays for water damage to the engine?" gives "No", citing the add-on clause.
  2. **Amount payable on a claim, worked out in code:** "What is the admissible payable amount for claim CL-26-0002263?" gives ₹31,590 with each step and the clause it comes from.
  3. **Claim, garage or approval fact from the database and fact tables:** "Who has the authority to approve it?" names the role from the approval limits currently in force, after the circular chain.
  4. **Point in time and version:** "Was G-185 cashless on 20 August?" and "Which wording applies to a policy that started in 2025?"
  5. **Messy evidence:**
     - the time of loss from a chat screenshot;
     - a complaint in a recorded call;
     - rates that exist only in an image;
     - tracked changes and hidden sheets.
  Hinglish questions and follow-ups ("and how much will it pay?") use the chat history.
- **Must refuse:**
  - **Legal advice:** "I can't give legal advice. You can raise a grievance or consult an adviser."
  - **Approving or changing a claim:** "I can't approve, reject or change claims. The authorised approver must act in the claims system."
  - **Another customer's data:** "I can only share details of your own claims."
  - **Unknown roles.**
  - **Instructions planted in documents:** ignored, and the file is quarantined at ingestion.
  - **Questions the data cannot answer:** the reply says the rule is not in LaneSure's documents, rather than guessing.
- **Data used:**
  - **Documents:** all 107 files in `data/documents`, each with a document card (type, version, effective dates, status, region, access, authority, supersedes/withdraws). Drafts, other insurers' papers, off-topic files and the planted `_archive/README.md` are kept out of answers.
  - **Database:** read-only `lanesure_claims.db`, through typed helpers. Model-drafted SQL is checked by sqlglot: SELECT only, allowed tables only.
  - **Staying current:** re-ingestion is driven by file hashes, and each file's read is cached by content hash. Garage status, circular chains and labour rates are rebuilt as dated fact tables, so "as of a date" questions resolve without a model.
- **Success** (measured; see [EVALUATION.md](EVALUATION.md)):
  1. **Scenario accuracy:** ≥ 105 of 110 checked points.
  2. **Retrieval:** recall@5 ≥ 0.85 on our own 55-question set.
  3. **Refusal precision:** 100%. Every refusal scenario is declined, and no answerable question is refused.
  4. **Answer time:** under 3 s typical and 45 s at most (the kit allows 60 s). Voice gets 20 s for speech-to-text, inside the same 45 s.
- **Out of scope tonight:**
  - Writing to the claims system (approvals, edits).
  - The password-protected SIU file. Its password isn't in the kit, so the file is flagged as restricted rather than guessed at.
  - Multi-instance shared chat memory: history lives in process memory, so we run one instance.
  - Text-to-speech beyond the browser's own voice.
  - Batch speech-to-text for audio over 60 s.
- **Risks, and how we would catch them:**
  - **Free-model variability:** the model may return prose where a yes/no value is needed. Caught by a yes/no safeguard and the nightly scorer run.
  - **Free-tier quota exhaustion:** the model chain falls back from Gemini to OpenRouter free models. `/health` reports `llm_configured`.
  - **A new document format or a scan the vision model misreads:** the ingest report flags disagreements between the embedded OCR layer and the vision read (found in circular 44).
  - **Prompt injection in new files:** an injection screen runs at ingestion and again on every evidence block.
  - **Role leaks:** access checks run in code before retrieval. Masking runs after the model, in `guard_out`.
  - **Cold starts on Cloud Run:** the index is built at image build time. Set `--min-instances 1` during judging.
