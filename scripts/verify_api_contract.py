# -*- coding: utf-8 -*-
"""对照 docs/ai-api-contract.md 核验真实响应，防止文档与实现漂移。

用法：
    .\\.venv\\Scripts\\python.exe scripts\\verify_api_contract.py
    服务不在本机时：--base http://host:port

覆盖：文案外化静态判据（AST 扫 api.py + runtime.py，英文字面量与硬编码中文一律 FAIL）、
鉴权头、版本与状态机、开场序列事件、单一待答交互、确认卡与 BMI 一次播报、
题库题字段裁剪、stage-options 只读、STAGE_OPENING/STAGE_AWAITING 语义、
analysisEvents 白名单、thinkingTrace、急症前置、错误码形态与中文 detail、报告门槛。
每轮对话都会调模型，整场约 1-2 分钟并消耗额度；只想验协议与静态判据可加 --no-dialogue
跳过需要模型的断言。
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import pathlib
import re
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


CJK = re.compile(r"[\u4e00-\u9fff]")
ASCII_PHRASE = re.compile(r"[A-Za-z]{4,}(?:\s+[A-Za-z]{4,}){2,}")


PENDING_INTERACTION = {"ASSESSMENT_QUESTION", "STAGE_AWAITING", "FACT_CONFIRMATION_REQUIRED",
                       "STAGE_OPENING", "OPENING_INTRO", "OPENING_NAME_INPUT", "OPENING_SEX",
                       "OPENING_PROFILE_ASK", "BMI_REPORT", "REPORT_PENDING"}


def pending_interactions(events: list[dict]) -> list[str]:
    """本轮同时递给用户的交互项。铁律是「只有一个待答交互」，不是「必须先追问」——
    模型判定话题已问够时直接给题卡同样合规，所以只能数数量，不能指定种类。"""
    return [event.get("type") for event in events or [] if event.get("type") in PENDING_INTERACTION]


def readable_chinese(detail: object) -> bool:
    """业务错误必须是可直接展示的中文整句，且不得漏出英文句式。"""
    return (isinstance(detail, str) and bool(CJK.search(detail))
            and not ASCII_PHRASE.search(detail))


AUDITED_FILES = ("service/api.py", "service/sop/runtime.py")


def audit_error_strings() -> tuple[int, int, set, list]:
    """静态判据：用户可见文案只能来自 persona_error(...)。

    覆盖两条出口，缺一不可：
      1. `HTTPException(状态, 文案)` —— 直接返回给前端的 detail；
      2. `raise ValueError(文案)` —— 会被端点用 `str(exc)` 透传成 detail。
    只看第 1 类曾漏掉 3 条英文 inputId 文案；只看 api.py 又会漏掉报告步骤在
    runtime.py 里抛的校验错误，所以两个文件一起扫。
    任何英文字面量、以及「中文但写死在代码里」的文案，都算违规。
    """
    root = pathlib.Path(__file__).resolve().parents[1]
    sites = externalized = 0
    used_keys: set = set()
    offenders = []
    for relative in AUDITED_FILES:
        tree = ast.parse((root / relative).read_text(encoding="utf-8"))

        def inspect(lineno: int, argument, kind: str, where: str) -> None:
            nonlocal externalized
            if isinstance(argument, ast.Call) and getattr(argument.func, "id", "") == "persona_error":
                externalized += 1
                if argument.args and isinstance(argument.args[0], ast.Constant):
                    used_keys.add(argument.args[0].value)
                return
            text = argument.value if isinstance(argument, ast.Constant) else None
            if isinstance(text, str) and re.search(r"[\u4e00-\u9fff]", text):
                offenders.append([where, lineno, kind, "中文但仍硬编码，须进 errors 表"])
                return
            offenders.append([where, lineno, kind,
                              (text if isinstance(text, str) else ast.unparse(argument))[:56]])

        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "HTTPException":
                sites += 1
                if len(node.args) < 2:
                    offenders.append([relative, node.lineno, "HTTPException", "缺少文案参数"])
                    continue
                argument = node.args[1]
                if isinstance(argument, ast.Call) and ast.unparse(argument) == "str(exc)":
                    continue  # 引擎已用 persona_error 出中文，透传即合规
                inspect(node.lineno, argument, "HTTPException", relative)
            elif isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) \
                    and getattr(node.exc.func, "id", "") == "ValueError":
                sites += 1
                inspect(node.lineno, node.exc.args[0] if node.exc.args else None, "ValueError", relative)
    return sites, externalized, used_keys, offenders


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

    # ---- 文案外化的静态判据（不依赖服务存活，--no-dialogue 也跑）----
    sites, externalized, used_keys, offenders = audit_error_strings()
    check("api.py 的用户可见文案零硬编码（HTTPException 与就地 ValueError 都只允许 persona_error）",
          sites > 0 and not offenders,
          f"{sites} 个文案出口：{externalized} 走 persona_error，残留 {offenders}")

    persona = json.loads((pathlib.Path(__file__).resolve().parents[1]
                          / "service" / "data" / "persona.json").read_text(encoding="utf-8"))
    errors, labels = persona["errors"], persona["templates"].get("sessionStatusLabels", {})
    check("persona.errors 全部为非空中文整句",
          errors and all(isinstance(v, str) and CJK.search(v) for v in errors.values()),
          {"条数": len(errors), "非中文": [k for k, v in errors.items() if not CJK.search(str(v))]})
    check("五个会话状态都有中文标签",
          {"consent_pending", "consent_declined", "collecting", "report_ready",
           "blocked_for_urgent_care"} <= set(labels), labels)
    check("api.py 引用的每个 errors key 都真的在表里（否则运行期 KeyError）",
          used_keys and used_keys <= set(errors),
          {"引用": len(used_keys), "缺条目": sorted(used_keys - set(errors))})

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

    # ---- 会话状态的中文标签真的进了错误文案 ----
    pending = api.body(COLLECTION, {})
    status, blocked = api.get(f"{COLLECTION}/{pending['id']}/next-question")
    detail = blocked.get("detail") if isinstance(blocked, dict) else blocked
    check("未授权会话取题 -> 409 且 detail 是可展示的中文",
          status == 409 and readable_chinese(detail), detail)
    check("错误文案用中文状态名而非内部枚举 consent_pending",
          isinstance(detail, str) and "待授权" in detail and "consent_pending" not in detail, detail)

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
    status, again = api.post(s + "/consent", {"granted": True})
    check("重复 consent -> 409 且 detail 为中文",
          status == 409 and readable_chinese(again.get("detail") if isinstance(again, dict) else again), again)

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
    check("OPENING_PROFILE_ASK 带称呼且本轮仍只递一个交互",
          "女士" in ask.get("text", "")
          and len(pending_interactions(result["events"])) == 1,
          {"text": ask.get("text"), "交互": pending_interactions(result["events"])})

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
    question = nq.get("question", {}) if isinstance(nq, dict) else {}
    check("BMI 后回题库主干，必答安全门题未被绕过",
          nq.get("type") == "question" and question.get("id") in {"NQ-005", "NQ-006"},
          {"type": nq.get("type"), "question": question.get("id"),
           "awaiting": (nq.get("awaiting") or {}).get("type")})
    check("question 类型：question/skip/entryPoints 在顶层",
          {"question", "skip", "entryPoints"} <= set(nq), sorted(nq))
    check("题目字段按定义裁剪（不保证八个键全在）",
          {"id", "text", "answerType", "required"} <= set(question), sorted(question))
    event = next((e for e in nq.get("events", []) if e.get("type") == "ASSESSMENT_QUESTION"), {})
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
                check("必答不可跳过时给出中文拒绝文案", "422" in str(exc) and bool(CJK.search(str(exc))), str(exc)[:80])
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
        check("述说当轮仍只递一个待答交互（追问或题卡二选一，模型判定决定种类）",
              len(pending_interactions(result["events"])) <= 1,
              {"交互": pending_interactions(result["events"]),
               "blocking": [e.get("blocking") for e in result["events"] if e.get("type") == "STAGE_AWAITING"]})
        reply = [a for a in result["analysisEvents"] if a["kind"] == "reply"]
        check("本轮产出 reply 气泡", bool(reply), reply[0]["message"][:60] if reply else result["analysisEvents"])
        blockings = [e.get("blocking") for e in result["events"] if e.get("type") == "STAGE_AWAITING"]
        check("STAGE_AWAITING 的 blocking 只可能是三种",
              all(b in {"topic_question", "extension_question", "narrative_request"} for b in blockings), blockings)

    # ---- 错误形态 ----
    status, payload = api.post(f"{s}/interpretations", {"inputId": "does-not-exist"})
    detail = payload.get("detail") if isinstance(payload, dict) else payload
    check("未知 inputId -> 422 且引擎透传中文文案", status == 422 and readable_chinese(detail), detail)
    status, payload = api.post(s + "/reports")
    detail = payload.get("detail") if isinstance(payload, dict) else payload
    check("SOP 未完成时 /reports -> 409 且 detail 为中文", status == 409 and readable_chinese(detail), detail)

    status, urgent = api.post(f"{s}/messages", {"message": "胸口好痛，喘不上气"})
    check("急症文本 -> blocked 且不再进入解析", status == 200 and urgent.get("blocked") is True,
          urgent.get("events"))
    status, blocked = api.get(s + "/next-question")
    detail = blocked.get("detail") if isinstance(blocked, dict) else blocked
    check("急症后 next-question -> 409，且用中文状态名「已因健康风险暂停」",
          status == 409 and readable_chinese(detail) and "已因健康风险暂停" in str(detail)
          and "blocked_for_urgent_care" not in str(detail), detail)

    status, payload = api.get(f"{COLLECTION}/00000000-0000-4000-8000-000000000000")
    detail = payload.get("detail") if isinstance(payload, dict) else payload
    check("陌生会话 -> 404 且 detail 为中文", status == 404 and readable_chinese(detail),
          {"status": status, "detail": detail})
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
