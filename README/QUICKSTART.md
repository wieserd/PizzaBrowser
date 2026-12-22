[← Back to README](../README.md)

# Quick Start

## Requirements

- Python 3.10+ (tested on Python 3.12 with SQLite FTS5 enabled)
- Dependencies listed in [`requirements.txt`](../requirements.txt): `fastapi`, `uvicorn`, `httpx`, `beautifulsoup4`, `lxml`, `pydantic`, `pytest`

Install dependencies if needed:

```bash
pip install -r requirements.txt
```

## Run the Server

```bash
python3 run.py
```

By default, Pizza Browser listens on `http://127.0.0.1:8000`:

- **Search UI**: `http://127.0.0.1:8000`
- **Admin Console**: `http://127.0.0.1:8000/admin` (default dev PIN: `admin`)

> **Important:** Set `SEARCH_ENGINE_ADMIN_PIN` before deploying to a shared or public network.

## Run Automated Tests

```bash
python3 -m pytest -v
```

All tests use isolated temporary SQLite databases and mocked HTTP transports so they run deterministically offline.

---

[← Back to README](../README.md)
