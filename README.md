# Autonomous Multi-Agent DevOps — FastAPI Mentor Demo
Shivam was here
This is a lightweight **demo API** inspired by your report. It demonstrates the two implemented agents' concepts:
- Monitoring Agent: log classification (noise vs incident) and traceback frame extraction
- Resolution Agent: optional read-only public GitHub clone + AST enclosing-scope extraction + suggestion generation
- API checks: GET/HEAD probes against a target base URL and provided paths
- Human-review flag: the API never changes repository files and never runs cloned code

> Demo simplification: analysis is deterministic/heuristic. The project report describes LLM triage and LLM root-cause analysis, SQLite persistence, 16 prefilter rules, incident correlation, SHA-256 deduplication, and async queue/worker. Those are not implemented in this mini-demo.

## Run
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload
```

Open interactive docs at http://127.0.0.1:8000/docs

## Mentor demo flow
1. Open `/docs` and show `GET /health`.
2. Use `POST /analyze` with the example payload below.
3. Point out the output sections `monitoring_agent`, `resolution_agent`, and `api_endpoint_checks`.
4. Optional: include a public GitHub repo URL plus traceback file/line to show AST code context retrieval (repo is cloned read-only; code is not executed).
5. For endpoint checks, set `target_base_url` to an API you control and add `GET` paths.

## Example POST body
```json
{
  "logs": [
    "INFO: Request processed GET /health status=200",
    "ERROR: AttributeError: 'NoneType' object has no attribute 'email'",
    "Traceback (most recent call last):",
    "  File \"app/users.py\", line 42, in create_user",
    "AttributeError: 'NoneType' object has no attribute 'email'"
  ],
  "target_base_url": "http://127.0.0.1:8000",
  "endpoints": [
    {"path": "/health", "method": "GET"},
    {"path": "/missing-route", "method": "GET"}
  ]
}
```

## API
- `GET /` — API info
- `GET /health` — health check
- `POST /analyze` — logs + optional repo URL + endpoint probes
