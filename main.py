
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from typing import List, Optional
from pathlib import Path
import subprocess, tempfile, shutil, re, ast, asyncio
import httpx
import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger("devops-monitor")

app = FastAPI(title="Autonomous Multi-Agent DevOps Demo", version="0.1.0")


class EndpointCheck(BaseModel):
    path: str = "/"
    method: str = "GET"


class AnalyzeRequest(BaseModel):
    logs: List[str] = Field(default_factory=list, description="Log lines / traceback")
    repository_url: Optional[str] = None
    target_base_url: Optional[str] = None
    endpoints: List[EndpointCheck] = Field(default_factory=list)


class Finding(BaseModel):
    severity: str
    title: str
    evidence: str
    suggestion: str
    file: Optional[str] = None
    line: Optional[int] = None
    review_required: bool = True


def classify_log(line: str):
    upper = line.upper()
    if "TRACEBACK (MOST RECENT CALL LAST)" in upper or "CRITICAL" in upper:
        return "IMMEDIATE"
    if any(k in upper for k in ("ERROR", "EXCEPTION", "FAILED", "TIMEOUT")) or re.search(r"\b5\d\d\b", line):
        return "CANDIDATE"
    if any(k in upper for k in ("DEBUG", "/HEALTH", "/PING", " 200 ")):
        return "IGNORE"
    return "IGNORE"


def parse_traceback(logs):
    frames = []
    for line in logs:
        m = re.search(r"File ['\"]([^'\"]+)['\"], line (\d+)(?:, in ([\w<>.-]+))?", line)
        if m:
            frames.append({
                "file": m.group(1),
                "line": int(m.group(2)),
                "function": m.group(3)
            })
    return frames


def extract_ast_context(repo: Path, frames):
    contexts = []
    for frame in frames[:5]:
        p = Path(frame["file"])
        candidates = [repo / p, repo / p.name]
        source_path = next((x for x in candidates if x.exists() and x.suffix == ".py"), None)
        if not source_path:
            continue
        try:
            source = source_path.read_text(errors="replace")
            lines = source.splitlines()
            tree = ast.parse(source)
            line_no = frame["line"]
            scopes = []
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.lineno <= line_no <= getattr(node, "end_lineno", node.lineno):
                    scopes.append(node)
            scopes.sort(key=lambda n: (getattr(n, "end_lineno", n.lineno) - n.lineno))
            node = scopes[0] if scopes else None
            start = max(1, (node.lineno if node else line_no - 10))
            end = min(len(lines), (getattr(node, "end_lineno", line_no + 10) if node else line_no + 10))
            contexts.append({
                "file": str(source_path.relative_to(repo)),
                "line": line_no,
                "scope": getattr(node, "name", "nearby code"),
                "code_excerpt": "\n".join(f"{i+1}: {lines[i]}" for i in range(start-1, end))[:5000]
            })
        except Exception as exc:
            contexts.append({"file": str(source_path), "note": f"Could not parse source: {exc}"})
    return contexts


def basic_suggestion(line):
    low = line.lower()
    if "attributeerror" in low and "none" in low:
        return "Check whether the object is None before accessing its attribute. Add validation or handle the missing value explicitly."
    if "keyerror" in low:
        return "Verify the key exists; use .get(), validate input, or handle the missing-key case."
    if "typeerror" in low:
        return "Check argument types and function signatures; validate inputs and add explicit conversions if appropriate."
    if "timeout" in low:
        return "Review timeout configuration, downstream latency, retry/backoff policy, and whether the operation can be made asynchronous."
    if "connection" in low and ("refused" in low or "failed" in low):
        return "Check service availability, host/port, network access, and database connection configuration."
    if re.search(r"\b5\d\d\b", line):
        return "Inspect the server-side exception and request context; reproduce the failing request and add a regression test."
    return "Inspect the relevant stack trace and source scope, add defensive validation, and create a regression test for this failure."


async def probe_endpoints(base, checks):
    results = []
    async with httpx.AsyncClient(timeout=5.0, follow_redirects=False) as client:
        for check in checks[:15]:
            path = check.path if check.path.startswith("/") else "/" + check.path
            url = base.rstrip("/") + path
            method = check.method.upper()
            if method not in {"GET", "HEAD"}:
                results.append({
                    "path": path,
                    "method": method,
                    "error": "Demo only permits GET and HEAD probes"
                })
                continue
            try:
                resp = await client.request(method, url)
                results.append({
                    "path": path,
                    "method": method,
                    "status_code": resp.status_code,
                    "passed": 200 <= resp.status_code < 400
                })
            except Exception as exc:
                results.append({
                    "path": path,
                    "method": method,
                    "passed": False,
                    "error": str(exc)
                })
    return results


@app.get("/")
def root():
    return {"message": "DevOps demo API online", "docs": "/docs", "analyze_endpoint": "/analyze"}


@app.get("/health")
def health():
    return {"status": "healthy"}


@app.post("/analyze")
async def analyze(request: AnalyzeRequest):

    logger.info("=" * 60)
    logger.info("MONITORING AGENT: Incoming log analysis request")
    logger.info("Received %d log entries", len(request.logs))

    for log in request.logs:
        logger.info("RAW LOG: %s", log)

    # Optional read-only clone of public GitHub repositories; clone is bounded and never executed.
    repo_path = None
    repo_tmp = None

    if request.repository_url:
        logger.info("Repository URL provided: %s", request.repository_url)

        if not request.repository_url.startswith("https://github.com/"):
            logger.error("Invalid repository URL provided")
            raise HTTPException(400, "For this demo, repository_url must be a public https://github.com URL")

        repo_tmp = tempfile.mkdtemp(prefix="devops-demo-")
        clone_dir = Path(repo_tmp) / "repo"

        logger.info("Monitoring Agent: Cloning repository (read-only)")

        try:
            proc = await asyncio.to_thread(
                subprocess.run,
                ["git", "clone", "--depth", "1", request.repository_url, str(clone_dir)],
                capture_output=True,
                text=True,
                timeout=45
            )

            if proc.returncode != 0:
                logger.error("Git clone failed: %s", proc.stderr[-1000:])
                raise HTTPException(400, "Git clone failed: " + proc.stderr[-1000:])

            repo_path = clone_dir
            logger.info("Repository cloned successfully")

        except subprocess.TimeoutExpired:
            shutil.rmtree(repo_tmp, ignore_errors=True)
            logger.error("Repository clone timed out")
            raise HTTPException(408, "Clone timed out")

    try:
        # MONITORING AGENT: classify logs
        logger.info("Monitoring Agent: Classifying logs")

        categorized = []

        for log in request.logs:
            classification = classify_log(log)

            categorized.append({
                "log": log,
                "classification": classification
            })

            logger.info("LOG CLASSIFICATION: %s | %s", classification, log)

        incidents = [x for x in categorized if x["classification"] != "IGNORE"]

        logger.info("Monitoring Agent completed")
        logger.info("Total logs: %d", len(categorized))
        logger.info("Incidents detected: %d", len(incidents))
        logger.info("Ignored logs: %d", sum(x["classification"] == "IGNORE" for x in categorized))

        # RESOLUTION AGENT: traceback and code context
        logger.info("-" * 50)
        logger.info("RESOLUTION AGENT: Starting incident analysis")

        frames = parse_traceback(request.logs)

        logger.info("Traceback frames extracted: %d", len(frames))

        for frame in frames:
            logger.info(
                "TRACEBACK FRAME: file=%s | line=%s | function=%s",
                frame["file"],
                frame["line"],
                frame["function"]
            )

        contexts = extract_ast_context(repo_path, frames) if repo_path and frames else []

        logger.info("Repository code contexts extracted: %d", len(contexts))

        findings = []

        for item in incidents:
            line = item["log"]
            title = "Runtime incident detected"
            severity = "HIGH" if item["classification"] == "IMMEDIATE" else "MEDIUM"

            if "AttributeError" in line:
                title = "AttributeError / possible missing object"
            elif "KeyError" in line:
                title = "KeyError / missing key"
            elif "TypeError" in line:
                title = "TypeError / invalid type or arguments"
            elif "timeout" in line.lower():
                title = "Timeout / slow or unavailable dependency"

            suggestion = basic_suggestion(line)

            findings.append(Finding(
                severity=severity,
                title=title,
                evidence=line,
                suggestion=suggestion
            ).model_dump())

            logger.warning("INCIDENT FINDING | Severity: %s | Title: %s", severity, title)
            logger.warning("ROOT CAUSE EVIDENCE: %s", line)
            logger.info("SUGGESTION: %s", suggestion)

        # API endpoint checks
        logger.info("API endpoint checks requested: %d", len(request.endpoints))

        api_checks = await probe_endpoints(request.target_base_url, request.endpoints) if request.target_base_url and request.endpoints else []

        for check_result in api_checks:
            logger.info("ENDPOINT CHECK RESULT: %s", check_result)

        # Completion
        logger.info("Resolution Agent completed")
        logger.info("Total findings generated: %d", len(findings))
        logger.info("Human review required: YES")
        logger.info("ANALYSIS COMPLETED SUCCESSFULLY")
        logger.info("=" * 60)

        return {
            "demo_mode": "heuristic analysis (LLM integration can be connected later)",
            "monitoring_agent": {
                "log_count": len(request.logs),
                "ignored_noise": sum(x["classification"] == "IGNORE" for x in categorized),
                "incident_count": len(incidents),
                "classified_logs": categorized,
                "traceback_frames": frames
            },
            "resolution_agent": {
                "repository_cloned_read_only": bool(repo_path),
                "ast_contexts": contexts,
                "findings": findings,
                "human_review_required": True,
                "note": "No repository files are modified and no code from the repository is executed."
            },
            "api_endpoint_checks": api_checks
        }

    finally:
        if repo_tmp:
            shutil.rmtree(repo_tmp, ignore_errors=True)
