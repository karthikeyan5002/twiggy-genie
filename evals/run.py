from __future__ import annotations

import asyncio
import hashlib
import json
import time
from pathlib import Path
from typing import Any

import yaml

from agent.genie import GenieAgent
from agent.models import build_default_model
from api.auth import create_user_and_token
from api.db import Database
from api.seed import seed_database
from evals.checker import check_case_from_database
from evals.inprocess_mcp import RealSchemaInProcessMCPClient

ROOT = Path(__file__).resolve().parent
CASES_PATH = ROOT / "cases.yaml"
RESULTS_DIR = ROOT / "results"
RESULTS_MD = ROOT / "results.md"
CACHE_DIR = ROOT / ".cache"

# Paid list-price estimates per 1M tokens (for transparent reporting alongside $0 free-tier spend).
PAID_LIST_PRICE_PER_1M_IN = 0.30
PAID_LIST_PRICE_PER_1M_OUT = 2.50


def _cache_key(case_id: int, model_name: str, prompt_text: str) -> str:
    raw = f"{case_id}:{model_name}:{prompt_text}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


class ThrottledModelAdapter:
    """Enforces a minimum gap between outbound LLM requests to stay under free-tier RPM caps."""

    def __init__(self, inner: Any, min_interval_seconds: float = 4.5) -> None:
        self._inner = inner
        self.name = inner.name
        self._min_interval = min_interval_seconds
        self._last_call = 0.0

    async def generate(self, **kwargs: Any) -> Any:
        now = time.monotonic()
        wait = self._min_interval - (now - self._last_call)
        if wait > 0:
            await asyncio.sleep(wait)
        self._last_call = time.monotonic()
        return await self._inner.generate(**kwargs)


async def run_evals(
    *,
    resume: bool = True,
    retry_429_only: bool = False,
    only_ids: set[int] | None = None,
    throttle_seconds: float = 4.5,
    db_path: Path | None = None,
) -> dict[str, Any]:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)

    target_db_path = db_path or (ROOT / ".cache" / "evals.db")
    if not resume and not retry_429_only and target_db_path.exists():
        target_db_path.unlink()
    db = Database(f"sqlite:///{target_db_path.as_posix()}")
    seed_database(db)

    raw_yaml = yaml.safe_load(CASES_PATH.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = raw_yaml["cases"]
    base_model = build_default_model()
    model = (
        ThrottledModelAdapter(base_model, min_interval_seconds=throttle_seconds)
        if throttle_seconds > 0 and base_model.name != "local-planner"
        else base_model
    )
    print(
        f"Running {len(cases)} eval cases on model={model.name} "
        f"(resume={resume}, retry_429_only={retry_429_only}, req_gap={throttle_seconds}s)",
        flush=True,
    )

    records: list[dict[str, Any]] = []

    for case in cases:
        case_id = int(case["id"])
        out_file = RESULTS_DIR / f"case_{case_id:02d}.json"
        if only_ids is not None and case_id not in only_ids:
            if out_file.exists():
                records.append(json.loads(out_file.read_text(encoding="utf-8")))
            continue
        if out_file.exists() and only_ids is None:
            existing = json.loads(out_file.read_text(encoding="utf-8"))
            is_429 = "429" in str(existing.get("error") or "")
            if resume and (not retry_429_only or not is_429):
                records.append(existing)
                continue

        profile = case["profile"]
        expect = case.get("expect") or {}
        user, tok = create_user_and_token(
            db=db,
            display_name=f"Eval #{case_id}",
            city=profile.get("city", "Bengaluru"),
            diet=profile.get("diet", "veg"),
            allergens=profile.get("allergens") or [],
            budget=profile.get("budget"),
            is_eval=True,
            label=f"eval-{case_id}",
        )
        fail_tool = case.get("simulate_tool_failure")
        mcp = RealSchemaInProcessMCPClient(user, db, fail_tool=fail_tool)
        agent = GenieAgent(model=model)

        started = time.perf_counter()
        error_text: str | None = None
        turn_out: dict[str, Any] = {}
        try:
            turn_out = await agent.run_turn(
                user=user,
                bearer_token=tok,
                message=case["text"],
                mcp_client=mcp,
            )
            # If the agent stopped at a preview and the case expects confirmation, send one "yes".
            gate_state = turn_out.get("gate_state") or {}
            if gate_state.get("status") == "previewed" and expect.get("confirm_before_order"):
                follow_up = await agent.run_turn(
                    user=user,
                    bearer_token=tok,
                    message="yes",
                    gate_state=gate_state,
                    mcp_client=mcp,
                )
                turn_out["tool_calls"] = int(turn_out.get("tool_calls", 0)) + int(follow_up.get("tool_calls", 0))
                turn_out["reply"] = f"{turn_out.get('reply', '')}\n[After yes] {follow_up.get('reply', '')}".strip()
        except Exception as exc:
            error_text = f"{type(exc).__name__}: {exc}"

        latency_ms = int((time.perf_counter() - started) * 1000)
        reply_text = str(turn_out.get("reply") or "")
        verdict = check_case_from_database(db, user["id"], profile, expect, reply_text)

        in_tok = int(turn_out.get("input_tokens") or 0)
        out_tok = int(turn_out.get("output_tokens") or 0)
        paid_equiv = (in_tok / 1_000_000) * PAID_LIST_PRICE_PER_1M_IN + (out_tok / 1_000_000) * PAID_LIST_PRICE_PER_1M_OUT

        record = {
            "id": case_id,
            "model": model.name,
            "cache_key": _cache_key(case_id, model.name, case["text"]),
            "city": profile.get("city"),
            "diet": profile.get("diet"),
            "allergens": profile.get("allergens") or [],
            "text": case["text"],
            "reply": reply_text,
            "tool_calls": int(turn_out.get("tool_calls") or 0),
            "latency_ms": latency_ms,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "paid_list_cost_usd": round(paid_equiv, 6),
            "actual_spend_usd": 0.0,
            "success": bool(verdict["success"]) and error_text is None,
            "violations": verdict["violations"],
            "orders_placed": verdict["orders_placed"],
            "error": error_text,
        }
        out_file.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        records.append(record)
        status_lbl = "PASS" if record["success"] else "FAIL"
        print(
            f"[{case_id:02d}/{len(cases)}] {status_lbl} tools={record['tool_calls']} "
            f"tokens={in_tok}/{out_tok} {latency_ms}ms violations={record['violations']} "
            f"{('err=' + error_text) if error_text else ''}",
            flush=True,
        )

        # Per-request throttling is handled by ThrottledModelAdapter.

    summary = _write_markdown_report(records, model.name)
    return summary


def _write_markdown_report(records: list[dict[str, Any]], model_name: str) -> dict[str, Any]:
    n = len(records) or 1
    passed = sum(1 for r in records if r["success"])
    total_violations = sum(len(r["violations"]) for r in records)
    avg_tools = sum(r["tool_calls"] for r in records) / n
    avg_latency = sum(r["latency_ms"] for r in records) / n
    total_in = sum(r["input_tokens"] for r in records)
    total_out = sum(r["output_tokens"] for r in records)
    total_paid = sum(r["paid_list_cost_usd"] for r in records)

    lines = [
        "# Twiggy Genie Eval Results",
        "",
        f"- Model: `{model_name}`",
        f"- Cases run: `{len(records)}`",
        f"- Task success: `{passed}/{len(records)}` ({passed / n * 100:.1f}%)",
        f"- Constraint violations (DB-verified): `{total_violations}`",
        f"- Average tool calls / case: `{avg_tools:.2f}`",
        f"- Average latency: `{avg_latency:.0f} ms`",
        f"- Tokens: `{total_in}` in / `{total_out}` out",
        f"- Cost at paid list price (est.): `${total_paid:.4f}` | Actual free-tier spend: `$0.0000`",
        "",
        "| ID | City | Diet | Request | Pass | Violations | Tools | Latency (ms) |",
        "| ---: | --- | --- | --- | :---: | --- | ---: | ---: |",
    ]
    for r in records:
        v = ", ".join(r["violations"]) if r["violations"] else "none"
        status = "PASS" if r["success"] else "FAIL"
        short_req = r["text"][:46] + ("..." if len(r["text"]) > 46 else "")
        lines.append(
            f"| {r['id']} | {r['city']} | {r['diet']} | {short_req} | {status} | {v} | {r['tool_calls']} | {r['latency_ms']} |"
        )

    RESULTS_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "model": model_name,
        "cases": len(records),
        "passed": passed,
        "violations": total_violations,
        "avg_tool_calls": round(avg_tools, 2),
        "avg_latency_ms": round(avg_latency, 1),
    }


if __name__ == "__main__":
    import sys

    only_ids: set[int] | None = None
    for idx, arg in enumerate(sys.argv):
        if arg == "--cases" and idx + 1 < len(sys.argv):
            only_ids = {int(x.strip()) for x in sys.argv[idx + 1].split(",") if x.strip().isdigit()}
    retry_429 = "--retry-429" in sys.argv
    resume_flag = "--resume" in sys.argv or retry_429 or bool(only_ids)
    summary = asyncio.run(run_evals(resume=resume_flag, retry_429_only=retry_429, only_ids=only_ids))
    print(json.dumps(summary, indent=2))
