"""One fictional invoice through the worker's configured Azure selector; no activation or database writes."""

import json
import os
import sys
from pathlib import Path

# Resolve the checkout, not the operator's current directory, when run as a standalone script.
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from ledgerlens.finance import extract_invoices
from ledgerlens.provider import AzureEvidenceProvider, configured_provider


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    if argv:  # In particular, never echo a token accidentally supplied as an argument.
        print(json.dumps({"ok": False, "status": "no_arguments_expected"}))
        return 2
    if os.getenv("LEDGERLENS_LLM_PROVIDER") != "azure-responses":
        print(json.dumps({"ok": False, "status": "configuration_error"}))
        return 2
    provider = configured_provider()
    if not isinstance(provider, AzureEvidenceProvider):
        print(json.dumps({"ok": False, "status": "disabled" if provider is None else "configuration_error"}))
        return 2
    supplier = "Fable Signal Cooperative"
    quote = f"Issued by: {supplier}"
    page = {"number": 1, "text": f"INVOICE\nInvoice No: FICTION-17\n{quote}\nTotal: EUR 8.10"}
    (r,) = extract_invoices([page], provider=provider)
    meta = r["provider"]
    ok = (
        meta["status"] == "augmented"
        and not meta["fallback"]
        and meta["added_fields"] == 1
        and meta["model"] is not None
        and r["fields"]["supplier_name"] == supplier
        and r["evidence"].get("supplier_name") == {"page": 1, "quote": quote, "method": "provider"}
        and r["fields"]["total"] == "8.10"
        and r["fields"]["tax"] is None
    )
    status = "proof_mismatch" if meta["status"] == "augmented" and not ok else meta["status"]
    print(
        json.dumps(
            {"ok": ok, "status": status, **{k: meta[k] for k in ("requested_model", "model", "added_fields")}}
        )
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
