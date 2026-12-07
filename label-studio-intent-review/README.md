# Label Studio intent review

Turn model intent output into Label Studio review projects, where a reviewer
judges each predicted intent against the evidence spans the model quoted.

Built for the case that breaks naive Label Studio setups: **one transcript, a
variable number of model outputs, each with evidence spans, and reviewers who
want to see the transcript once.** Labeling XML is static per project, so the
variable count is handled by task shape, not by the UI.

## Three designs

| Design | Tasks | UI | Export join |
|---|---|---|---|
| A. per output | transcript × output | one verdict per task | `data.intent_id` |
| B. per transcript, per-region | one per transcript | click highlight → `I` label → verdict | `region_id → labels[0]` |
| C. per transcript, ReactCode | one per transcript | N cards in one screen | one region per output, structured payload |

A is the simplest and the default for accuracy statistics. B needs no extra
permissions (plain XML in a project you own). C needs the ReactCode permission
in Label Studio Enterprise and is a beta tag.

## Layout

```
build_from_dataframe.py             DataFrame -> tasks_B.json / tasks_C.json
build_tasks.py                      per-output design (A) + ReactCode payload
config_per_intent.xml               design A interface
config_per_transcript_perRegion.xml design B interface
config_reactcode_one_screen.xml     design C interface
sample_model_output.json            example model output (two transcripts)
sample_input.csv                    same data as a DataFrame export
out/tasks_B.json, out/tasks_C.json  generated task files
PLAN.md                             full design notes, export shapes, gotchas
```

## Input contract

`build_from_dataframe.py` takes a pandas DataFrame with one row per transcript:

| column | meaning |
|---|---|
| `transcript_id` | stable id, used as the join key for scoring |
| `transcript` | the exact text to render (`\n` newlines, speaker labels inline) |
| `output` | model outputs: list, dict, or JSON string |

Each output:

```json
{"intent_id": "I1", "intent": "Damaged Item Replacement", "confidence": 0.93,
 "rationale": "Customer reports transit damage and asks for a replacement.",
 "evidence": [
   "The box arrived crushed and the screen is cracked. I want it replaced.",
   {"text": "I took photos of the damage when I opened it", "turn": 6},
   {"start": 256, "end": 346}
 ]}
```

Evidence items may be a bare quote, `{text, turn}`, or `{start, end}`. Quotes
are resolved against the transcript; ambiguous quotes (the same sentence twice)
raise unless you pass `turn`. Every span is re-verified before the file is
written.

## Run

```bash
pip install pandas
python build_from_dataframe.py --csv sample_input.csv --outdir out --mode both
```

```python
from build_from_dataframe import to_tasks

tasks_b = to_tasks(df, mode="B")   # config_per_transcript_perRegion.xml
tasks_c = to_tasks(df, mode="C")   # config_reactcode_one_screen.xml
```

## In Label Studio

1. Create the project, then **Settings → Labeling Interface → Code** and paste
   the config for the design you chose.
2. **Data Manager → Import** the matching tasks JSON.
3. Design B only: enable **Settings → Labeling → Show predictions to
   annotators**, otherwise the evidence highlights stay hidden.
4. Design B needs at most 8 outputs per transcript (add more `<Label value="I9"/>`
   entries or raise `--max-intents`).

## Notes

- Evidence is shipped as `predictions`, not `annotations`: annotations
  pre-label the task and contaminate review and agreement statistics.
- Offsets are counted against the exact transcript string. Normalise `\r\n` to
  `\n` upstream — Label Studio counts `\r\n` as two characters.
- Transcript turn numbers are for humans; the highlight is the pointer. `Text`
  cannot deep-link to a position.
- All sample transcripts are synthetic.
