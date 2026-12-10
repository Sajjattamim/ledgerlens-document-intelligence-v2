# syntax=docker/dockerfile:1
FROM python:3.12-slim-bookworm AS training-release
WORKDIR /source
COPY training/ training/
COPY prompts/azure-field-roles-v1.txt prompts/azure-field-roles-v1.txt
COPY docs/fine-tuning.md docs/fine-tuning.md
RUN python -m training.package --out /out

FROM python:3.12-slim-bookworm
ENV PYTHONPATH=/app/backend PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OMP_NUM_THREADS=1 LEDGERLENS_DATA=/data LEDGERLENS_USERS=/team/users.json
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-ben tesseract-ocr-spa tesseract-ocr-fra ca-certificates fonts-dejavu-core && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 10001 ledger && useradd -M -u 10001 -g ledger ledger \
    && install -d -m 0755 /app && install -d -o ledger -g ledger /data /data/uploads /models /team
WORKDIR /app
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir --require-hashes -r /app/backend/requirements.txt
COPY backend/ledgerlens /app/backend/ledgerlens
COPY prompts /app/prompts
COPY scripts/fetch_search_model.py /app/scripts/fetch_search_model.py
COPY reports/evaluation.json /app/reports/evaluation.json
COPY --from=training-release /out/ /app/reports/training/
COPY deploy/compose-db.py /app/deploy/compose-db.py
# A private source checkout may use 0600/0700. Normalize only code and public build assets in the image.
RUN chmod -R a=rX /app/backend /app/deploy /app/prompts /app/scripts /app/reports
USER 10001:10001
RUN python -c 'import ledgerlens.api, ledgerlens.worker' \
    && python /app/deploy/compose-db.py --help >/dev/null \
    && python /app/scripts/fetch_search_model.py --help >/dev/null \
    && test -r /app/reports/evaluation.json \
    && python -c 'from ledgerlens.training_download import verified_package; verified_package()' \
    && for prompt in /app/prompts/*.txt; do test -r "$prompt" || exit 1; done \
    && for lang in eng ben spa fra; do tesseract --list-langs | grep -Fxq "$lang" || exit 1; done
CMD ["uvicorn", "ledgerlens.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8200", "--no-access-log"]
