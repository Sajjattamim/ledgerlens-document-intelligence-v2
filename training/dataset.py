"""Compile authored synthetic cases to selector conversations. No provider or document reader."""

import codecs
import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures" / "role_families_v1.json"
PROMPT = HERE.parent / "prompts" / "azure-field-roles-v1.txt"
SPLITS = ("train", "validation", "test")

# Closed model-visible vocabulary. English keys are runtime canonical labels; the
# two fixed translations are synthetic language cases, not a document text channel.
# canonical label: (supported field, Spanish label, French label)
ROLES = {
    "issued by": ("supplier_name", "emitido por", "émis par"),
    "service provider": ("supplier_name", "proveedor de servicios", "prestataire de services"),
    "seller": ("supplier_name", "vendedor", "vendeur"),
    "purchaser": ("customer_name", "comprador", "acquéreur"),
    "recipient": ("customer_name", "destinatario", "destinataire"),
    "buyer": ("customer_name", "parte compradora", "acheteur"),
    "document number": ("invoice_number", "número de documento", "numéro du document"),
    "date of issue": ("invoice_date", "fecha de emisión", "date d’émission"),
    "pay no later than": ("due_date", "pagar a más tardar el", "à payer au plus tard le"),
    "gross amount due": ("total", "importe bruto adeudado", "montant brut dû"),
    "net before tax": ("subtotal", "neto antes de impuestos", "net hors taxes"),
}
LANGUAGES = ("en", "es", "fr")
FIELDS = frozenset(values[0] for values in ROLES.values())


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compact(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def _reject_constant(_):
    raise ValueError("non-finite JSON number")


def strict_json(text):
    try:
        return json.loads(text, object_pairs_hook=_unique_keys, parse_constant=_reject_constant)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("malformed JSON") from exc


def _keys(obj, *keys):
    return isinstance(obj, dict) and obj.keys() == set(keys)


def _words(values, vocabulary):
    return (
        isinstance(values, list)
        and bool(values)
        and all(isinstance(v, str) and v in vocabulary for v in values)
        and len(set(values)) == len(values)
    )


def check_fixture(obj):
    if (
        not _keys(obj, "version", "provenance", "families")
        or type(obj["version"]) is not int
        or obj["version"] != 1
        or obj["provenance"] != "synthetic"
        or not isinstance(obj["families"], list)
    ):
        raise ValueError("expected version 1 synthetic fixtures only")
    ids, templates = set(), set()
    for n, family in enumerate(obj["families"], 1):
        if (
            not _keys(family, "id", "split", "labels", "cases")
            or not isinstance(family["id"], str)
            or not re.fullmatch(r"syn-[0-9]{2}", family["id"])
            or family["split"] not in SPLITS
            or not _words(family["labels"], ROLES)
            or not isinstance(family["cases"], list)
            or not family["cases"]
        ):
            raise ValueError(f"invalid synthetic family at position {n}")
        labels = family["labels"]
        # Role signature ignores aliases, translations, ordering, layout and counterfactual proposals.
        template = tuple(sorted(ROLES[label][0] for label in labels))
        if family["id"] in ids or template in templates:
            raise ValueError(f"repeated family ID or canonical role template at position {n}")
        ids.add(family["id"])
        templates.add(template)
        for i, case in enumerate(family["cases"], 1):
            if (
                not _keys(case, "fields", "selected")
                or not _words(case["fields"], FIELDS)
                or len(case["fields"]) != len(labels)
                or not isinstance(case["selected"], list)
                or not all(type(k) is int for k in case["selected"])
            ):
                raise ValueError(f"invalid proposals or target in family {n}, case {i}")
            expected = [
                k
                for k, (label, field) in enumerate(zip(labels, case["fields"], strict=True), 1)
                if ROLES[label][0] == field
            ]
            if sorted(case["selected"]) != expected:
                raise ValueError(f"target contradicts the field-role glossary in family {n}, case {i}")


@dataclass
class Example:
    family: str
    split: str
    language: str
    cards: list[dict]
    selected: list[str]

    def inputs(self, prompt):
        return [
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps({"candidates": self.cards})},
        ]


def expand(fixture):
    for family in fixture["families"]:
        labels = family["labels"]
        for lang_index, language in enumerate(LANGUAGES):
            # Neither the answer nor the proposal controls the layout, IDs or card order.
            keys = [digest(f"v1:{family['id']}:{language}:{label}".encode()) for label in labels]
            order = sorted(range(len(labels)), key=keys.__getitem__)
            for case in family["cases"]:
                cards, selected = [], []
                for n, i in enumerate(order, 1):
                    ident, label = f"c{n}", labels[i]
                    cards.append(
                        {
                            "id": ident,
                            "field": case["fields"][i],
                            "label": label if language == "en" else ROLES[label][lang_index],
                            "layout": "next_line" if int(keys[i][-1], 16) % 2 else "same_line",
                        }
                    )
                    if i + 1 in case["selected"]:
                        selected.append(ident)
                yield Example(family["id"], family["split"], language, cards, selected)


@dataclass
class Bundle:
    files: dict[str, bytes]
    manifest: dict
    test: dict[str, Example]


def summarize(examples):
    classes = Counter()
    layouts = Counter()
    supported = unsupported = 0
    for ex in examples:
        chosen, total = len(ex.selected), len(ex.cards)
        classes["abstain" if not chosen else "all" if chosen == total else "mixed"] += 1
        layouts.update(card["layout"] for card in ex.cards)
        supported += chosen
        unsupported += total - chosen
    return {
        "examples": len(examples),
        "families": sorted({ex.family for ex in examples}),
        "languages": dict(Counter(ex.language for ex in examples)),
        "classes": dict(classes),
        "layouts": dict(layouts),
        "supported": supported,
        "unsupported": unsupported,
    }


def compile_bundle() -> Bundle:
    if FIXTURE.is_symlink() or PROMPT.is_symlink():
        raise ValueError("expected checked-in regular fixture and prompt files")
    source, instructions = FIXTURE.read_bytes(), PROMPT.read_bytes()
    prompt = instructions.decode("utf-8")
    if not prompt.strip() or len(instructions) > 8192:
        raise ValueError("empty or oversized selector instructions")
    fixture = strict_json(source.decode("utf-8"))
    check_fixture(fixture)
    examples = list(expand(fixture))
    files, splits, test = {}, {}, {}
    seen = set()
    for split in SPLITS:
        rows = []
        group = [ex for ex in examples if ex.split == split]
        splits[split] = summarize(group)
        if len(group) < (1 if split == "test" else 10) or set(splits[split]["classes"]) != {
            "all",
            "mixed",
            "abstain",
        }:
            raise ValueError(f"insufficient {split} examples or missing supervision class")
        for ex in group:
            inputs = ex.inputs(prompt)
            ident = digest(compact(inputs).encode())  # Binds local prediction IDs to this exact prompt/input.
            if ident in seen:
                raise ValueError("duplicate model-visible input")
            seen.add(ident)
            if split == "test":
                test[ident] = ex
                row = {"id": ident, "messages": inputs}  # No assistant turn in the blind export.
            else:
                target = {"role": "assistant", "content": compact({"selected": ex.selected})}
                row = {"messages": inputs + [target]}
            rows.append((ident, compact(row) + "\n"))
        data = "".join(line for _, line in sorted(rows)).encode()
        if split == "test":
            files["test-inputs.jsonl"] = data
        else:
            files[f"{split}.jsonl"] = codecs.BOM_UTF8 + data
    manifest = {
        "format_version": 1,
        "source": "synthetic",
        "task": "invoice_field_roles_v1",
        "model": "gpt-4.1-2025-04-14",
        "fixture_sha256": digest(source),
        "prompt_sha256": digest(instructions),
        "splits": splits,
        "sha256": {name: digest(data) for name, data in files.items()},
    }
    files["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    return Bundle(files, manifest, test)


def prepare(out: Path) -> dict:
    bundle = compile_bundle()
    out.mkdir(parents=True, exist_ok=True)
    if out.is_symlink() or any(out.iterdir()):
        raise ValueError("prepare requires an empty, non-symlink output directory")
    for name, data in bundle.files.items():  # Write the manifest last. Never replace an existing file.
        with (out / name).open("xb") as stream:
            stream.write(data)
    return bundle.manifest


def verified_bundle(folder: Path) -> Bundle:
    """Do not follow a manifest's paths or trust its hashes; recompile from local source."""
    bundle = compile_bundle()
    if (
        folder.is_symlink()
        or not folder.is_dir()
        or {p.name for p in folder.iterdir()} != bundle.files.keys()
    ):
        raise ValueError("expected a prepared dataset directory containing exactly the four bundle files")
    for name, expected in bundle.files.items():
        path = folder / name
        if (
            path.is_symlink()
            or not path.is_file()
            or path.stat().st_size != len(expected)
            or path.read_bytes() != expected
        ):
            raise ValueError(f"dataset integrity mismatch: {name}; prepare a fresh bundle")
    return bundle
