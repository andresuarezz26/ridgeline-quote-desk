# Ridgeline Quote Desk

Turns incoming RFQs into draft quote lines matched to Ridgeline part numbers, for a quote specialist to review. It never sets prices and never sends anything to a customer.

## Repository

https://github.com/andresuarezz26/ridgeline-quote-desk

## How to Run

Python 3.9 or newer.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env                  # then add your ANTHROPIC_API_KEY
.venv/bin/python run_pipeline.py      # all RFQs in data/rfqs -> outputs/
.venv/bin/python evaluate.py          # scores outputs/ -> evaluation/results.json
```

## Approach

1. **Read.** One small reader per format turns email, PDF or Excel into text (`quote_desk/readers.py`). The photo is a stub: the whole RFQ goes to review.
2. **Extract.** Claude copies each requested item into a strict Pydantic schema (`quote_desk/extract.py`). It never sees the catalog and has no field for a price or a Ridgeline match. A new layout needs no new rules, which is where the earlier RPA bot failed.
3. **Check.** Code confirms that quantities and part numbers appear in the RFQ. A value that doesn't is removed and flagged.
4. **Match, in code** (`quote_desk/match.py`). Ridgeline part number first, then the cross-reference sheet, then the description. Sizes, grades, materials and shapes must agree, or the product is ruled out.
5. **Draft.** Every line gets a confidence score and flags. Missing quantities, unclear units, replaced parts and changes inside an email chain always go to a person.

**The decision that matters most:** a confident wrong match costs more than an extra review, so when in doubt the system flags instead of guessing.

**Why no RAG:** with 200 products, exact lookups and a spec check are simpler and easier to explain. At 40,000 products, search would propose candidates and the same spec checks would still decide.

**Model provider and region:** Anthropic Claude API, model `claude-sonnet-5-6`, with `inference_geo: "us"` on every request, so inference runs only in the US. The API response confirms the region, and the pipeline prints it.

## Evaluation

`evaluate.py` compares `outputs/` with the three answer keys (19 labeled lines). It is the only file that reads them.

| Metric | How it is computed | Result |
|---|---|---|
| Extraction accuracy | Lines with quantity and unit both right / labeled lines plus invented lines | 19/19 |
| Match precision | Right parts / parts suggested | 17/17 |
| Match recall | Right parts / parts expected | 17/17 |
| Silent errors | Wrong lines not marked for review | 0 |
| Review rate | Lines sent to a person | 5/19 |

**Threshold: 0.8.** The labeled lines contain no errors at any threshold, so they can't settle it alone. As a stress test, I removed the right product from the catalog for 15 lines. The matcher correctly found nothing for 14 and made one wrong match, at 0.5. So 0.5 is unsafe, and 0.8 leaves a margin. It sends 5 of 19 lines to review instead of 3 at 0.6. At 0.95 it would be 14.

**Limits:** 19 lines is a small sample, so these scores are a good sign, not proof. Confidence comes from rules, not from a measured probability.

**Growing the evaluation set:**
- Pair past RFQs with the quotes that were sent, and have a specialist check a sample, because old quotes contain mistakes too.
- Sample every format and customer type, with extra weight on hard cases.
- Add reviewer corrections every week.
- Keep a test set that is never used for tuning, and recompute the threshold on it.

## Production

```mermaid
flowchart TB
    subgraph I[1. Intake]
        direction LR
        C([Customer]) -->|sends email| M[Quote inbox] --> ER[Email reader: saves the original]
    end
    subgraph A[2. ASYNCHRONOUS QUEUE]
        direction LR
        QU[[Job queue: one job per RFQ]] -->|still failing after 3 tries| DLQ[[Failed jobs]]
    end
    subgraph P[3. Quote pipeline: workers]
        direction LR
        P1[Read the file] --> P2[Extract with Claude, US only] --> P3[Match parts and score]
    end
    subgraph R[4. Review and quote]
        direction LR
        DB[(Draft store)] --> UI[Review screen] --> S([Quote specialist approves]) --> QS[Existing quoting system: price and stock] --> OUT([Specialist sends the quote])
    end
    subgraph B[5. Learn and watch]
        direction LR
        L[(Corrections: cross-reference and test set)]
        MO[Monitoring and alerts]
    end
    I ==>|add a job and move on| A
    A ==>|a free worker takes the next job| P
    P -->|draft| R
    A -->|failed jobs: whole RFQ to a person| R
    R -->|corrections and metrics| B
    B -.->|tested improvements| P

    classDef built fill:#d3f9d8,stroke:#2b8a3e,color:#000
    classDef proposed fill:#fff3bf,stroke:#e67700,color:#000
    classDef existing fill:#e9ecef,stroke:#495057,color:#000
    class P1,P2,P3 built
    class ER,DB,UI,L,MO proposed
    classDef queue fill:#ffd8a8,stroke:#d9480f,stroke-width:4px,color:#000
    class QU,DLQ queue
    class M,QS,C,S,OUT existing
```

Green is built in this repository, yellow and orange are proposed for production, and grey already exists at Ridgeline. RFQs already arrive by email. Another channel, such as a portal or an upload, would only replace the email reader. The cross-reference sheet and a first test set exist today; feeding corrections into them is the proposed part.

**When extraction fails or a new format appears**
- The RFQ is never lost: it reaches the specialist as "entire RFQ, needs review" with the reason and the original file.
- The queue makes intake asynchronous: the email reader saves the original, adds a job and moves on. A busy Monday or an outage only delays drafts, and more workers clear the backlog. A job that still fails after three tries goes to the specialist.
- API errors are retried first. An answer that is cut off or breaks the schema is rejected.
- A new layout uses the same prompt. A new file type needs one new reader.

**What to monitor, and what triggers an alert** (starting values, to tune with real traffic)
- Silent errors: a specialist samples lines that looked ready. Any wrong part alerts the team.
- Review rate per customer and format: alert if it rises 15 points above its four-week average, which often means a format changed.
- Failed extractions: alert above 2% of RFQs in a day.
- Queue age: alert if an RFQ waits more than 15 minutes for a draft.
- Region: alert if any response reports an inference region other than `us`.

**Rough cost and latency per RFQ**
- Measured on the five RFQs that use the model: about 2,200 input and 800 output tokens, and 4 to 7 seconds.
- At Sonnet 5.6 prices ($2 and $10 per million tokens, plus 10% for US-only inference), that is about $0.014 per RFQ, or $5 to $6 a week for 400 RFQs. Hosting and photos are not included.

**How corrections improve the system**
- A corrected competitor part number becomes a proposed cross-reference row, with a date and an owner, and a person approves it.
- Every correction becomes a labeled example in the evaluation set.
- A prompt, rule or model change ships only if the evaluation shows no new silent errors.

**With two more weeks**
- Read photos and scans with a vision model, using the same schema.
- Build the review screen with the original RFQ next to the draft.
- Label 200 to 300 past lines and set the threshold again.
- Add candidate search for the full 40,000-product catalog.
- Clean the cross-reference sheet: conflicts, warnings and old rows.
- Look up order history for "same as last order".
