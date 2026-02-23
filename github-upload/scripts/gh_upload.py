#!/usr/bin/env python3
"""gh_upload.py

Automate common GitHub publishing workflows using git + GitHub CLI (gh).

Design goals:

- Safe by default: avoid destructive git operations.
- Interactive by default: prompt for missing critical parameters.
- Deterministic execution: run concrete git/gh commands via subprocess.

Defaults required by user preferences:

- Use remote name: origin
- Gist default: secret
"""

from __future__ import annotations

import argparse
import os
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


REMOTE_NAME = "origin"
DEFAULT_VISIBILITY = "public"
DEFAULT_UPDATE_MESSAGE = "Update files"
DEFAULT_INITIAL_MESSAGE = "Initial commit"


class UserInputError(RuntimeError):
    pass


class CommandError(RuntimeError):
    pass


@dataclass(frozen=True)
class RunConfig:
    assume_yes: bool
    dry_run: bool


def _print(msg: str) -> None:
    sys.stdout.write(msg + "\n")


def _is_tty() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _confirm(question: str, *, default: bool | None, cfg: RunConfig) -> bool:
    if cfg.assume_yes:
        return True

    if not _is_tty():
        raise UserInputError(
            "Interactive confirmation required but stdin is not a TTY. "
            "Re-run with --yes or provide all required flags."
        )

    if default is True:
        suffix = " [Y/n] "
    elif default is False:
        suffix = " [y/N] "
    else:
        suffix = " [y/n] "

    while True:
        ans = input(question + suffix).strip().lower()
        if ans == "" and default is not None:
            return default
        if ans in {"y", "yes"}:
            return True
        if ans in {"n", "no"}:
            return False
        _print("Please answer y or n.")


def _prompt(question: str, *, default: str | None = None) -> str:
    if not _is_tty():
        raise UserInputError(
            "Interactive input required but stdin is not a TTY. "
            "Re-run with required flags."
        )

    suffix = f" [{default}] " if default else " "
    while True:
        ans = input(question + suffix).strip()
        if ans:
            return ans
        if default is not None:
            return default


def _run(
    args: list[str],
    *,
    cwd: Path | None = None,
    capture: bool = False,
    check: bool = True,
    cfg: RunConfig,
) -> subprocess.CompletedProcess:
    cmd_str = " ".join(shlex.quote(a) for a in args)
    _print(f"$ {cmd_str}")
    if cfg.dry_run:
        return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")

    try:
        return subprocess.run(
            args,
            cwd=str(cwd) if cwd else None,
            text=True,
            capture_output=capture,
            check=check,
        )
    except subprocess.CalledProcessError as e:
        raise CommandError(
            f"Command failed ({e.returncode}): {cmd_str}\n{e.stderr or e.stdout or ''}".rstrip()
        )


def _ensure_tool(name: str) -> None:
    if shutil.which(name) is None:
        raise UserInputError(
            f"Required tool not found in PATH: {name}. Install it and try again."
        )


def _ensure_gh_auth(cfg: RunConfig) -> None:
    _run(["gh", "auth", "status"], capture=True, check=True, cfg=cfg)


def _gh_current_user(cfg: RunConfig) -> str:
    # gh has built-in jq support for --jq.
    p = _run(["gh", "api", "user", "--jq", ".login"], capture=True, check=True, cfg=cfg)
    login = (p.stdout or "").strip()
    if not login:
        raise CommandError("Could not determine current GitHub user via gh.")
    return login


def _ensure_dir(path: Path) -> None:
    if not path.exists():
        raise UserInputError(f"Path does not exist: {path}")
    if not path.is_dir():
        raise UserInputError(f"Path is not a directory: {path}")


def _is_git_repo(path: Path) -> bool:
    return (path / ".git").exists()


def _find_git_root(start: Path) -> Path | None:
    cur = start.resolve()
    if cur.is_file():
        cur = cur.parent
    while True:
        if (cur / ".git").exists():
            return cur
        if cur.parent == cur:
            return None
        cur = cur.parent


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except Exception:
        return False


def _has_any_commit(repo_path: Path, cfg: RunConfig) -> bool:
    try:
        _run(["git", "rev-parse", "--verify", "HEAD"], cwd=repo_path, capture=True, cfg=cfg)
        return True
    except CommandError:
        return False


def _git_status_porcelain(repo_path: Path, cfg: RunConfig) -> str:
    p = _run(["git", "status", "--porcelain"], cwd=repo_path, capture=True, cfg=cfg)
    return p.stdout or ""


def _git_current_branch(repo_path: Path, cfg: RunConfig) -> str:
    p = _run(["git", "branch", "--show-current"], cwd=repo_path, capture=True, cfg=cfg)
    return (p.stdout or "").strip() or "main"


def _git_remote_url(repo_path: Path, name: str, cfg: RunConfig) -> str | None:
    try:
        p = _run(["git", "remote", "get-url", name], cwd=repo_path, capture=True, cfg=cfg)
        url = (p.stdout or "").strip()
        return url or None
    except CommandError:
        return None


def _git_set_remote(repo_path: Path, name: str, url: str, cfg: RunConfig) -> None:
    existing = _git_remote_url(repo_path, name, cfg)
    if existing is None:
        _run(["git", "remote", "add", name, url], cwd=repo_path, cfg=cfg)
        return

    if existing == url:
        return

    ok = _confirm(
        f"Remote '{name}' exists and points to '{existing}'. Replace with '{url}'?",
        default=False,
        cfg=cfg,
    )
    if not ok:
        raise UserInputError("Aborted: remote mismatch.")
    _run(["git", "remote", "set-url", name, url], cwd=repo_path, cfg=cfg)


def _parse_gitmodules(repo_path: Path) -> set[str]:
    gitmodules = repo_path / ".gitmodules"
    if not gitmodules.exists():
        return set()

    paths: set[str] = set()
    for line in gitmodules.read_text(errors="replace").splitlines():
        line = line.strip()
        if line.startswith("path ="):
            _, rhs = line.split("=", 1)
            paths.add(rhs.strip())
    return paths


def _find_nested_git_repos(repo_path: Path) -> list[Path]:
    nested: list[Path] = []
    root_git = repo_path / ".git"

    for current, dirs, files in os.walk(repo_path):
        current_path = Path(current)

        # Avoid walking into the main repo's .git and into submodule gitdirs.
        if current_path == root_git:
            dirs[:] = []
            continue
        if ".git" in dirs:
            candidate = current_path
            if candidate != repo_path:
                nested.append(candidate)
            # Do not traverse into nested repos.
            dirs.remove(".git")

        # Some git checkouts can represent .git as a file (worktrees/submodules).
        if ".git" in files:
            candidate = current_path
            if candidate != repo_path:
                nested.append(candidate)

        # Skip known heavy dirs.
        for skip in ["node_modules", ".next", ".nuxt", "dist", "build", "vendor"]:
            if skip in dirs:
                dirs.remove(skip)

    # Deduplicate and sort by depth (shallow first).
    uniq = sorted({p.resolve() for p in nested}, key=lambda p: (len(p.parts), str(p)))
    return uniq


def _nested_origin_url(nested_repo: Path, cfg: RunConfig) -> str | None:
    try:
        p = _run(
            ["git", "remote", "get-url", "origin"],
            cwd=nested_repo,
            capture=True,
            cfg=cfg,
        )
        url = (p.stdout or "").strip()
        return url or None
    except CommandError:
        return None


def _ensure_submodules(
    repo_path: Path,
    *,
    cfg: RunConfig,
    nested_no_remote: str,
    clean_submodules: str,
) -> bool:
    """Convert nested repos into proper submodules.

    Returns True if it changed the parent repo index.
    """

    existing_submodule_paths = _parse_gitmodules(repo_path)
    nested = _find_nested_git_repos(repo_path)
    changed = False

    for nested_repo in nested:
        rel = nested_repo.relative_to(repo_path).as_posix()
        if rel in existing_submodule_paths:
            continue

        url = _nested_origin_url(nested_repo, cfg)
        if not url:
            if nested_no_remote == "error":
                raise UserInputError(
                    f"Nested repo '{rel}' has no origin remote. "
                    "Re-run with --nested-no-remote prompt/vendor/ignore or set origin in that repo."
                )

            if nested_no_remote == "ignore":
                _print(f"Skipping nested repo without remote: {rel}")
                continue

            if nested_no_remote == "vendor":
                _print(f"Vendoring nested repo (no submodule): {rel}")
                continue

            # prompt
            choice = _prompt(
                f"Nested repo '{rel}' has no origin remote. Choose action (vendor/ignore/url):",
                default="ignore",
            ).strip().lower()
            if choice == "ignore":
                continue
            if choice == "vendor":
                continue
            if choice == "url":
                url = _prompt("Enter submodule URL:")
            else:
                raise UserInputError(f"Unknown choice: {choice}")

        if not url:
            continue

        # If the nested repo is already tracked, remove it from index first.
        # This is safe: it does not delete files from working tree.
        try:
            _run(["git", "ls-files", "--error-unmatch", rel], cwd=repo_path, capture=True, cfg=cfg)
            _run(["git", "rm", "-r", "--cached", rel], cwd=repo_path, cfg=cfg)
            changed = True
        except CommandError:
            pass

        _run(["git", "submodule", "add", "--force", url, rel], cwd=repo_path, cfg=cfg)
        changed = True

        # Optional clean: if nested repo has local changes/untracked build output.
        if clean_submodules == "never":
            continue

        dirty = _run(
            ["git", "status", "--porcelain"],
            cwd=nested_repo,
            capture=True,
            cfg=cfg,
        ).stdout.strip()
        if not dirty:
            continue

        if clean_submodules == "always":
            do_clean = True
        else:
            do_clean = _confirm(
                f"Submodule '{rel}' is dirty. Discard local changes and untracked files?",
                default=True,
                cfg=cfg,
            )

        if do_clean:
            _run(["git", "restore", "."], cwd=nested_repo, cfg=cfg)
            _run(["git", "clean", "-fd"], cwd=nested_repo, cfg=cfg)

    return changed


def _commit_if_needed(repo_path: Path, message: str, cfg: RunConfig) -> bool:
    _run(["git", "add", "-A"], cwd=repo_path, cfg=cfg)
    try:
        _run(["git", "diff", "--cached", "--quiet"], cwd=repo_path, cfg=cfg)
        _print("No staged changes to commit.")
        return False
    except CommandError:
        _run(["git", "commit", "-m", message], cwd=repo_path, cfg=cfg)
        return True


def _commit_paths_if_needed(
    repo_path: Path, rel_paths: Iterable[str], message: str, cfg: RunConfig
) -> bool:
    for p in rel_paths:
        _run(["git", "add", "--", p], cwd=repo_path, cfg=cfg)
    try:
        _run(["git", "diff", "--cached", "--quiet"], cwd=repo_path, cfg=cfg)
        _print("No staged changes to commit.")
        return False
    except CommandError:
        _run(["git", "commit", "-m", message], cwd=repo_path, cfg=cfg)
        return True


def _scan_high_risk_files(path: Path) -> list[str]:
    """Return a list of suspicious file paths (repo-relative)."""

    risky_names = {
        ".env",
        ".env.local",
        ".env.development",
        ".env.production",
        "id_rsa",
        "id_ed25519",
    }
    risky_exts = {".pem", ".key", ".p12", ".pfx"}

    hits: list[str] = []
    for current, dirs, files in os.walk(path):
        cur = Path(current)
        if cur.name == ".git":
            dirs[:] = []
            continue
        for skip in ["node_modules", ".next", ".nuxt", "dist", "build", ".cache"]:
            if skip in dirs:
                dirs.remove(skip)

        for f in files:
            name = f
            p = cur / f
            if name in risky_names:
                hits.append(str(p.relative_to(path)))
                continue
            if Path(name).suffix.lower() in risky_exts:
                hits.append(str(p.relative_to(path)))
                continue
            if name.startswith("credentials") and name.endswith(".json"):
                hits.append(str(p.relative_to(path)))
                continue
    return hits


def _open_url(url: str, cfg: RunConfig) -> None:
    if cfg.dry_run:
        return
    try:
        subprocess.run(["open", url], check=False)
    except Exception:
        pass


def cmd_publish_folder(args: argparse.Namespace) -> int:
    cfg = RunConfig(assume_yes=args.yes, dry_run=args.dry_run)
    _ensure_tool("git")
    _ensure_tool("gh")
    _ensure_gh_auth(cfg)

    repo_path = Path(args.path).expanduser().resolve()
    _ensure_dir(repo_path)

    login = _gh_current_user(cfg)

    owner = args.owner or _prompt("GitHub owner:", default=login)
    repo = args.repo or _prompt("Repository name:", default=repo_path.name)
    visibility = args.visibility
    if visibility is None:
        while True:
            visibility = _prompt("Visibility (public/private):").strip().lower()
            if visibility in {"public", "private"}:
                break
            _print("Visibility must be 'public' or 'private'.")

    if not _is_git_repo(repo_path):
        _run(["git", "init"], cwd=repo_path, cfg=cfg)
    _run(["git", "branch", "-M", args.branch], cwd=repo_path, cfg=cfg)

    had_commit = _has_any_commit(repo_path, cfg)

    changed_by_submodules = _ensure_submodules(
        repo_path,
        cfg=cfg,
        nested_no_remote=args.nested_no_remote,
        clean_submodules=args.clean_submodules,
    )

    committed_main = _commit_if_needed(repo_path, args.message, cfg)
    if not had_commit and not committed_main and changed_by_submodules:
        # If the repo had no commits, but submodule actions staged changes, ensure we commit.
        _commit_if_needed(repo_path, args.message, cfg)

    if had_commit and changed_by_submodules:
        # Keep submodule changes as separate commit for existing repos.
        _commit_if_needed(repo_path, "Add submodules", cfg)

    # Avoid gh repo create failing due to existing origin.
    existing_origin = _git_remote_url(repo_path, REMOTE_NAME, cfg)
    if existing_origin:
        ok = _confirm(
            f"Remote '{REMOTE_NAME}' already exists ({existing_origin}). Remove and recreate?",
            default=False,
            cfg=cfg,
        )
        if ok:
            _run(["git", "remote", "remove", REMOTE_NAME], cwd=repo_path, cfg=cfg)

    vis_flag = "--public" if visibility == "public" else "--private"
    full_name = f"{owner}/{repo}" if owner else repo
    _run(
        [
            "gh",
            "repo",
            "create",
            full_name,
            vis_flag,
            "--source=.",
            f"--remote={REMOTE_NAME}",
            "--push",
        ],
        cwd=repo_path,
        cfg=cfg,
    )

    url = f"https://github.com/{owner}/{repo}"
    _print(url)
    if args.open:
        _open_url(url, cfg)
    return 0


def cmd_push_existing(args: argparse.Namespace) -> int:
    cfg = RunConfig(assume_yes=args.yes, dry_run=args.dry_run)
    _ensure_tool("git")
    _ensure_tool("gh")
    _ensure_gh_auth(cfg)

    repo_path = Path(args.path).expanduser().resolve()
    _ensure_dir(repo_path)
    if not _is_git_repo(repo_path):
        raise UserInputError(f"Not a git repository: {repo_path}")

    if not args.owner or not args.repo:
        raise UserInputError("push-existing requires --owner and --repo")

    url_git = f"https://github.com/{args.owner}/{args.repo}.git"
    _git_set_remote(repo_path, REMOTE_NAME, url_git, cfg)

    branch = args.branch or _git_current_branch(repo_path, cfg)
    _run(["git", "push", "-u", REMOTE_NAME, branch], cwd=repo_path, cfg=cfg)

    url = f"https://github.com/{args.owner}/{args.repo}"
    _print(url)
    if args.open:
        _open_url(url, cfg)
    return 0


def _split_files_arg(files_arg: str) -> list[Path]:
    parts = [p.strip() for p in files_arg.split(",") if p.strip()]
    return [Path(p).expanduser().resolve() for p in parts]


def cmd_upload_files(args: argparse.Namespace) -> int:
    cfg = RunConfig(assume_yes=args.yes, dry_run=args.dry_run)
    _ensure_tool("git")
    _ensure_tool("gh")
    _ensure_gh_auth(cfg)

    repo_path = Path(args.repo_path).expanduser().resolve()
    _ensure_dir(repo_path)
    if not _is_git_repo(repo_path):
        raise UserInputError(f"Not a git repository: {repo_path}")

    files = _split_files_arg(args.files)
    if not files:
        raise UserInputError("No files provided.")

    dest = args.dest
    if dest is None:
        raise UserInputError("--dest is required (repo-relative path).")

    if os.path.isabs(dest):
        raise UserInputError("--dest must be a repo-relative path, not absolute.")
    dest_path = (repo_path / dest).resolve()
    if not str(dest_path).startswith(str(repo_path)):
        raise UserInputError("--dest must be within the repo.")

    if len(files) > 1 and not dest.endswith("/"):
        raise UserInputError("When uploading multiple files, --dest must end with '/'.")

    if dest.endswith("/"):
        dest_path.mkdir(parents=True, exist_ok=True)
        for src in files:
            if not src.exists() or not src.is_file():
                raise UserInputError(f"File not found: {src}")
            target = dest_path / src.name
            _print(f"Copy: {src} -> {target}")
            if not cfg.dry_run:
                shutil.copy2(src, target)
    else:
        if len(files) != 1:
            raise UserInputError("Single-file dest path requires exactly one source file.")
        src = files[0]
        if not src.exists() or not src.is_file():
            raise UserInputError(f"File not found: {src}")
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        _print(f"Copy: {src} -> {dest_path}")
        if not cfg.dry_run:
            shutil.copy2(src, dest_path)

    if args.owner and args.repo:
        # Optional: ensure origin points to this repo.
        url_git = f"https://github.com/{args.owner}/{args.repo}.git"
        _git_set_remote(repo_path, REMOTE_NAME, url_git, cfg)

    _commit_if_needed(repo_path, args.message, cfg)
    branch = args.branch or _git_current_branch(repo_path, cfg)
    _run(["git", "push", REMOTE_NAME, branch], cwd=repo_path, cfg=cfg)

    if args.owner and args.repo:
        url = f"https://github.com/{args.owner}/{args.repo}"
        _print(url)
        if args.open:
            _open_url(url, cfg)
    return 0


def cmd_gist(args: argparse.Namespace) -> int:
    cfg = RunConfig(assume_yes=args.yes, dry_run=args.dry_run)
    _ensure_tool("gh")
    _ensure_gh_auth(cfg)

    file_path = Path(args.file).expanduser().resolve()
    if not file_path.exists() or not file_path.is_file():
        raise UserInputError(f"File not found: {file_path}")

    public = args.public
    secret = args.secret
    if public and secret:
        raise UserInputError("Choose at most one of --public or --secret")

    # Default required by user preference.
    vis_flag = "--secret"
    if public:
        vis_flag = "--public"
    if secret:
        vis_flag = "--secret"

    cmd = ["gh", "gist", "create", str(file_path), vis_flag]
    if args.description:
        cmd += ["--desc", args.description]
    if args.open:
        cmd.append("--web")
    _run(cmd, cfg=cfg)
    return 0


def cmd_upload(args: argparse.Namespace) -> int:
    """One-command, low-prompt upload.

    - If path is a directory: publish it to GitHub (create repo if needed)
    - If path is a file inside a git repo: commit that file and push
    - Otherwise: create a secret gist
    """

    cfg = RunConfig(assume_yes=args.yes, dry_run=args.dry_run)
    _ensure_tool("git")
    _ensure_tool("gh")
    _ensure_gh_auth(cfg)

    target = Path(args.path).expanduser().resolve()
    if not target.exists():
        raise UserInputError(f"Path does not exist: {target}")

    login = _gh_current_user(cfg)
    owner = args.owner or login

    vis = DEFAULT_VISIBILITY
    if args.private:
        vis = "private"
    if args.public:
        vis = "public"

    if target.is_dir():
        repo_path = target

        if not args.force:
            hits = _scan_high_risk_files(repo_path)
            if hits:
                sample = ", ".join(hits[:10])
                raise UserInputError(
                    "High-risk files detected (possible secrets). "
                    f"Examples: {sample}. Re-run with --force if you really want to continue."
                )

        if not _is_git_repo(repo_path):
            _run(["git", "init"], cwd=repo_path, cfg=cfg)
        _run(["git", "branch", "-M", args.branch], cwd=repo_path, cfg=cfg)

        _ensure_submodules(
            repo_path,
            cfg=cfg,
            nested_no_remote="ignore",
            clean_submodules="never",
        )

        had_commit = _has_any_commit(repo_path, cfg)
        message = args.message or (DEFAULT_UPDATE_MESSAGE if had_commit else DEFAULT_INITIAL_MESSAGE)
        _commit_if_needed(repo_path, message, cfg)

        existing_origin = _git_remote_url(repo_path, REMOTE_NAME, cfg)
        if existing_origin:
            _run(["git", "push", "-u", REMOTE_NAME, args.branch], cwd=repo_path, cfg=cfg)
            if args.open:
                # Try to open via gh if possible.
                try:
                    _run(["gh", "repo", "view", "--web"], cwd=repo_path, cfg=cfg)
                except CommandError:
                    pass
            return 0

        repo = args.repo or repo_path.name
        vis_flag = "--public" if vis == "public" else "--private"
        full_name = f"{owner}/{repo}"
        _run(
            [
                "gh",
                "repo",
                "create",
                full_name,
                vis_flag,
                "--source=.",
                f"--remote={REMOTE_NAME}",
                "--push",
            ],
            cwd=repo_path,
            cfg=cfg,
        )

        url = f"https://github.com/{owner}/{repo}"
        _print(url)
        if args.open:
            _open_url(url, cfg)
        return 0

    if target.is_file():
        git_root = _find_git_root(target)
        if git_root and _is_within(target, git_root):
            if not args.force:
                # For file uploads, only check the file itself.
                if target.name == ".env" or target.suffix.lower() in {".pem", ".key", ".p12", ".pfx"}:
                    raise UserInputError(
                        "High-risk file detected (possible secret). Re-run with --force to continue."
                    )

            rel = target.relative_to(git_root).as_posix()
            branch = args.branch or _git_current_branch(git_root, cfg)
            message = args.message or DEFAULT_UPDATE_MESSAGE

            _commit_paths_if_needed(git_root, [rel], message, cfg)

            existing_origin = _git_remote_url(git_root, REMOTE_NAME, cfg)
            if not existing_origin:
                repo = args.repo or git_root.name
                vis_flag = "--public" if vis == "public" else "--private"
                full_name = f"{owner}/{repo}"
                _run(
                    [
                        "gh",
                        "repo",
                        "create",
                        full_name,
                        vis_flag,
                        "--source=.",
                        f"--remote={REMOTE_NAME}",
                        "--push",
                    ],
                    cwd=git_root,
                    cfg=cfg,
                )
                url = f"https://github.com/{owner}/{repo}"
                _print(url)
                if args.open:
                    _open_url(url, cfg)
                return 0

            _run(["git", "push", REMOTE_NAME, branch], cwd=git_root, cfg=cfg)
            if args.open:
                try:
                    _run(["gh", "repo", "view", "--web"], cwd=git_root, cfg=cfg)
                except CommandError:
                    pass
            return 0

        # Not in a git repo -> secret gist.
        ns = argparse.Namespace(
            file=str(target),
            public=False,
            secret=False,
            description=None,
            open=args.open,
            yes=args.yes,
            dry_run=args.dry_run,
        )
        return cmd_gist(ns)

    raise UserInputError("Unsupported path type.")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gh_upload.py")
    p.add_argument("--yes", action="store_true", help="Skip interactive confirmations")
    p.add_argument("--dry-run", action="store_true", help="Print commands without executing")

    sub = p.add_subparsers(dest="cmd", required=True)

    auto = sub.add_parser("upload", help="One-command upload (folder->repo, file->repo/gist)")
    auto.add_argument("--path", required=True, help="Path to file or folder")
    auto.add_argument("--owner", help="GitHub owner (default: current gh login)")
    auto.add_argument("--repo", help="Repo name when creating a new repo (default: folder name)")
    v = auto.add_mutually_exclusive_group()
    v.add_argument("--public", action="store_true", help="Create repo as public (default)")
    v.add_argument("--private", action="store_true", help="Create repo as private")
    auto.add_argument("--branch", default="main", help="Branch name (default: main)")
    auto.add_argument(
        "--message",
        default=None,
        help=f"Commit message (default: {DEFAULT_UPDATE_MESSAGE})",
    )
    auto.add_argument(
        "--force",
        action="store_true",
        help="Proceed even if high-risk files are detected",
    )
    auto.add_argument("--open", action="store_true", help="Open result in browser")
    auto.set_defaults(func=cmd_upload)

    publish = sub.add_parser("publish-folder", help="Create a new GitHub repo and push a folder")
    publish.add_argument("--path", required=True, help="Path to local folder")
    publish.add_argument("--owner", help="GitHub owner (default: current gh login)")
    publish.add_argument("--repo", help="Repository name (default: folder name)")
    publish.add_argument("--visibility", choices=["public", "private"], help="Repo visibility")
    publish.add_argument("--branch", default="main", help="Branch name (default: main)")
    publish.add_argument("--message", default="Initial commit", help="Commit message")
    publish.add_argument("--open", action="store_true", help="Open repo in browser")
    publish.add_argument(
        "--nested-no-remote",
        default="prompt",
        choices=["prompt", "ignore", "vendor", "error"],
        help="Action when a nested repo has no origin remote",
    )
    publish.add_argument(
        "--clean-submodules",
        default="prompt",
        choices=["prompt", "always", "never"],
        help="Clean dirty submodules after adding",
    )
    publish.set_defaults(func=cmd_publish_folder)

    push = sub.add_parser("push-existing", help="Set origin and push to an existing GitHub repo")
    push.add_argument("--path", required=True, help="Path to local git repo")
    push.add_argument("--owner", required=True, help="GitHub owner")
    push.add_argument("--repo", required=True, help="Repository name")
    push.add_argument("--branch", help="Branch name (default: current branch)")
    push.add_argument("--open", action="store_true", help="Open repo in browser")
    push.set_defaults(func=cmd_push_existing)

    up = sub.add_parser("upload-files", help="Copy file(s) into a repo and push")
    up.add_argument("--repo-path", required=True, help="Path to local git repo")
    up.add_argument("--files", required=True, help="Comma-separated absolute file paths")
    up.add_argument(
        "--dest",
        required=True,
        help="Repo-relative destination path. For multiple files, end with '/'.",
    )
    up.add_argument("--message", default=DEFAULT_UPDATE_MESSAGE, help="Commit message")
    up.add_argument("--branch", help="Branch name (default: current branch)")
    up.add_argument("--owner", help="Optional: owner for ensuring origin remote")
    up.add_argument("--repo", help="Optional: repo name for ensuring origin remote")
    up.add_argument("--open", action="store_true", help="Open repo in browser")
    up.set_defaults(func=cmd_upload_files)

    gist = sub.add_parser("gist", help="Upload a file as a GitHub Gist")
    gist.add_argument("--file", required=True, help="File path")
    vis = gist.add_mutually_exclusive_group()
    vis.add_argument("--public", action="store_true", help="Create a public gist")
    vis.add_argument("--secret", action="store_true", help="Create a secret gist")
    gist.add_argument("--description", help="Gist description")
    gist.add_argument("--open", action="store_true", help="Open gist in browser")
    gist.set_defaults(func=cmd_gist)

    return p


def main(argv: list[str]) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (UserInputError, CommandError) as e:
        _print(f"Error: {e}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
