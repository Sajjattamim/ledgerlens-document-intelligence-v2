# Compose database and gateway boundaries

This applies to the dedicated PostgreSQL 16 cluster in `compose.yaml` (loopback and public overlay). It does **not** migrate the native VPS, a shared PostgreSQL cluster, or SQLite.

## Fresh installation

Follow the [clean-install instructions](../README.md#run-on-a-clean-linux-server) from the intended Compose project directory. The first step, `python3 scripts/bootstrap.py`, creates missing files under the operator-only `var/secrets/` directory; it never reads, prints or replaces an existing password. Back up **all four files**, not just `postgres_password`, in private encrypted storage. Each file must be readable by the non-root container that receives it; do not make the host directory public. Never put a password in `.env`, a DSN, an argument or a support transcript.

| Service | Database identity | What it can do |
| --- | --- | --- |
| `db`, then one-shot `db-provision` | `ledgerlens` (original bootstrap superuser) | Initialize the cluster and provision the three named logins. Only the provisioner receives all four credential files. |
| One-shot `schema-init` | `ledgerlens_migrator` | Own application tables/indexes/sequences, apply the schema and grant named operations. It is not the database owner or a cluster administrator. |
| `api` | `ledgerlens_api` | Read workspace data; perform the inserts, updates and deletes required by uploads, reviews, sessions and integrations. |
| `worker` | `ledgerlens_worker` | Claim and process work and append events. Cannot read browser sessions, proposals or integration credentials, or edit review history. |

Each runtime gets only its own libpq service file (`postgres_api.conf` or `postgres_worker.conf`); neither gets the original `postgres_password` or `postgres_migrator_password`. Both wait for successful provisioning and schema initialization. Startup checks the connected identity, role privileges, ownership, tables and version **read-only**; a runtime never creates or repairs the schema. Future tables/operations need an explicit migration and grants. Do not grant runtime `CREATE`, ownership, membership of the migrator, or `ALL` to fix a failed start.

## Existing Compose volume: backed-up maintenance only

An existing `pgdata` does not rerun the Postgres image's first-boot initialization. Changing a mounted file does not change a PostgreSQL login. **Do not** rename/demote the historical `ledgerlens` superuser, reset passwords, reassign everything it owns, or delete/reinitialize a volume. Normal provisioning intentionally refuses to adopt legacy tables without explicit approval.

1. Confirm the project name, volume names, database (`ledgerlens`), schema (`public`) and current release. Record baseline document counts and keep the prior images/configuration. Stop ingress and writers; let current work drain. Take a consistent encrypted backup of the database **including roles/ownership**, matching originals and team volumes, all secret files and deployment configuration. A physical volume backup requires a cleanly stopped DB. Test restoration and rehearse the steps below on a private copy before scheduling the change.
2. With the previous release, use `docker compose down` **without `-v`** after quiescing. This removes containers and the old network, not named volumes. The new `appnet` IPAM requires network recreation. Confirm that `172.30.82.0/27` does not overlap the host, VPN or another project. If it does, pick a free private subnet and change subnet, dynamic pool, network gateway and anchored Caddy IP together; keep Caddy outside the dynamic pool.
3. Install the reviewed sources under the **same Compose project name**. Confirm the original bootstrap secret exists and is restorable **before** running the generator. For a previously upgraded install, restore all existing role files rather than generating replacements. Changing a role file alone intentionally makes authentication fail; credential rotation is a separate coordinated DBA operation.
4. Run the following only in the approved maintenance window. Use the same `-f`/project options throughout if using the public overlay. Keep ingress stopped until the migration succeeds.

   ```sh
   python3 scripts/bootstrap.py
   docker compose build api web
   docker compose up -d --wait db
   docker compose run --rm --no-deps db-provision python /app/deploy/compose-db.py provision --adopt-legacy
   docker compose run --rm --no-deps schema-init
   ```

   Adoption transfers only known v1 tables owned by the historical bootstrap role; their owned sequences and indexes follow. Unknown relations, unexpected owners, unsafe role attributes/memberships or mismatched existing passwords stop the operation. Provisioning and schema/grants each use a transaction. Re-running them with matching files is supported; no data purge or password reset is part of the upgrade.
5. Verify counts against the baseline and check table owners and role flags (no password fields):

   ```sql
   SELECT tableowner, count(*) FROM pg_tables WHERE schemaname = 'public' GROUP BY tableowner;
   SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls
     FROM pg_roles WHERE rolname IN ('ledgerlens_migrator','ledgerlens_api','ledgerlens_worker');
   ```

   Tables should belong to `ledgerlens_migrator`, and all flags shown should be false. Start with `docker compose up -d worker api web gateway`. Confirm both setup jobs exited zero (`docker compose ps -a`), API readiness, and a synthetic upload → worker completion → reviewer read. If anything fails, keep writers/ingress stopped. Restore the **matched** pre-upgrade database, data, credentials and images/config in the tested rollback procedure. Do not switch an old privileged runtime back onto a partially upgraded database.

## Which proxy supplies the client IP?

The API trusts only Caddy's fixed `appnet` address (`172.30.82.2`), not loopback, the Docker subnet, Next.js, or `*`. Caddy's standard `reverse_proxy` handling ignores incoming `X-Forwarded-For`, `-Proto` and `-Host` and sets them from the connection; `forward_auth` uses the same handling. Uvicorn consumes the forwarded address/scheme only from that one peer, so login throttling uses the client address Caddy actually observed. API, web and DB stay unpublished. The public overlay publishes Caddy only. Forwarded headers do not authorize an origin or bypass CSRF.

**Outer reverse proxy or CDN:** by default, Caddy sees that hop (or a NAT address), not the browser. Clients behind that hop can share a login rate-limit bucket. Keep the default and rate-limit at the edge unless the complete ingress path is under your control. To preserve per-client addresses, restrict origin ingress to the single authenticated proxy (or the provider's maintained egress list), have it **overwrite** client-supplied forwarding headers, and configure only that upstream as trusted **in Caddy**. On both API and `forward_auth` hops, have Caddy send a **single validated client IP**, not the incoming or appended chain: Uvicorn deliberately does not trust an outer proxy address at the end of that chain. Verify the observed address from two clients and rejection of untrusted headers before rollout. Never widen Uvicorn trust. Set `LEDGERLENS_ORIGIN` to the exact public HTTPS origin when terminating TLS upstream; do not derive it from forwarded host headers.

## Offline verification

`tests/test_compose_security.py` generates only temporary secrets, renders both Compose models with an empty env file, exercises Uvicorn peer trust, and tests Caddy against a disposable local upstream. Set `COMPOSE_TEST_CLI` and `CADDY_TEST_CLI` to local executables if not on PATH. No Docker daemon or real credentials are needed. `tests/test_compose_security_db.py` creates its own temporary, SCRAM-authenticated, Unix-socket-only PostgreSQL cluster. Run as an unprivileged user with PostgreSQL 16 server tools installed and no inherited `PG*` environment settings:

```sh
LEDGERLENS_COMPOSE_PG_TEST=1 .venv/bin/python -m pytest -q tests/test_compose_security*.py
```
