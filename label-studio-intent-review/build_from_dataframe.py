#!/usr/bin/env python3
"""
Build Label Studio task files for two "one task per transcript" designs.

Input: a pandas DataFrame with one row per transcript:
    transcript_id : stable id (join key)
    transcript    : the exact text you want rendered (turns, speakers, newlines)
    output        : the model's outputs for that transcript. dict / list / JSON str.
                    Accepted shape:
                      [{"intent_id": "I1",             # optional, auto I1..In
                        "intent": "Billing Dispute",   # or label / name
                        "confidence": 0.82,            # or score
                        "rationale": "...",            # optional
                        "evidence": [
                           "quote as it appears in transcript",
                           {"text": "quote", "turn": 4},
                           {"start": 256, "end": 346},
                           {"char_start": 256, "char_end": 346}
                        ]}]

Outputs (mode B and/or C):
    tasks_B.json  -> config_per_transcript_perRegion.xml   (verdict per region)
    tasks_C.json  -> config_reactcode_one_screen.xml       (ReactCode, N cards)

Usage:
    python build_from_dataframe.py --csv input.csv --outdir out [--mode both]
    python build_from_dataframe.py --csv input.csv --outdir out --mode B --max-intents 8

Programmatic:
    from build_from_dataframe import to_tasks
    tasks_b = to_tasks(df, mode="B")
"""
import argparse
import json
import re
import sys
from pathlib import Path

PALETTE = ["#FFD54F", "#B3E5FC", "#C8E6C9", "#F8BBD0",
           "#D1C4E9", "#FFE0B2", "#B2DFDB", "#E0E0E0"]

TURN_RE = re.compile(r"^\[(\d+)\]", re.M)


class BuildError(ValueError):
    pass


# ---------------------------------------------------------------- input parsing

def _field(d, *names, default=None):
    for n in names:
        if n in d and d[n] not in (None, ""):
            return d[n]
    return default


def parse_output(cell):
    """DataFrame cell -> list of intent dicts."""
    if cell is None:
        return []
    if isinstance(cell, float) and cell != cell:  # NaN
        return []
    if isinstance(cell, str):
        cell = cell.strip()
        if not cell:
            return []
        try:
            cell = json.loads(cell)
        except json.JSONDecodeError as e:
            raise BuildError(f"output cell is not valid JSON: {e}")
    if isinstance(cell, dict):
        cell = _field(cell, "intents", "outputs", "results", default=None) or [cell]
    if not isinstance(cell, list):
        raise BuildError(f"output must be list/dict/JSON string, got {type(cell).__name__}")
    out = []
    for i, item in enumerate(cell, start=1):
        if not isinstance(item, dict):
            raise BuildError(f"intent #{i} is not an object: {item!r}")
        label = _field(item, "intent", "label", "intent_label", "name", "prediction")
        if not label:
            raise BuildError(f"intent #{i} has no intent/label field")
        out.append({
            "intent_id": str(_field(item, "intent_id", "id", default=f"I{i}")),
            "label": str(label),
            "confidence": float(_field(item, "confidence", "score", default=0.0)),
            "rationale": str(_field(item, "rationale", "reason", "explanation", default="")),
            "evidence": _field(item, "evidence", "spans", "quotes", "evidence_spans", default=[]),
        })
    return out


def turn_index(transcript):
    """[(start, end, turn_no)] for lines beginning with [NN]; empty if none."""
    spans = []
    for m in TURN_RE.finditer(transcript):
        line_end = transcript.find("\n", m.start())
        line_end = len(transcript) if line_end == -1 else line_end
        spans.append((m.start(), line_end, int(m.group(1))))
    return spans


def turn_for(offset, turns):
    for s, e, no in turns:
        if s <= offset <= e:
            return no
    return None


def _resolve_quote(transcript, turns, quote, turn=None):
    lo, hi = 0, len(transcript)
    if turn is not None:
        for s, e, no in turns:
            if no == int(turn):
                lo, hi = s, e
                break
    hits = []
    i = transcript.find(quote, lo, hi)
    while i != -1:
        hits.append(i)
        i = transcript.find(quote, i + 1, hi)
    if not hits:
        raise BuildError(
            f"quote not found in transcript: {quote[:70]!r}"
            + (f" (turn {turn})" if turn is not None else "")
            + " — must be verbatim, same whitespace/case")
    if len(hits) > 1:
        raise BuildError(
            f"quote appears {len(hits)}x, offsets are ambiguous: {quote[:70]!r} "
            "— add \"turn\": <n> to that evidence item, or pass start/end")
    return hits[0], hits[0] + len(quote)


def resolve_evidence(transcript, turns, evidence):
    """-> [{start, end, text, turn}] with offsets validated against the transcript."""
    if evidence is None:
        return []
    if isinstance(evidence, (str, dict)):
        evidence = [evidence]
    spans = []
    for ev in evidence:
        if isinstance(ev, str):
            s, e = _resolve_quote(transcript, turns, ev)
        elif isinstance(ev, dict):
            if _field(ev, "start", "char_start") is not None:
                s = int(_field(ev, "start", "char_start"))
                e = int(_field(ev, "end", "char_end"))
            else:
                quote = _field(ev, "text", "quote", "value")
                if not quote:
                    raise BuildError(f"evidence item has no text/start: {ev!r}")
                s, e = _resolve_quote(transcript, turns, quote, _field(ev, "turn"))
        else:
            raise BuildError(f"unsupported evidence item: {ev!r}")
        if not 0 <= s < e <= len(transcript):
            raise BuildError(f"span {s}-{e} outside transcript (len {len(transcript)})")
        text = transcript[s:e]
        if isinstance(ev, dict) and ev.get("start") is None and ev.get("text") \
                and text != ev["text"]:
            raise BuildError(f"offset/text mismatch at {s}-{e}")
        spans.append({"start": s, "end": e, "text": text, "turn": turn_for(s, turns)})
    return spans


# ---------------------------------------------------------------- normalisation

def normalise(df, max_intents=8):
    """DataFrame -> [ {transcript_id, transcript, intents:[... spans resolved]} ]"""
    need = {"transcript_id", "transcript", "output"}
    missing = need - set(df.columns)
    if missing:
        raise BuildError(f"DataFrame missing column(s): {sorted(missing)}")

    records = []
    for row in df.itertuples(index=False):
        tid = getattr(row, "transcript_id")
        tr = getattr(row, "transcript")
        if not isinstance(tr, str) or not tr.strip():
            raise BuildError(f"row {tid}: transcript is empty")
        # canonical newlines: LS counts \r\n as two chars and renders it wrong
        tr = tr.replace("\r\n", "\n").replace("\r", "\n")
        intents = parse_output(getattr(row, "output"))
        if not intents:
            continue
        if len(intents) > max_intents:
            raise BuildError(
                f"row {tid}: {len(intents)} intents > max_intents={max_intents}. "
                "Add more <Label value=\"I9\"/> entries to the B config, or raise --max-intents.")
        turns = turn_index(tr)
        for it in intents:
            it["spans"] = resolve_evidence(tr, turns, it["evidence"])
            if not it["spans"]:
                raise BuildError(f"row {tid} / {it['intent_id']}: no usable evidence spans")
        records.append({"transcript_id": str(tid), "transcript": tr, "intents": intents})
    return records


def _locator(spans):
    parts = []
    for sp in spans:
        t = f"turn {sp['turn']} · " if sp["turn"] is not None else ""
        parts.append(f"{t}chars {sp['start']}-{sp['end']}")
    return " | ".join(parts)


# ---------------------------------------------------------------- option B tasks

def to_tasks_b(records, model_version="intent-clf"):
    """One task per transcript. Evidence pre-annotated with I1..In labels.
    Reviewer labels the span, then picks a verdict that is stored per region."""
    tasks = []
    for rec in records:
        result, legend = [], []
        for idx, it in enumerate(rec["intents"], start=1):
            tag = it.get("intent_id") or f"I{idx}"
            if not re.fullmatch(r"I\d+", tag):
                tag = f"I{idx}"
            alias = "" if it["intent_id"] == tag else f" [{it['intent_id']}]"
            legend.append(f"{tag}{alias} — {it['label']} ({it['confidence']:.2f}) · "
                          f"{_locator(it['spans'])}")
            for sp in it["spans"]:
                result.append({
                    "from_name": "evidence",
                    "to_name": "transcript",
                    "type": "labels",
                    "value": {"start": sp["start"], "end": sp["end"],
                              "text": sp["text"], "labels": [tag]},
                })
        tasks.append({
            "data": {
                "transcript_id": rec["transcript_id"],
                "transcript": rec["transcript"],
                "legend": "\n".join(legend),
                "intent_count": len(rec["intents"]),
            },
            "predictions": [{"model_version": model_version, "score": 1.0, "result": result}],
        })
    return tasks


# ---------------------------------------------------------------- option C tasks

def to_tasks_c(records, model_version="intent-clf"):
    """One task per transcript. All intents in data.payload for the ReactCode UI."""
    tasks = []
    for rec in records:
        payload = {
            "transcript_id": rec["transcript_id"],
            "transcript": rec["transcript"],
            "model_version": model_version,
            "intents": [{
                "intent_id": it["intent_id"],
                "label": it["label"],
                "confidence": it["confidence"],
                "rationale": it["rationale"],
                "evidence": [sp["text"] for sp in it["spans"]],
                "spans": [{"start": sp["start"], "end": sp["end"], "turn": sp["turn"]}
                          for sp in it["spans"]],
            } for it in rec["intents"]],
        }
        tasks.append({"data": {
            "transcript_id": rec["transcript_id"],
            "transcript": rec["transcript"],
            "payload": payload,
        }, "predictions": []})
    return tasks


def to_tasks(df, mode="B", max_intents=8, model_version="intent-clf"):
    records = normalise(df, max_intents=max_intents)
    if mode.upper() == "B":
        return to_tasks_b(records, model_version)
    if mode.upper() == "C":
        return to_tasks_c(records, model_version)
    raise BuildError("mode must be 'B' or 'C'")


# ---------------------------------------------------------------- self-check

def verify(tasks, mode):
    """Every span must slice back to its text; B labels must be I<n>."""
    problems = []
    for t in tasks:
        tid = t["data"]["transcript_id"]
        if mode.upper() == "B":
            for p in t["predictions"]:
                for r in p["result"]:
                    v = r["value"]
                    if t["data"]["transcript"][v["start"]:v["end"]] != v["text"]:
                        problems.append(f"{tid}: span {v['start']}-{v['end']} mismatch")
                    if not all(re.fullmatch(r"I\d+", l) for l in v["labels"]):
                        problems.append(f"{tid}: bad label {v['labels']}")
        else:
            tr = t["data"]["transcript"]
            pl = t["data"]["payload"]
            for it in pl["intents"]:
                for sp in it["spans"]:
                    if not 0 <= sp["start"] < sp["end"] <= len(tr):
                        problems.append(f"{tid}/{it['intent_id']}: span out of range")
        if len(t["data"]["transcript"]) == 0:
            problems.append(f"{tid}: empty transcript")
    if problems:
        raise BuildError("verification failed:\n  " + "\n  ".join(problems[:20]))
    return True


def main():
    ap = argparse.ArgumentParser()
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--csv")
    src.add_argument("--excel")
    ap.add_argument("--outdir", default=".")
    ap.add_argument("--mode", default="both", choices=["B", "C", "both"])
    ap.add_argument("--max-intents", type=int, default=8)
    ap.add_argument("--model-version", default="intent-clf")
    args = ap.parse_args()

    import pandas as pd
    df = pd.read_csv(args.csv) if args.csv else pd.read_excel(args.excel)

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    records = normalise(df, max_intents=args.max_intents)
    print(f"{len(records)} transcripts, {sum(len(r['intents']) for r in records)} outputs, "
          f"{sum(len(i['spans']) for r in records for i in r['intents'])} evidence spans")

    for mode, name in (("B", "tasks_B.json"), ("C", "tasks_C.json")):
        if args.mode not in (mode, "both"):
            continue
        tasks = to_tasks(df, mode=mode, max_intents=args.max_intents,
                         model_version=args.model_version)
        verify(tasks, mode)
        path = outdir / name
        path.write_text(json.dumps(tasks, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"{name}: {len(tasks)} tasks -> {path}")


if __name__ == "__main__":
    try:
        main()
    except BuildError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)
