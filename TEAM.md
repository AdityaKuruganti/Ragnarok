# Who built what (team of two)

| Person | GitHub handle | What they built | Key commits |
|---|---|---|---|
| Aditya Kuruganti | [@AdityaKuruganti](https://github.com/AdityaKuruganti) | Architecture and stack choice (Qdrant local hybrid retrieval, LangGraph, rules engine). Ingestion with document cards and the injection quarantine. Rules engine and wording parser. Retrieval and eval harness. Authentication (JWT, roles). Docker and Cloud Run deployment. Sarvam speech-to-text with Gemini fallback. Follow-up chat history. | `505c057` Initial commit · `db0ee3e` deployment changes · `efa398c` user login · `563b45c` Sarvam speech-to-text, chat history, fixes |
| ruthvik129 | [@ruthvik129](https://github.com/ruthvik129) | Web UI (chat window, voice recording with auto-stop, read-aloud). Normalising spoken and loosely typed ids. Resolving "Which claim do you mean?" replies. Keeping password-opened PDFs out of the shipped extract cache. | `af9e185` add ui · `0301ff5` add fixes and normalise |

## How we worked

- We split the work by layer. One of us owned the back end: ingestion, retrieval, rules, pipeline, auth and deployment. The other owned the user-facing layer: the UI, voice, and handling of loosely typed or spoken ids.
- Both of us ran the kit's scorer before each push and kept [SCORECARD.md](SCORECARD.md) current.
- **AI coding tools:** Claude Code. Claude Opus planned and reviewed, and Claude Sonnet agents wrote the code for each component, against tests written first. Every agent change was reviewed for hard-coded scenario answers and leaked keys before it was committed.
