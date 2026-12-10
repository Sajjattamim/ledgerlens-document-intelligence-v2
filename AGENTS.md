# LedgerLens development workers

Start each development worker in this Git checkout, not its parent directory or the deployed release. In that worker's own terminal, confirm `git rev-parse --show-toplevel`, then run `python3 -I scripts/check_worker_access.py` without `sudo`. To check only an assigned slice, append the relative paths of existing source files. The check opens existing source files for reading and writing without modifying them. It tests create, read, edit, rename and delete using temporary files, returns JSON and exits nonzero on failure.

Report the worker's assignment, Git root, effective `uid`/`gid`, file and directory counts, and any failures before editing. Repeat this check for replacement workers; another worker's result does not establish their access.

Workers may read project source and edit their assigned source, tests and documentation. Coordinate before editing another worker's files. If the preflight fails, report the relative path and effective UID/GID; do not work around it by changing global permissions. This check is for the development checkout only. It does not authorize or require access to production services, accounts, uploads, keys or GitHub credentials. Frontend work must also follow `frontend/AGENTS.md`.
