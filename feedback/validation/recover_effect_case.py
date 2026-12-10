"""Resume one retained case with clean recovery sessions; never delete sessions."""

import argparse
import asyncio
import json
import secrets
from pathlib import Path

import httpx
import redis.asyncio as redis

from run_effect_cases import (
    BASE,
    CASES,
    MODEL,
    OUT,
    STAGES,
    USER,
    run_stage,
    validate_case,
)


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("case_id", choices=[case["id"] for case in CASES])
    parser.add_argument("--start", type=int, required=True, help="zero-based stage index")
    args = parser.parse_args()
    case = next(case for case in CASES if case["id"] == args.case_id)
    token = secrets.token_urlsafe(32)
    store = redis.Redis(host="localhost", port=6379, decode_responses=True)
    await store.set("agentforge:sess:" + token, USER, ex=3600)
    result = {"id": case["id"], "recovery": True, "stages": []}
    try:
        async with httpx.AsyncClient(timeout=40) as client:
            client.cookies.set("agentforge_session", token)
            headers = {"X-User-ID": USER}
            response = await client.get(BASE + "/agent/", headers=headers)
            response.raise_for_status()
            records = response.json()
            if isinstance(records, dict):
                records = records.get("agents", records.get("items", []))
            agents = {record["data"]["name"]: record["id"] for record in records}
            response = await client.get(BASE + "/credential/", headers=headers)
            response.raise_for_status()
            credentials = response.json()
            if isinstance(credentials, dict):
                credentials = credentials.get("credentials", credentials.get("items", []))
            credential = next(item for item in credentials if item["data"]["type"] == "ark_credential")
            workdir = Path(result.get("workdir") or "")
            from app.account_workspace import AccountWorkspaceManager
            workdir = Path(AccountWorkspaceManager("data/workspaces").workdir_for(USER, f"project_{case['id']}"))
            result["workdir"] = str(workdir)
            for index in range(args.start, len(STAGES)):
                stage = await run_stage(client, headers, agents, credential, case, index, recovery=True)
                result["stages"].append(stage)
                print(json.dumps({"case": case["id"], **stage}, ensure_ascii=False), flush=True)
                if not stage["passed"]:
                    break
            result["validation"] = validate_case(case, workdir)
            result["passed"] = len(result["stages"]) == len(STAGES) - args.start and result["validation"]["passed"]
            result["seconds"] = round(sum(stage["seconds"] for stage in result["stages"]), 1)
            result["usage"] = {
                key: sum(stage["usage"].get(key, 0) for stage in result["stages"])
                for key in ("input_tokens", "output_tokens", "cache_input_tokens")
            }
            output = OUT / f"recovery_{case['id']}_result.json"
            output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False), flush=True)
            if not result["passed"]:
                raise SystemExit(1)
    finally:
        await store.delete("agentforge:sess:" + token)
        await store.aclose()


if __name__ == "__main__":
    asyncio.run(main())
