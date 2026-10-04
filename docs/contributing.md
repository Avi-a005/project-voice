# Contributing

1. Read [architecture.md](architecture.md) and [development.md](development.md).
2. Open an issue describing the change before large pull requests.
3. Keep pull requests focused. Do not mix refactors with features.
4. Every change needs tests at the right level (unit, integration against real services, UI,
   or end-to-end), plus docs when behavior changes.
5. Before pushing: `pnpm lint && pnpm typecheck && pnpm test`.
6. API changes: commit the regenerated `apps/web/openapi.json` and `schema.d.ts` (`pnpm gen:api`).
7. Database changes: one reviewed Alembic migration per change; never edit a released migration.

## Product rules

* No simulated functionality. Features that are not implemented do not appear in the UI.
* Provider-specific code stays behind adapter interfaces.
* Anything that touches credentials, tenancy or external network calls needs a security note
  in the pull request.
* Use the product name only via `brand.py` / `brand.ts`.

## Commit messages

Imperative mood, short subject (`Add API key expiry`), optional body explaining why.
