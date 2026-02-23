---
name: github-upload
description: Upload local folders/files to GitHub with gh + git, including creating a new repository, pushing to an existing repository, converting nested repos to submodules, uploading files into an existing repo path, or creating a secret/public gist. Use when the user asks to publish a local project, push code to GitHub, or share a file as a gist.
---

# GitHub Upload

Use `scripts/gh_upload.py` to automate common publishing workflows.

## Prerequisites

- `git` installed
- `gh` installed and authenticated (`gh auth status`)
- `python3` available

## Command map

### 1) Minimal auto mode

Use when user says “把这个文件夹/文件上传到 GitHub”.

```bash
python3 skills/github-upload/scripts/gh_upload.py upload --path "/absolute/path"
```

Helpful options:

```bash
--owner <github_user_or_org>
--repo <repo_name>
--public | --private
--branch main
--message "commit message"
--open
--dry-run
```

### 2) Publish folder as new repo

```bash
python3 skills/github-upload/scripts/gh_upload.py publish-folder \
  --path "/absolute/path/to/project" \
  --owner "OWNER" \
  --repo "REPO" \
  --visibility public \
  --open
```

### 3) Push local repo to existing GitHub repo

```bash
python3 skills/github-upload/scripts/gh_upload.py push-existing \
  --path "/absolute/path/to/repo" \
  --owner "OWNER" \
  --repo "REPO" \
  --open
```

### 4) Upload one or more files into repo path and push

```bash
python3 skills/github-upload/scripts/gh_upload.py upload-files \
  --repo-path "/absolute/path/to/repo" \
  --files "/abs/path/a.png,/abs/path/b.md" \
  --dest "uploads/" \
  --message "Add uploads"
```

### 5) Create gist from one file

```bash
python3 skills/github-upload/scripts/gh_upload.py gist \
  --file "/absolute/path/to/file" \
  --secret
```

## Safety expectations

Before pushing, check for potential secret leaks and large generated files.

- See `references/security-checks.md`
- For failures, see `references/troubleshooting.md`

When uncertain about visibility, ask user to choose `public` vs `private` explicitly.
