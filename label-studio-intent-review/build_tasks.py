#!/usr/bin/env python3
"""
Turn model intent output (with evidence quotes) into Label Studio import JSON.

Design: ONE Label Studio task per (transcript x model intent).
- full transcript is the task text
- the model's evidence quotes are converted to character offsets and shipped
  as a pre-annotation (predictions), so they are highlighted in place
- the reviewer only answers "is this intent right?" (Choices) + optional note

Usage:
    python3 build_tasks.py sample_model_output.json > tasks.json
"""
import json
import sys


def render_transcript(turns):
    """Canonical transcript string. Offsets are computed against THIS string,
    so it must be byte-identical to what you put in data.transcript."""
    lines = []
    for t in turns:
        lines.append("[{turn:02d}] {speaker} ({ts}): {text}".format(**t))
    return "\n".join(lines)


def locate(transcript, turns, quote):
    """Return (start, end, turn_no) for the quote inside the transcript."""
    start = transcript.find(quote)
    if start < 0:
        raise ValueError(f"evidence quote not found verbatim: {quote[:60]!r}")
    if transcript.find(quote, start + 1) >= 0:
        raise ValueError(f"evidence quote is ambiguous (appears >1x): {quote[:60]!r}")
    end = start + len(quote)
    # which turn does it fall in?
    turn_no = None
    cursor = 0
    for t in turns:
        line = "[{turn:02d}] {speaker} ({ts}): {text}".format(**t)
        if cursor <= start < cursor + len(line):
            turn_no = t["turn"]
            break
        cursor += len(line) + 1  # + newline
    return start, end, turn_no


def build(source):
    transcript = render_transcript(source["turns"])
    tasks = []
    for it in source["intents"]:
        spans = []
        for q in it["evidence"]:
            s, e, turn_no = locate(transcript, source["turns"], q)
            spans.append({"start": s, "end": e, "text": q, "turn": turn_no})

        span_desc = " | ".join(
            f"Turn {sp['turn']} @ chars {sp['start']}-{sp['end']}" for sp in spans
        )
        tasks.append({
            "data": {
                "transcript_id": source["transcript_id"],
                "intent_id": it["intent_id"],
                "transcript": transcript,
                "intent": it["label"],
                "confidence": it["confidence"],
                "rationale": it.get("rationale", ""),
                "evidence_text": "\n".join(f'"{sp["text"]}"' for sp in spans),
                "locator": span_desc,
            },
            "predictions": [{
                "model_version": source.get("model_version", "intent-clf-v1"),
                "score": it["confidence"],
                "result": [{
                    "from_name": "evidence",
                    "to_name": "transcript",
                    "type": "labels",
                    "value": {
                        "start": sp["start"],
                        "end": sp["end"],
                        "text": sp["text"],
                        "labels": ["Evidence"],
                    },
                } for sp in spans],
            }],
        })
    return tasks


def build_one_screen(source):
    """Alternative: one task per transcript, all intents in one ReactCode payload."""
    transcript = render_transcript(source["turns"])
    intents = []
    for it in source["intents"]:
        spans = []
        for q in it["evidence"]:
            s, e, turn_no = locate(transcript, source["turns"], q)
            spans.append({"start": s, "end": e, "turn": turn_no})
        intents.append({
            "intent_id": it["intent_id"],
            "label": it["label"],
            "confidence": it["confidence"],
            "rationale": it.get("rationale", ""),
            "evidence": it["evidence"],
            "spans": spans,
        })
    payload = {
        "transcript_id": source["transcript_id"],
        "transcript": transcript,
        "model_version": source.get("model_version", ""),
        "intents": intents,
    }
    return [{"data": {
        "transcript_id": source["transcript_id"],
        "transcript": transcript,
        "payload": payload,
    }, "predictions": []}]


if __name__ == "__main__":
    mode = "per_intent"
    args = sys.argv[1:]
    if args and args[0] == "--one-screen":
        mode = "one_screen"
        args = args[1:]
    src = json.load(open(args[0]))
    sources = src if isinstance(src, list) else [src]
    out = []
    for s in sources:
        if mode == "one_screen":
            out.extend(build_one_screen(s))
        else:
            out.extend(build(s))
    json.dump(out, sys.stdout, indent=2, ensure_ascii=False)
