# Contributing & Git Workflow

## Branching Model
- **`main`**: sempre stabile e rilasciabile (ogni release ha un tag SemVer `vX.Y.Z`).
- **`develop`**: branch di integrazione dove confluiscono le nuove feature prima del rilascio su `main`.
- **Feature / Fix branches**: crea sempre un branch da `develop`:
  - `feat/<nome>` per nuove funzionalità
  - `fix/<nome>` per bugfix
  - `chore/<nome>` per CI, docs, refactoring

## Conventional Commits
Usa messaggi chiari in formato [Conventional Commits](https://www.conventionalcommits.org/):
- `feat(draft): ...` — nuova funzionalità (bump **MINOR** `v1.X.0`)
- `fix(match): ...` — correzione bug (bump **PATCH** `v1.X.Y`)
- `perf(...)`, `refactor(...)`, `test(...)`, `docs(...)`, `ci(...)`, `chore(...)`

## Test locali prima di pushare
```bash
python -m unittest discover -s tests -v
```

## Rilascio di una nuova versione
1. Unisci `develop` in `main` (preferibilmente via Pull Request con CI verde).
2. Aggiorna `VERSION`, `APP_VERSION` in `ez_pick.py` e `CHANGELOG.md`.
3. Lancia `release.bat` (esegue i test, crea il tag annotato `vX.Y.Z` e fa push) — **GitHub Actions** compila automaticamente `ez-pick.exe` su Windows e pubblica la GitHub Release!
