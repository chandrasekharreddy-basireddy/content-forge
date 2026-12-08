# The evaluation set

Eleven documents, each with a reference summary in `references/`. The harness
compares a generated summary with the reference using ROUGE-L, and asks an LLM
judge to score faithfulness.

| Files | What they are | Licence |
|---|---|---|
| `01`-`03` | Short synthetic documents, written for this project | none needed, original text |
| `04`-`11` | Eight Wikipedia articles, trimmed to about 1,300 words | CC BY-SA 4.0 |

The eight real documents were retrieved on 19 November 2026. Source URLs and
licences are recorded per file in `manifest.json` and in the header of each
document. CC BY-SA 4.0 means the attribution header and the licence must stay
with the text if it is redistributed; it does not restrict sending the text to
an API.

## About the reference summaries

The references are drafts written while building the harness, mostly from the
lead sections of each document. Two consequences:

1. They are a comparison point, not a gold standard. A reference written by a
   model measures agreement between models more than it measures quality.
2. A reference written from the first few paragraphs can miss the point the
   article is making further down.

That is why the report treats the ROUGE-L score as "how close to the expected
shape" rather than "how good the summary is", and why the judge score is
reported separately.

## Running it

```bash
python evals/run_eval.py --limit 3     # a quick check on three documents
python evals/run_eval.py               # the full set
python evals/run_eval.py --fake        # the harness itself, no API key
```

Results are written to `evals/results.csv`, which is gitignored: it is a
measurement, not source.

## Adding a document

Drop a `.txt` in `testset/` and a summary with the same file name in
`references/`. The harness pairs them by name and skips any document without a
reference, so a half-finished set still runs.
