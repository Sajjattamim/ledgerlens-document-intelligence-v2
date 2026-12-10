"""Local commands; intentionally no Azure SDK, credentials or training job command."""

import argparse
import json
from pathlib import Path

from .dataset import prepare, verified_bundle
from .evaluate import BASELINES, evaluate_baseline, evaluate_predictions


def main():
    parser = argparse.ArgumentParser(prog="python -m training", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("prepare", help="build JSONL from the bundled synthetic fixtures")
    build.add_argument("--out", required=True, type=Path)
    check = commands.add_parser(
        "validate", help="check fixture provenance, split separation and bundle integrity"
    )
    check.add_argument("--dataset", required=True, type=Path)
    evaluate = commands.add_parser("evaluate", help="score held-out role selections without calling a model")
    evaluate.add_argument("--dataset", required=True, type=Path)
    source = evaluate.add_mutually_exclusive_group(required=True)
    source.add_argument("--baseline", choices=BASELINES)
    source.add_argument(
        "--predictions", type=Path, help="local UTF-8 JSONL with held-out id and raw assistant content"
    )
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            report = prepare(args.out)
        else:
            bundle = verified_bundle(args.dataset)
            if args.command == "validate":
                report = bundle.manifest
            elif args.baseline is not None:
                report = evaluate_baseline(bundle, args.baseline)
            else:
                report = evaluate_predictions(bundle, args.predictions)
    except (ValueError, OSError) as exc:
        parser.exit(2, f"{parser.prog}: {exc}\n")
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
