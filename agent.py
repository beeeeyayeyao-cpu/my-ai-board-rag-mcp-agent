"""Agent: 사용자 요청을 분류하고, LLM이 RAG/MCP Tool을 골라 호출한 뒤 최종 응답을 만든다.

제어 로직
  - 최대 반복 횟수(MAX_STEPS) 제한
  - 같은 Tool + 같은 인자의 반복 호출 차단
  - Tool 실패 시 실패 사유를 최종 답변에 반영
  - 요청 유형별 필수 Tool을 LLM이 빠뜨리면 보충 호출
  - 실행 과정은 logs/agent_runs.log 에 JSON Lines로 저장
"""
import json
import os
import re
from datetime import datetime

import llm_client
import mcp_tools

MAX_STEPS = 5
LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "agent_runs.log")

TYPES = {
    "board_qa": "게시판 내용에 대한 질문 답변",
    "duplicate_check": "비슷하거나 중복되는 글이 있는지 확인",
    "writing_assist": "작성 중인 글 점검/제목·태그 개선/글 작성 보조",
    "thread_summary": "특정 게시글과 댓글 요약",
    "search": "키워드·태그·기간으로 게시글 찾기",
}
# 유형별로 반드시 한 번은 호출해야 하는 Tool (LLM이 빠뜨리면 보충)
REQUIRED_TOOLS = {
    "writing_assist": ["detect_duplicate", "suggest_tags"],
    "duplicate_check": ["detect_duplicate"],
    "board_qa": ["ask_board"],
    "thread_summary": ["summarize_thread"],
}


def _parse_json(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def _short(obj, n=1800):
    t = json.dumps(obj, ensure_ascii=False, default=str)
    return t if len(t) <= n else t[:n] + "…"


def _planner_prompt(request, draft, post_id, first, observations):
    tools = json.dumps(mcp_tools.list_tools(), ensure_ascii=False)
    types = "\n".join(f"- {k}: {v}" for k, v in TYPES.items())
    obs = "\n".join(f"{i + 1}. {o['tool']}({_short(o['args'], 200)}) -> {_short(o['response'], 700)}"
                    for i, o in enumerate(observations)) or "(아직 없음)"
    parts = [
        "너는 개발 학습 게시판의 Agent다. 사용자 요청을 해결하려면 어떤 Tool을 호출할지 한 단계씩 결정한다.",
        f"[사용 가능한 Tool]\n{tools}",
        f"[요청 유형]\n{types}",
        f"[사용자 요청]\n{request}",
    ]
    if draft:
        parts.append(f"[작성 중인 글]\n{_short(draft, 1500)}")
    if post_id:
        parts.append(f"[현재 보고 있는 게시글 ID] {post_id}")
    parts.append(f"[지금까지의 Tool 호출 결과]\n{obs}")
    parts.append(
        "다음 중 하나의 JSON만 출력하라(설명 금지).\n"
        + ('{"type": 요청 유형 키, "action": "tool", "tool": Tool 이름, "args": {...}}  또는  '
           '{"type": 요청 유형 키, "action": "final"}' if first else
           '{"action": "tool", "tool": Tool 이름, "args": {...}}  또는  {"action": "final"}')
        + "\n이미 호출한 Tool+인자는 다시 호출하지 말고, 정보가 충분하면 final을 선택한다."
    )
    return "\n\n".join(parts)


def _final_prompt(request, rtype, draft, observations, failures):
    obs = "\n".join(f"- {o['tool']}: {_short(o['response'], 1500)}" for o in observations) or "(Tool 호출 없음)"
    fail = ("\n[실패한 Tool] " + "; ".join(failures) + "\n실패한 항목은 최종 답변에 '확인하지 못함'과 사유로 반드시 언급하라.") if failures else ""
    return (
        f"[사용자 요청]\n{request}\n[요청 유형] {rtype}\n"
        + (f"[작성 중인 글]\n{_short(draft, 1500)}\n" if draft else "")
        + f"[Tool 결과]\n{obs}{fail}\n\n"
        "위 결과만 근거로 한국어 최종 응답을 만들어 아래 JSON만 출력하라.\n"
        '{"answer": "사용자에게 보여줄 설명(3~6문장, 근거 게시글은 #ID와 제목으로 언급)",\n'
        ' "recommendation": {"action": "new_post" | "comment" | "none", "target_post_id": 정수 또는 null, "reason": "한 문장"},\n'
        ' "improved_title": "개선된 제목 또는 null"}\n'
        "규칙: 작성 중인 글이 기존 글과 중복 가능성이 높으면 comment(해당 글 ID), 아니면 new_post. "
        "writing_assist이면 improved_title을 반드시 제안한다. 글쓰기와 무관한 요청이면 recommendation.action은 none, improved_title은 null."
    )


def _log_run(entry):
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass


def run_agent(request, draft=None, post_id=None):
    """Agent를 실행하고 결과 dict를 돌려준다. 예외는 밖으로 던지지 않는다."""
    started = datetime.now()
    steps, observations, failures, seen = [], [], [], set()
    rtype = None
    result = {"ok": True, "type": None, "answer": "", "used_tools": [], "steps": steps, "failures": failures,
              "duplicate": None, "related_posts": [], "recommendation": None,
              "improved_title": None, "suggested_tags": []}

    def call(tool, args, source):
        key = (tool, json.dumps(args, sort_keys=True, ensure_ascii=False))
        if key in seen:
            steps.append({"step": len(steps) + 1, "tool": tool, "args": args, "skipped": "동일한 호출 반복 차단"})
            return False
        seen.add(key)
        resp = mcp_tools.call_tool(tool, args)
        observations.append({"tool": tool, "args": args, "response": resp})
        steps.append({"step": len(steps) + 1, "tool": tool, "args": args, "ok": resp["ok"], "source": source})
        if not resp["ok"]:
            failures.append(f"{tool}: {resp['error']}")
        return True

    try:
        # 1) LLM이 유형을 분류하고 Tool을 한 단계씩 선택
        for i in range(MAX_STEPS):
            plan = _parse_json(llm_client.generate_text(
                _planner_prompt(request, draft, post_id, rtype is None, observations), temperature=0.1))
            if not plan:
                steps.append({"step": len(steps) + 1, "note": "계획 해석 실패, 종료"})
                break
            if rtype is None and plan.get("type") in TYPES:
                rtype = plan["type"]
            if plan.get("action") != "tool":
                break
            tool, args = plan.get("tool"), plan.get("args")
            if not isinstance(args, dict):
                args = {}
            if not call(tool, args, "llm") and i >= MAX_STEPS - 1:
                break
        rtype = rtype or ("writing_assist" if draft else "board_qa")

        # 2) 유형별 필수 Tool 보충
        called = {o["tool"] for o in observations}
        for tool in REQUIRED_TOOLS.get(rtype, []):
            if tool in called:
                continue
            if tool == "ask_board":
                args = {"question": request}
            elif tool == "summarize_thread":
                if not post_id:
                    continue
                args = {"post_id": post_id}
            else:
                src = draft or {"title": request, "body": ""}
                args = {"title": src.get("title") or request, "body": src.get("body", "")}
            call(tool, args, "required")

        # 3) 최종 응답
        final = _parse_json(llm_client.generate_text(
            _final_prompt(request, rtype, draft, observations, failures), temperature=0.3)) or {}
        result["answer"] = str(final.get("answer") or "").strip()
        result["improved_title"] = final.get("improved_title") or None
        rec = final.get("recommendation")
        result["recommendation"] = rec if isinstance(rec, dict) else None
    except llm_client.LLMError as e:
        result["ok"] = False
        failures.append(f"LLM: {e}")
        result["answer"] = f"AI 호출 실패로 요청을 끝까지 처리하지 못했습니다: {e}"
    except Exception as e:  # noqa: BLE001
        result["ok"] = False
        failures.append(f"내부 오류: {type(e).__name__}: {e}")
        result["answer"] = "처리 중 오류가 발생했습니다."

    # Tool 결과에서 구조화 항목을 결정적으로 채운다 (LLM 환각 방지)
    for o in observations:
        r = o["response"]
        if not r["ok"]:
            continue
        if o["tool"] == "detect_duplicate":
            result["duplicate"] = {"is_duplicate": r["result"]["is_duplicate"], "top_score": r["result"]["top_score"]}
            result["related_posts"] = r["result"]["similar_posts"]
        elif o["tool"] == "suggest_tags":
            result["suggested_tags"] = r["result"]["tags"]
        elif o["tool"] == "ask_board" and not result["related_posts"]:
            result["related_posts"] = r["result"].get("sources", [])
        elif o["tool"] == "search_posts" and not result["related_posts"]:
            result["related_posts"] = [{"post_id": p["id"], "title": p["title"]} for p in r["result"]["posts"][:5]]

    rec = result["recommendation"]
    if rec and rec.get("action") == "comment":
        ids = [p["post_id"] for p in result["related_posts"]]
        if rec.get("target_post_id") not in ids:
            rec["target_post_id"] = ids[0] if ids else None
            if not ids:
                rec["action"] = "new_post"

    result["type"] = rtype
    result["used_tools"] = list(dict.fromkeys(o["tool"] for o in observations))
    if failures and result["ok"] and not any(f.split(":")[0] in result["answer"] for f in failures):
        result["answer"] += "\n\n※ 일부 Tool이 실패했습니다: " + "; ".join(failures)

    _log_run({"time": started.isoformat(timespec="seconds"), "request": request, "type": rtype,
              "used_tools": result["used_tools"], "steps": steps, "failures": failures,
              "ok": result["ok"], "answer": result["answer"][:300]})
    return result
