# Troubleshooting

## `gh: command not found`

Install GitHub CLI:

```bash
brew install gh
```

## `You are not logged into any GitHub hosts`

Authenticate:

```bash
gh auth login
gh auth status
```

## `Could not resolve to a Repository ...`

The repo does not exist (or you do not have access).

- For new repo creation: re-run and choose a repo name that does not exist.
- For pushing to existing repo: confirm `--owner` and `--repo`.

## `remote origin already exists`

The local repo already has a remote named `origin`.

- Confirm whether `origin` points to the correct GitHub URL.
- If incorrect, update it:

```bash
git remote set-url origin https://github.com/OWNER/REPO.git
```

## Nested Repos / Submodules

If a folder contains its own `.git`, Git treats it as a separate repository.

Recommended fix: convert it into a proper submodule (creates `.gitmodules`).

After cloning a repo that contains submodules:

```bash
git submodule update --init --recursive
```

## `nothing to commit`

This is not an error. It means no changes were staged. You can still create the GitHub repo and push existing commits.
