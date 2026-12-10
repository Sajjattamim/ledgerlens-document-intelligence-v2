PYTHON ?= .venv/bin/python
.PHONY: test backend worker frontend contract compose-check

test:
	$(PYTHON) -m pytest

backend:
	PYTHONPATH=backend $(PYTHON) -m uvicorn ledgerlens.api:create_app --factory --host 127.0.0.1 --port 8200 --no-access-log

worker:
	PYTHONPATH=backend $(PYTHON) -m ledgerlens.worker

frontend:
	cd frontend && NEXT_TELEMETRY_DISABLED=1 INTERNAL_API_ORIGIN=http://127.0.0.1:8200 npm run dev -- --hostname 127.0.0.1 --port 3200

contract:
	PYTHONPATH=backend $(PYTHON) scripts/export_contract.py

compose-check:
	docker compose config --quiet
	LEDGERLENS_HOST=ledgerlens.example.test docker compose -f compose.yaml -f deploy/public.compose.yaml config --quiet
