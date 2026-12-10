"""Audit the release input list, without walking a working tree or creating a Docker context."""

import re
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROUTE = r"frontend/app/(workspace)/documents/\[id\]"
# Brackets are Docker pattern syntax. Admit the literal directory for traversal,
# immediately exclude ALL of its children, and opt in just page.tsx below it.
ROUTE_GUARD = ["!" + ROUTE, ROUTE + "/**", "!" + ROUTE + "/page.tsx"]
FIXED = {
    "deploy/api.Dockerfile",
    "deploy/web.Dockerfile",
    "deploy/compose-db.py",
    "backend/requirements.txt",
    "scripts/fetch_search_model.py",
    "reports/evaluation.json",
    "docs/fine-tuning.md",
    "training/__init__.py",
    "training/dataset.py",
    "training/evaluate.py",
    "training/package.py",
    "training/fixtures/role_families_v1.json",

    "prompts/azure-field-roles-v1.txt",
    "prompts/evidence-selection-v1.txt",
    "prompts/invoice-extraction-v1.txt",
    "frontend/package.json",
    "frontend/package-lock.json",
    "frontend/tsconfig.json",
    "frontend/next.config.ts",
    "frontend/next-env.d.ts",
    "frontend/proxy.ts",
    "frontend/scripts/standalone.mjs",
    "frontend/app/icon.svg",
}
SOURCE = re.compile(
    r"backend/ledgerlens/(?:parsing/)?[a-z_][a-z_0-9]*\.py|"
    r"frontend/(?:components/[a-z][a-z0-9-]*\.tsx|lib/[a-z][a-z0-9-]*\.ts)|"
    r"frontend/app/(?:[a-z][a-z-]*\.css|(?:(?:\(workspace\)|\[id\]|[a-z][a-z-]*)/)*(?:layout|page|forbidden)\.tsx)"
)


def release_inputs():
    rules = [s for s in (ROOT / ".dockerignore").read_text().splitlines() if s and not s.startswith("#")]
    assert rules.pop(0) == "**", "Deny every path before admitting individual files"
    i = rules.index(ROUTE_GUARD[0])
    assert rules[i : i + 3] == ROUTE_GUARD, "Do not admit arbitrary children of [id]"
    del rules[i : i + 3]
    files = {"frontend/app/(workspace)/documents/[id]/page.tsx"}
    for rule in rules:
        assert rule.startswith("!")
        name = rule[1:]
        assert (name in FIXED or SOURCE.fullmatch(name)) and "[" not in name and "]" not in name, rule
        assert name not in files, name
        files.add(name)
    for name in files:
        # Only a concrete file can be opted in, never a glob, directory, link or alias.
        path = ROOT / name
        assert not any((ROOT / parent).is_symlink() for parent in Path(name).parents)
        info = path.lstat()
        assert stat.S_ISREG(info.st_mode) and info.st_nlink == 1, name
    return files


def test_context_is_a_list_of_reviewed_files_not_trees():
    inputs = release_inputs()
    assert FIXED <= inputs
    assert {
        "frontend/app/(workspace)/documents/[id]/page.tsx",
        "backend/ledgerlens/api.py",
        "backend/ledgerlens/worker.py",
        "frontend/app/layout.tsx",
        "frontend/app/(workspace)/evaluation/training/page.tsx",
        "frontend/app/(workspace)/evaluation/training/forbidden.tsx",
        "frontend/lib/training.ts",
    } <= inputs
    # Check tracked production source *names*, not ignored files or arbitrary file contents.
    paths = subprocess.check_output(
        [
            "git",
            "--no-optional-locks",
            "-c",
            f"safe.directory={ROOT}",
            "ls-files",
            "-z",
            "--",
            "backend/ledgerlens",
            "frontend/app",
            "frontend/components",
            "frontend/lib",
        ],
        cwd=ROOT,
    )
    tracked = {
        p for b in paths.split(b"\0") if b and SOURCE.fullmatch(p := b.decode()) and (ROOT / p).exists()
    }
    assert not tracked - inputs, sorted(tracked - inputs)
    for dockerfile in ("api.Dockerfile", "web.Dockerfile"):
        assert not (ROOT / "deploy" / (dockerfile + ".dockerignore")).is_symlink()
        assert not (ROOT / "deploy" / (dockerfile + ".dockerignore")).exists(), "Would bypass the root policy"


def test_api_build_checks_assets_as_the_real_runtime_user():
    # A checkout built under umask 077 is valid. A successful root COPY/pip install
    # does not prove the application user can traverse package dirs and read files.
    recipe = (ROOT / "deploy/api.Dockerfile").read_text().split("USER 10001:10001\n", 1)
    assert len(recipe) == 2
    check = recipe[1].partition("\nCMD ")[0]
    assert "RUN " in check and "ledgerlens.api" in check and "ledgerlens.worker" in check
    assert "/app/reports/" in check and "/app/prompts" in check and "/app/deploy/compose-db.py" in check
    assert "walkthrough.mp4" not in recipe[0] + check
    assert "--list-langs" in check


def test_training_download_is_built_offline_from_fixed_sources_only():
    inputs = release_inputs()
    assert not any(name.startswith("reports/training/") for name in inputs)
    recipe = (ROOT / "deploy/api.Dockerfile").read_text()
    assert "python -m training.package --out /out" in recipe
    assert "COPY --from=training-release /out/ /app/reports/training/" in recipe
