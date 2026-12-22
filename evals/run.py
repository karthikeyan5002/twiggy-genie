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
from tests.test_agent import InProcessMCPClient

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


async def run_evals(
    *,
    resume: bool = True,
    throttle_seconds: float = 0.2,
    db_path: Path | None = None,
) -> dict[str, Any]:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)

    target_db_path = db_path or (ROOT / ".cache" / "evals.db")
    db = Database(f"sqlite:///{target_db_path.as_posix()}")
    seed_database(db)

    raw_yaml = yaml.safe_load(CASES_PATH.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = raw_yaml["cases"]
    model = build_default_model()

    records: list[dict[str, Any]] = []

    for case in cases:
        case_id = int(case["id"])
        out_file = RESULTS_DIR / f"case_{case_id:02d}.json"
        if resume and out_file.exists():
            records.append(json.loads(out_file.read_text(encoding="utf-8")))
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
        mcp = InProcessMCPClient(user, db)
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

        if throttle_seconds > 0 and model.name != "local-planner":
            await asyncio.sleep(throttle_seconds)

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
    summary = asyncio.run(run_evals(resume=False))
    print(json.dumps(summary, indent=2))
