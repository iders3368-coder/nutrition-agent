# -*- coding: utf-8 -*-
"""对照 docs/ai-api-contract.md 核验真实响应，防止文档与实现漂移。

用法：
    .\\.venv\\Scripts\\python.exe scripts\\verify_api_contract.py
    服务不在本机时：--base http://host:port

覆盖：鉴权头、版本与状态机、开场序列事件、单一待答交互、确认卡与 BMI 一次播报、
题库题字段裁剪、stage-options 只读、STAGE_OPENING/STAGE_AWAITING 语义、
analysisEvents 白名单、thinkingTrace、急症前置、错误码形态、报告门槛。
每轮对话都会调模型，整场约 1-2 分钟并消耗额度；只想验协议可加 --no-dialogue
跳过需要模型的断言。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

COLLECTION = "/api/health/sessions"
ANALYSIS_KINDS = {"reply", "processed", "finding", "next_action", "quality_issue"}
NEXT_TYPES = {"question", "awaiting", "urgent", "stage_complete"}

_checks: list[tuple[str, bool, str]] = []


def check(label: str, ok: bool, evidence: object = "") -> None:
    _checks.append((label, bool(ok), "" if evidence == "" else json.dumps(
        evidence, ensure_ascii=False, default=str)[:160] if not isinstance(evidence, str) else evidence))


class Api:
    def __init__(self, base: str, user_id: str):
        self.base = base
        self.headers = {"Content-Type": "application/json", "X-User-ID": user_id}

    def call(self, path: str, body: dict | None = None,
             method: str | None = None) -> tuple[int, object]:
        data = json.dumps(body).encode() if body is not None else None
        url = self.base + path
        request = urllib.request.Request(url, data=data, headers=self.headers,
                                         method=method or ("POST" if data is not None else "GET"))
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode(errors="replace")
            try:
                return exc.code, json.loads(raw)
            except ValueError:
                return exc.code, raw

    def get(self, path: str) -> tuple[int, object]:
        return self.call(path, None, "GET")

    def post(self, path: str, body: dict | None = None) -> tuple[int, object]:
        return self.call(path, body if body is not None else {}, "POST")

    def body(self, path: str, body: dict | None = None) -> object:
        """POST 且断言 2xx；非 2xx 直接抛错，避免把错误响应当成正常状态继续断言。"""
        status, payload = self.post(path, body)
        if status >= 300:
            raise RuntimeError(f"POST {path} -> {status} {payload}")
        return payload

    def say(self, session_path: str, text: str) -> dict:
        accepted = self.body(session_path + "/messages", {"message": text})
        return self.body(session_path + "/interpretations", {"inputId": accepted["input"]["id"]})


def run(api: Api, dialogue: bool) -> int:
    base = api.base

    # ---- 鉴权与协议形态 ----
    status, health = api.get("/api/health")
    check("GET /api/health 返回 status/bankVersion/redis",
          status == 200 and {"status", "bankVersion", "redis"} <= set(health), health)
    bare = Api(base, user_id="")
    bare.headers = {"Content-Type": "application/json"}
    status, payload = bare.post(COLLECTION, {})
    check("缺 X-User-ID -> 422", status == 422, status)
    check("结构校验的 detail 是 FastAPI 数组（不可直接当文案）",
          isinstance(payload, dict) and isinstance(payload.get("detail"), list), payload)

    # ---- 会话 / catalog / consent ----
    session = api.body(COLLECTION, {})
    sid = session["id"]
    s = f"{COLLECTION}/{sid}"
    check("新建会话 status=consent_pending 且 openingStep=whose",
          session["status"] == "consent_pending" and session["openingStep"] == "whose",
          {k: session.get(k) for k in ("status", "stage", "openingStep", "sopVersion", "bankVersion")})
    check("session 暴露对话流字段 conversation/whoseChoice/assessedPerson/openingSex",
          {"conversation", "whoseChoice", "assessedPerson", "openingSex"} <= set(session))

    status, catalog = api.get(f"{COLLECTION}/catalog")
    check("catalog 返回 dimensions/bundles/bankVersion/stages",
          status == 200 and {"dimensions", "bundles", "bankVersion", "stages"} <= set(catalog), sorted(catalog))

    consented = api.body(s + "/consent", {"granted": True})
    check("consent 后 status=collecting", consented["status"] == "collecting", consented["status"])
    status, _ = api.post(s + "/consent", {"granted": True})
    check("重复 consent -> 409", status == 409, status)

    # ---- 开场序列与单一待答交互 ----
    status, nq = api.get(s + "/next-question")
    check("next-question 只返回文档里的四种 type", nq.get("type") in NEXT_TYPES, nq.get("type"))
    intro = next((e for e in nq.get("events", []) if e.get("type") == "OPENING_INTRO"), {})
    check("OPENING_INTRO 字段：text/questionText/whoseOptions/stepId/entryPoints",
          {"text", "questionText", "whoseOptions", "stepId", "entryPoints"} <= set(intro), sorted(intro))
    check("whoseOptions 恰为 self/other 两项",
          [o["value"] for o in intro.get("whoseOptions", [])] == ["self", "other"], intro.get("whoseOptions"))
    check("本轮无题卡（唯一交互=开场选项）",
          not any(e.get("type") == "ASSESSMENT_QUESTION" for e in nq.get("events", [])))
    check("awaiting 与 question 互斥", not (nq.get("question") and nq.get("awaiting")))

    if not dialogue:
        return report()

    # ---- 对话推进（消耗模型额度）----
    result = api.say(s, "为我自己评测")
    check("interpretations 响应键与文档一致",
          {"session", "factCards", "analysisEvents", "retry", "thinkingTrace", "events"} <= set(result),
          sorted(result))
    check("回答「为自己」后只推进到 OPENING_SEX",
          [e["type"] for e in result["events"]
           if e["type"].startswith(("OPENING", "FACT", "STAGE", "BMI"))] == ["OPENING_SEX"],
          [e["type"] for e in result["events"]])
    check("analysisEvents kind 全在白名单内",
          all(a["kind"] in ANALYSIS_KINDS for a in result["analysisEvents"]),
          [a["kind"] for a in result["analysisEvents"]])
    check("thinkingTrace 是非空字符串数组",
          isinstance(result["thinkingTrace"], list) and result["thinkingTrace"]
          and isinstance(result["thinkingTrace"][0], str), result["thinkingTrace"][:1])

    result = api.say(s, "女")
    ask = next((e for e in result["events"] if e.get("type") == "OPENING_PROFILE_ASK"), {})
    check("OPENING_PROFILE_ASK 带称呼且本轮不给题卡",
          "女士" in ask.get("text", "")
          and not any(e.get("type") == "ASSESSMENT_QUESTION" for e in result["events"]), ask.get("text"))

    result = api.say(s, "35岁，170cm，76kg")
    card_event = next((e for e in result["events"] if e.get("type") == "FACT_CONFIRMATION_REQUIRED"), {})
    check("一句话 profile -> 确认卡与 factIds", bool(card_event.get("factIds")), card_event.get("factIds"))
    if card_event.get("factCards"):
        card = card_event["factCards"][0]
        check("卡片字段 id/factId/factType/value/evidence/status/actions",
              {"id", "factId", "factType", "value", "evidence", "status", "actions"} <= set(card), sorted(card))
    bmi_events = []
    for fact_id in card_event.get("factIds", []):
        confirmed = api.body(f"{s}/facts/{fact_id}", {"action": "confirm"})
        bmi_events += [e for e in confirmed.get("events", []) if e.get("type") == "BMI_REPORT"]
    check("BMI 整场只播报一次（随最后一张确认卡返回）", len(bmi_events) == 1,
          [e.get("text") for e in bmi_events])
    if bmi_events:
        check("BMI payload 含 text 与 {bmi,label}",
              isinstance(bmi_events[0].get("text"), str)
              and {"bmi", "label"} <= set(bmi_events[0].get("bmi", {})),
              {"text": bmi_events[0].get("text"), "bmi": bmi_events[0].get("bmi")})

    status, nq = api.get(s + "/next-question")
    check("BMI 后回题库主干，必答安全门题未被绕过",
          nq.get("type") == "question" and nq["question"]["id"] in {"NQ-005", "NQ-006"},
          nq.get("question", {}).get("id"))
    check("question 类型：question/skip/entryPoints 在顶层",
          {"question", "skip", "entryPoints"} <= set(nq), sorted(nq))
    check("题目字段按定义裁剪（不保证八个键全在）",
          {"id", "text", "answerType", "required"} <= set(nq["question"]), sorted(nq["question"]))
    event = next((e for e in nq["events"] if e.get("type") == "ASSESSMENT_QUESTION"), {})
    check("selectionSource 在事件上而非响应顶层",
          event.get("selectionSource") == "stage_question_bank" and "selectionSource" not in nq,
          event.get("selectionSource"))

    # ---- stage-options 只读 ----
    status, before = api.get(s)
    status, options = api.get(s + "/stage-options")
    check("stage-options 返回 stage/intro/questions 且最多 3 题",
          status == 200 and {"stage", "intro", "questions"} <= set(options) and len(options["questions"]) <= 3,
          {"stage": options.get("stage"), "n": len(options.get("questions", []))})
    status, after = api.get(s)
    check("stage-options 不推进 SOP（stage/status 不变）",
          (after["stage"], after["status"]) == (before["stage"], before["status"]),
          (after["stage"], after["status"]))

    # ---- 阶段开场白与话题追问语义 ----
    for _ in range(6):
        status, current = api.get(s)
        if current["stage"] != "basic_info":
            break
        status, nq = api.get(s + "/next-question")
        if nq.get("type") == "question":
            question = nq["question"]
            value = "none" if question.get("answerType") == "single_choice" else None
            try:
                api.body(f"{s}/answers", {"questionId": question["id"], "value": value,
                                          "skipped": value is None and not question.get("required", True)})
            except RuntimeError as exc:
                check("必答不可跳过时给出可读拒绝", "422" in str(exc), str(exc)[:80])
                break
        else:
            status, advanced = api.post(f"{s}/advance", {"stage": current["stage"]})
            if status != 200:
                check("必答未完成时 advance 被拒（中文文案可直接展示）",
                      status == 422 and isinstance(advanced, dict) and "必答题" in str(advanced), advanced)
            break

    status, nq = api.get(s + "/next-question")
    awaiting = nq.get("awaiting", {})
    if awaiting.get("type") == "STAGE_OPENING":
        check("STAGE_OPENING 带布尔 offerOptions", isinstance(awaiting.get("offerOptions"), bool),
              awaiting.get("offerOptions"))
        result = api.say(s, "最近睡眠很差，入睡要一个多小时，白天没什么精神，想减体重")
        kinds = [e.get("type") for e in result["events"]]
        check("述说当轮不并发题卡（追问优先，守住单一交互）", "ASSESSMENT_QUESTION" not in kinds, kinds)
        reply = [a for a in result["analysisEvents"] if a["kind"] == "reply"]
        check("本轮产出 reply 气泡", bool(reply), reply[0]["message"][:60] if reply else result["analysisEvents"])
        blockings = [e.get("blocking") for e in result["events"] if e.get("type") == "STAGE_AWAITING"]
        check("STAGE_AWAITING 的 blocking 只可能是三种",
              all(b in {"topic_question", "extension_question", "narrative_request"} for b in blockings), blockings)

    # ---- 错误形态 ----
    status, payload = api.post(f"{s}/interpretations", {"inputId": "does-not-exist"})
    check("未知 inputId -> 422", status == 422, payload)
    status, payload = api.post(s + "/reports")
    check("SOP 未完成时 /reports -> 409（注意是英文，见文档 §10）", status == 409, payload)

    status, urgent = api.post(f"{s}/messages", {"message": "胸口好痛，喘不上气"})
    check("急症文本 -> blocked 且不再进入解析", status == 200 and urgent.get("blocked") is True,
          urgent.get("events"))
    status, _ = api.get(s + "/next-question")
    check("急症后 next-question -> 409", status == 409, status)

    status, payload = api.get(f"{COLLECTION}/00000000-0000-4000-8000-000000000000")
    check("陌生会话 -> 404 或 409 版本不符", status in (404, 409), payload)
    return report()


def report() -> int:
    failed = [label for label, ok, _ in _checks if not ok]
    for label, ok, evidence in _checks:
        print(("PASS " if ok else "FAIL ") + label + (f"  -> {evidence}" if evidence else ""))
    print()
    print(f"合计 {len(_checks)} 项，失败 {len(failed)} 项" + (f"：{'、'.join(failed)}" if failed else ""))
    print("结论：文档与实证一致" if not failed else "结论：以上条目需要修正文档或实现")
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default=os.getenv("AGENT_BASE_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--user-id", default="contract-verifier")
    parser.add_argument("--no-dialogue", action="store_true", help="跳过需要模型调用的断言")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    return run(Api(args.base, args.user_id), dialogue=not args.no_dialogue)


if __name__ == "__main__":
    raise SystemExit(main())
