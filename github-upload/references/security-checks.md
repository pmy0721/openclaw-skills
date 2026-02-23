# Security Checks Before Pushing

Use this checklist before committing and pushing local files to GitHub.

## High-Risk Files (Avoid Committing)

- `.env`, `.env.*`
- `id_rsa`, `id_ed25519`, `*.pem`, `*.key`, `*.p12`, `*.pfx`
- `credentials*.json`, `service-account*.json`
- `config.json` (if it contains tokens)
- `*.sqlite`, `*.db` (often contains private data)

## Common Large / Generated Directories

These are usually not meant to be committed unless you know why:

- `node_modules/`
- `dist/`, `build/`, `.next/`, `.nuxt/`
- `public/` (depends on site generator; confirm intent)
- `.cache/`

## Quick Local Checks

Run these commands in the target repo folder:

```bash
git status
git diff
```

If the user is unsure, ask them whether any credentials exist and recommend adding a `.gitignore`.
