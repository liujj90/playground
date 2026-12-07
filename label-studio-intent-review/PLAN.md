# Label Studio Enterprise — reviewing variable model intents per transcript

Goal: 50 chat transcripts, each with a variable number of model intent outputs
(2–8). Each output has evidence spans. Reviewer judges each intent: right / wrong,
with the full transcript available only if they need more context.

## 1. The constraint that drives the design

Label Studio's labeling interface is **static XML per project**. There is no
"render one verdict block per item in `$intents`". You have three ways to get a
variable count of verdicts:

| Option | How variable count is handled | Cost |
|---|---|---|
| **A. One task per (transcript × intent)** ← recommended | The task count varies, not the UI | Zero engineering; clean stats |
| B. One task per transcript, verdict per highlighted region (`perRegion="true"`) | Verdict is attached to a *region id*, not to an intent | Needs a region→intent join on export; one evidence span per intent only |
| C. `ReactCode` custom component (Enterprise only) | Real React UI, you render N cards | Code; experimental tag (🧪), React.createElement only |

For the 50-transcript pilot, use A. Move to C only if review volume makes the
repeated transcript expensive (see §6).

## 2. Option A: one task per model output

A task = "here is one intent the model produced, here is the evidence it quoted,
is it right?" The transcript is context, not the unit of work.

- 50 transcripts × ~4 intents ≈ **200 tasks**.
- Each task is ~4 KB of duplicated transcript text — irrelevant.
- Every verdict is an independent annotation → Enterprise agreement metrics,
  annotator overlap and per-intent accuracy all work natively.

### 2.1 Showing *where* the intent is: character offsets

You already know the location. Convert it to **character offsets into the exact
transcript string you ship** and put them in `predictions.result`. Label Studio
highlights them in place — that highlight *is* the "jump to it" affordance.

```json
"predictions": [{
  "model_version": "intent-clf-v1.3",
  "score": 0.93,
  "result": [
    { "from_name": "evidence", "to_name": "transcript", "type": "labels",
      "value": { "start": 256, "end": 346,
                 "text": "The box arrived crushed and the screen is cracked ...",
                 "labels": ["Evidence"] } }
  ]
}]
```

Three rules, all of which bite in practice:

1. `from_name` must equal the `name` of a real control tag in the config
   (`<Labels name="evidence">`). If it doesn't, the prediction silently renders
   nothing.
2. Offsets are counted against the **exact string** in `data.transcript` —
   including speaker labels, turn numbers, newlines. Any post-processing
   (whitespace collapse, HTML escaping, `\r\n` → `\n`) shifts every offset.
   Label Studio counts `\r\n` as two characters; normalise to `\n` upstream.
3. Use `predictions`, not `annotations`. `annotations` pre-labels the task, which
   pollutes review/agreement; `predictions` is the pre-annotation path.

Turn numbers are **not** supported as an anchor: `<Text>` cannot deep-link to a
position. So carry the turn number as text next to the span
(`Turn 4 @ chars 256-346`) for humans, and let the offset do the pointing.
If you genuinely need section-level highlighting for long transcripts, swap
`<Text>` for `<Paragraphs>` (one turn per paragraph) + `ParagraphLabels`, whose
results address paragraphs by index — but then evidence is paragraph-granular,
not quote-granular.

### 2.2 Task JSON

```json
{
  "data": {
    "transcript_id": "T-0001",
    "intent_id": "I1",
    "transcript": "[01] Agent (00:00:04): ...\n[02] Customer (00:00:11): ...",
    "intent": "Damaged Item Replacement",
    "confidence": 0.93,
    "rationale": "Customer reports transit damage and asks for a replacement.",
    "evidence_text": "\"The box arrived crushed ...\"",
    "locator": "Turn 4 @ chars 256-346 | Turn 6 @ chars 476-562"
  },
  "predictions": [ ... as above ... ]
}
```

### 2.3 Labeling config

`config_per_intent.xml` — two panes:

- left: intent, confidence, rationale, quoted evidence, locator, then
  `verdict` (single radio, required), `correct_intent` (appears only when
  Incorrect/Partially correct), optional flags, notes;
- right: full transcript with the evidence highlighted, in a scroll container.

Import JSON + config:

```bash
export LS_URL=https://your-ls.example.com
export LS_TOKEN=...
curl -s -X POST "$LS_URL/api/projects" \
  -H "Authorization: Token $LS_TOKEN" -H "Content-Type: application/json" \
  -d @- <<'EOF'
{"title":"Intent validation — 50 transcripts (v1)",
 "label_config":"<View>...</View>",
 "show_collab_predictions": true,
 "maximum_annotations": 1}
EOF
curl -s -X POST "$LS_URL/api/projects/<id>/import" \
  -H "Authorization: Token $LS_TOKEN" -H "Content-Type: application/json" \
  -d @tasks.json
```

Also tick **Settings → Labeling → Show predictions to annotators** (or set
`show_collab_predictions`), otherwise the highlights stay hidden until someone
opens the Predictions panel.

### 2.4 Export + scoring

Annotation result (unchanged by the config's visuals):

```json
[{"id": 1, "from_name": "verdict", "to_name": "transcript", "type": "choices",
  "value": {"choices": ["Correct"]}},
 {"id": 2, "from_name": "correct_intent", "to_name": "transcript",
  "type": "textarea", "value": {"text": ["Refund Request"]}}]
```

Join `result` back to `task.data.intent_id` / `intent` / `confidence` /
`transcript_id`; that gives you accuracy per intent label, verdict confusion,
and a list of model failures with their evidence quotes. (Label Studio's own
project dashboard shows label distribution, not model accuracy — you compute
that one.)

## 3. Option B — one task per transcript, verdict per region (no admin rights)

`config_per_transcript_perRegion.xml` + `tasks_B.json`.

- Task per transcript. Every model output's evidence is pre-annotated with a
  short label `I1…I8` (static labels, one per output slot, colour-coded).
- The legend in the left panel maps `I1` → intent name, confidence and char/turn
  locations, so the reviewer can check the list against what is highlighted.
- The reviewer workflow is click-then-answer: select a highlight, apply its
  `I…` label (this is what creates the annotation region), pick a verdict from
  the `perRegion` Choices. Notes are also `perRegion`.
- Max 8 outputs per transcript unless you add `<Label value="I9"/>` etc. The
  generator refuses more and says so.

Export and the join: each `choices` result carries `region_id`; each `labels`
result in the same annotation carries `value.labels = ["I4"]` and the span. So:

```python
answer = {r["id"]: r["value"]["labels"][0]          # region id -> intent tag
          for r in annotation["result"] if r["type"] == "labels"}
for r in annotation["result"]:
    if r["type"] == "choices":
        intent_tag = answer[r["region_id"]]          # "I4"
        verdict     = r["value"]["choices"][0]
```

Two known costs, both real:
1. An output with two disjoint evidence quotes = two regions = two verdicts.
   Aggregate by intent tag (take the worst, or "Incorrect > Partially > Correct").
2. Verdicts are per region, so "how many outputs did the model get right" needs
   the join above — it is not a single column in the export.

No organization permission needed: this is plain labeling XML in a project you
own.

## 4. Option C — ReactCode, genuinely one screen, N cards

`config_reactcode_one_screen.xml` + `tasks_C.json`. Needs the ReactCode
permission (Organization → Usage & License), so it is the option to use only if
you already have it.

Left pane: transcript, all evidence highlighted, one colour per intent; clicking
a highlight scrolls its card into view. Right pane: one card per output with
intent, confidence, rationale, quoted evidence and four verdict buttons. Each
click calls `addRegion({intent_id, predicted_intent, confidence, verdict,
span_count})`, so the export is one structured region per output — no region
join needed. Reopening a task re-hydrates the buttons from existing regions.

Payload is `data.payload = {transcript_id, transcript, model_version,
intents:[{intent_id, label, confidence, rationale, evidence, spans:[{start,end,turn}]}]}`.

Caveats: beta tag, no JSX, Tailwind only, verify the exported region shape once
on your version.

## 4b. Building both from a DataFrame

`build_from_dataframe.py` takes the frame, resolves quotes to offsets, validates
them, and writes both task files:

```python
import pandas as pd
from build_from_dataframe import to_tasks

df = pd.read_csv("transcripts.csv")   # transcript_id, transcript, output
tasks_b = to_tasks(df, mode="B")      # config_per_transcript_perRegion.xml
tasks_c = to_tasks(df, mode="C")      # config_reactcode_one_screen.xml
```

```bash
python build_from_dataframe.py --csv transcripts.csv --outdir out --mode both
python build_from_dataframe.py --csv transcripts.csv --outdir out --mode B --max-intents 8
```

`output` may be a JSON string, a dict, or a list; evidence items may be a bare
quote, `{"text": "...", "turn": 4}`, or `{"start": 256, "end": 346}`. Quotes are
resolved against the transcript; ambiguous quotes (same sentence twice) raise
unless you pass `turn`. Everything is re-verified before writing: every span must
slice back to its exact text.

## 5. Review operations for the 50-transcript exercise

- Roles: reviewers get the Enterprise **Reviewer** role (annotation + review
  rights); the verdict task needs annotation rights, so plain Reviewer is enough
  with "can annotate" on.
- Distribution: import all tasks unassigned, set **Task reservation / lock
  timeout**, let the queue hand out work; or assign task ranges in Data Manager.
  Sequential sampling is right here — you want coverage, not uncertainty
  sampling.
- Quality: if two reviewers judge the same task, set **Annotations per task
  minimum = 2** and read the choices agreement in the dashboard. Keep overlap at
  10–20 % (20–40 tasks) for the pilot, not everything.
- Review stream: enable Require review only if a second human must accept the
  verdict — for a single-judgment exercise that is double work.
- Comments: tell reviewers to use in-task comments when "Cannot tell" is chosen;
  that text is your evidence that the labeling spec, not the model, failed.

## 6. When to switch from A to C

A costs the reviewer a repeated transcript read. With ~12-turn transcripts and
highlighted spans that is ~15–25 s per task, so 200 tasks ≈ 1–1.5 reviewer-hours.
Switch to C when: transcripts are long (40+ turns), intents per transcript are
consistently > 6, or you want the reviewer to see all intents at once to catch
duplicates/over-calling.

## 7. Checklist before importing

- [ ] Transcript text has `\n` only (no `\r\n`), UTF-8, no HTML.
- [ ] Every evidence quote found verbatim; quotes unique in the transcript
      (otherwise offsets are ambiguous — `build_tasks.py` raises).
- [ ] All spans `end <= len(transcript)`; predictions reference `evidence` and
      `transcript` names that exist in the config.
- [ ] `transcript_id` + `intent_id` present on every task (the only join keys).
- [ ] Predictions visible to annotators; `maximum_annotations` set per overlap plan.
- [ ] Two tasks imported and eyeballed in the UI before the full 200.

## Files

- `build_from_dataframe.py` — **main entry point**: DataFrame → `tasks_B.json` + `tasks_C.json`, offsets resolved and verified
- `config_per_transcript_perRegion.xml` — option B interface (verdict per region, no admin rights)
- `config_reactcode_one_screen.xml` — option C interface (ReactCode, N cards)
- `out/tasks_B.json`, `out/tasks_C.json` — generated from `sample_input.csv`
- `sample_input.csv` — example DataFrame input (2 transcripts, 9 outputs)
- `config_per_intent.xml`, `tasks_sample.json`, `build_tasks.py` — the earlier per-output design (option A), kept for reference
