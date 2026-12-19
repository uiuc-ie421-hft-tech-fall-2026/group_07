#!/usr/bin/env python3
"""Score synthetic S6 frames offline through the hub reader, with optional saved replies."""

import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SCREENS = ROOT / "evaluation/screens"
sys.path[:0] = [str(ROOT / "services/kvm-hub"), str(ROOT / "services/kvm-mcp")]
import screen_read  # noqa: E402


def frames(folder):
    labels = json.loads((folder / "labels.json").read_text())
    if not isinstance(labels, list) or not labels:
        raise ValueError("expected a nonempty list of labeled frames")
    seen = set()
    for entry in labels:
        if not isinstance(entry, dict):
            raise ValueError("each label must be an object")
        name, state = entry.get("file"), entry.get("expected")
        if not isinstance(name, str) or Path(name).name != name or not name.endswith(".png"):
            raise ValueError("expected a PNG filename")
        if state not in screen_read.STATES or state == "unknown":
            raise ValueError(f"{name}: expected a concrete screen state")
        image = (folder / name).read_bytes()
        digest = hashlib.sha256(image).hexdigest()
        if digest != entry.get("sha256") or digest in seen:
            raise ValueError(f"{name}: mismatched or repeated frame digest")
        seen.add(digest)
        yield name, state, digest, image


class SavedReplies:
    """Only the image bytes select the reply. No model, network or expected labels."""

    def __init__(self, records):
        if not isinstance(records, list):
            raise ValueError("replies must be a list")
        self.replies = {}
        for record in records:
            if not isinstance(record, dict) or not isinstance(record.get("reply"), str):
                raise ValueError("expected a record with raw reply text")
            digest = record.get("sha256")
            if not isinstance(digest, str) or digest in self.replies:
                raise ValueError("missing or repeated reply digest")
            self.replies[digest] = record["reply"]

    def read_image(self, system, prompt, image, mime, max_tokens):
        return self.replies.get(hashlib.sha256(image).hexdigest(), "")


def evaluate(records=None, folder=SCREENS):
    provider = SavedReplies([] if records is None else records)
    values = {"SCREEN_PROVIDER": "off" if records is None else "local",
              "SCREEN_MODEL": "offline-replay", "SCREEN_MAX_PER_HOUR": "600"}
    agents = SimpleNamespace(config=SimpleNamespace(load=lambda: values, keys=None),
                             provider_factory=lambda role: provider)
    rows = []
    with tempfile.TemporaryDirectory() as directory:
        reader = screen_read.ScreenReader(None, agents, directory)
        for name, expected, digest, image in frames(folder):
            result = reader.interpret(image, "image/png")
            if result.get("local_check", {}).get("uniform") is None:
                raise ValueError(f"{name}: unreadable PNG")
            state = result["state"]
            if result["method"] == "local":
                source = "local"
            elif records is None:
                source = "model_off"
            elif digest not in provider.replies:
                source = "missing"
            else:
                source = "invalid" if result.get("error") else "saved_reply"
            rows.append({"file": name, "sha256": digest, "expected": expected, "predicted": state,
                         "source": source, "correct": expected == state})
    if provider.replies.keys() - {row["sha256"] for row in rows}:
        raise ValueError("reply digest outside the dataset")
    report = {"dataset": "synthetic", "mode": "local_only" if records is None else "saved_replies",
              "frames": rows, "summary": metrics(rows)}
    if records is not None:
        report["model_stage"] = metrics([row for row in rows if row["source"] != "local"])
    return report


def metrics(rows):
    def counts(group):
        total = len(group)
        attempted = sum(row["source"] not in ("model_off", "missing") for row in group)
        classified = sum(row["predicted"] != "unknown" for row in group)
        correct = sum(row["correct"] for row in group)
        return {"total": total, "attempted": attempted, "classified": classified,
                "correct": correct, "abstained": total - classified,
                "coverage": classified / total if total else None,
                "accuracy": correct / total if total else None,
                "accuracy_when_classified": correct / classified if classified else None}

    result = counts(rows)
    result["by_state"] = {state: counts([row for row in rows if row["expected"] == state])
                          for state in sorted({row["expected"] for row in rows})}
    result["by_source"] = {source: counts([row for row in rows if row["source"] == source])
                           for source in sorted({row["source"] for row in rows})}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replies", type=Path, help="saved raw model replies keyed by SHA-256")
    parser.add_argument("--output", type=Path, help="new report file, otherwise print JSON")
    args = parser.parse_args()
    try:
        records = None
        if args.replies:
            records = json.loads(args.replies.read_text())
            if records is None:
                raise ValueError("replies must be a list")
        encoded = json.dumps(evaluate(records), indent=2, allow_nan=False)
        if args.output:
            with args.output.open("x") as stream:
                print(encoded, file=stream)
        else:
            print(encoded)
    except (OSError, ValueError, screen_read.ScreenError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
