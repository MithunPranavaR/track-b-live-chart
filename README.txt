Track B test-isolation hotfix

Why this patch is needed:
Your backend/.env intentionally has MARKET_DATA_MODE=upstox. The old demo API tests used the live app configuration and therefore expected demo behavior while receiving Upstox behavior.

What changes:
- Changes backend/tests/test_api.py's client fixture to set MARKET_DATA_MODE=demo for the demo-specific tests.
- Upstox-specific tests continue to opt into Upstox mode explicitly via monkeypatch.
- Does not modify application routes, frontend code, backend/.env, Analytics Token, database, or dependencies.

Apply by extracting into the project root with folder structure preserved.
Then run from backend:
  .\.venv\Scripts\python.exe -m pytest -q

Verified in a test run with MARKET_DATA_MODE=upstox and a dummy configured token:
  26 passed, 1 skipped
