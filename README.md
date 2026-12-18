# [Your project name]

**Built at FDE Academy Hackathon RAGnarök** · FDE Academy Founding Summit, Goa · 18 to 19 December 2026 · Hiring partner: Algoleap

> Before you build, read [hackathon/START_HERE.md](hackathon/START_HERE.md). Then replace every line in square brackets with your own words.

[One sentence: what your assistant does, and for whom.]

| | |
|---|---|
| Live assistant | [https://YOUR-URL/ask, and https://YOUR-URL/docs to try it] |
| Video walkthrough | [link, 8 to 10 minutes, see hackathon/VIDEO.md] |
| Team | [name and GitHub handle for each person] |

## What it does

- [The three things you are proudest of, each with one question it answers well]

## How it works

```mermaid
flowchart LR
    A["Your assistant<br/>POST /ask"]
    C([Customer]) --> A
    E([Claims executive]) --> A
    M([Claims manager]) --> A
    A --> D[("LaneSure documents")]
    A --> B[("Claims database<br/>read-only")]
    A --> L["Free AI model"]
```

[Redraw this diagram to show your own design: how you search the documents, query the database, check who may see what, and work out amounts.]

## Run it on your laptop

```bash
pip install -r app/requirements.txt
cp app/.env.example app/.env        # then paste your keys into app/.env
python app/app.py                   # serves http://localhost:8000/ask
```

[Change these lines if your start command is different. The judges run exactly what is written here.]

## Results

| Test | Result |
|---|---|
| RAGnarök scenarios, from [SCORECARD.md](SCORECARD.md) | [points] of 110 checked, plus voice |
| Your own tests in `eval/` | [result] |

The details are in [EVALUATION.md](EVALUATION.md), the product brief in [PRD.md](PRD.md) and the key decisions in [DECISIONS.md](DECISIONS.md).

## Built with

[Models, libraries, the cloud you deployed on, and the AI coding tools you used.]

---

*LaneSure General Insurance is a fictional company. Every name, number and record in this repository is synthetic.*
