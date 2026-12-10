"""Build the versioned administrator download from the closed offline training corpus."""

import argparse
import hashlib
import io
import json
import tempfile
import zipfile
from pathlib import Path

from .dataset import FIXTURE, PROMPT, compile_bundle
from .evaluate import BASELINES, evaluate_baseline, evaluate_predictions

ARCHIVE = "ledgerlens-training-v1.zip"
GUIDE = FIXTURE.parents[2] / "docs" / "fine-tuning.md"


def report_bytes(report: dict) -> bytes:
    return (json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def package(out: Path) -> None:
    bundle = compile_bundle()
    files = {f"data/{name}": data for name, data in bundle.files.items()}
    for name in BASELINES:
        files[f"{name}.json"] = report_bytes(evaluate_baseline(bundle, name))

    # Reproduce the saved abstention replay from blind IDs, not expected labels.
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "abstain-predictions.jsonl"
        p.write_bytes(
            b"".join(
                (json.dumps({"id": ident, "content": json.dumps({"selected": []})}) + "\n").encode()
                for ident in sorted(bundle.test, reverse=True)
            )
        )
        files[p.name] = p.read_bytes()
        files["abstain-replay.json"] = report_bytes(evaluate_predictions(bundle, p))

    files[FIXTURE.name] = FIXTURE.read_bytes()
    files[PROMPT.name] = PROMPT.read_bytes()
    files["README.md"] = (
        b"# LedgerLens training bundle v1\n\nThis is the prepared synthetic dataset and offline rule scores, "
        b"not a fine-tuned model. No private invoices, account files or provider credentials are included. "
        b"The test inputs are blind; the source fixture contains labels for local evaluation.\n\n"
        + GUIDE.read_bytes()
    )
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for name, data in sorted(files.items()):
            entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    payload = stream.getvalue()
    catalog = {
        "sha256": hashlib.sha256(payload).hexdigest(),
        "bytes": len(payload),
        "splits": {name: split["examples"] for name, split in bundle.manifest["splits"].items()},
    }
    out.mkdir(parents=True, exist_ok=False)
    with (out / ARCHIVE).open("xb") as f:
        f.write(payload)
    with (out / "catalog.json").open("xb") as f:
        f.write(report_bytes(catalog))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="A new private build directory (not public/)")
    args = parser.parse_args()
    try:
        package(args.out)
    except (ValueError, OSError) as exc:
        parser.exit(2, f"Training package was not created: {exc}\n")


if __name__ == "__main__":
    main()
