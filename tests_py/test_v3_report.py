from service.engines.v3_report import composite_score, enrich_questionnaire_results, load_copy


def scored(number, level, **extra):
    return {"questionNumber": number, "status": "scored", "level": level,
            "rawScore": 1, "unit": "分", "levelMeaning": "关注度", **extra}


def test_every_scored_question_gets_reading_advice_and_sources():
    results = enrich_questionnaire_results([
        scored(10, "high"),
        scored(20, "medium"),
        scored(35, "low"),
    ])
    for item in results:
        interpretation = item["interpretation"]
        assert interpretation["reading"]
        assert interpretation["advice"]
        assert interpretation["label"]
    eye = results[0]["interpretation"]
    assert eye["dimension"] == "eye"
    assert {source["sourceId"] for source in eye["knowledge"]} == {"NUT-004", "NUT-005"}
    assert all(source["title"] for source in eye["knowledge"])


def test_split_question_attaches_interpretation_per_part():
    results = enrich_questionnaire_results([{
        "questionNumber": 12, "status": "scored",
        "dimensions": {"hair": scored(12, "medium"), "nail": scored(12, "low")},
    }])
    hair = results[0]["dimensions"]["hair"]["interpretation"]
    nail = results[0]["dimensions"]["nail"]["interpretation"]
    assert hair["label"] == "头发关注" and nail["label"] == "指甲关注"
    assert hair["reading"] != nail["reading"]


def test_unscored_and_unknown_questions_are_left_alone():
    results = enrich_questionnaire_results([
        {"questionNumber": 10, "status": "not_scored", "level": None},
        {"questionNumber": 99, "status": "scored", "level": "high"},
    ])
    assert all("interpretation" not in item for item in results)


def test_composite_score_uses_level_points():
    high = composite_score([scored(number, "high") for number in (10, 20, 32)])
    low = composite_score([scored(number, "low") for number in (10, 20, 32)])
    assert high["value"] == 30 and high["status"] == "scored"
    assert low["value"] == 100
    assert high["levelLabel"] == "需关注" and low["levelLabel"] == "良好"
    assert high["reviewStatus"] == load_copy()["reviewStatus"]


def test_composite_score_excludes_activity_questions():
    result = composite_score([scored(19, "high"), scored(22, "low"), scored(20, "low")])
    assert result["value"] == 100
    assert "1 项" in result["reason"] or "2 项" in result["reason"]


def test_composite_score_averages_split_question_and_skips_missing():
    result = composite_score([
        {"questionNumber": 12, "status": "scored",
         "dimensions": {"hair": scored(12, "low"), "nail": scored(12, "high")}},
        {"questionNumber": 20, "status": "not_scored", "level": None},
    ])
    assert result["value"] == 65
    assert result["levelLabel"] == "需关注"


def test_composite_score_returns_none_without_scored_questions():
    assert composite_score([{"questionNumber": 20, "status": "not_scored"}]) is None
    assert composite_score([]) is None


def test_dimension_status_marks_unscored_needs_as_need_only():
    from service.engines.v3_report import build_dimension_status

    class Bank:
        data = {"needs": [{"key": "eyes", "label": "眼部"}, {"key": "skin", "label": "皮肤"}]}
        questions = [{"sourceNumber": 10, "needKey": "eyes"}]

    session = {"profile": {"need_eyes": "yes", "need_skin": "yes"}}
    rows = build_dimension_status(Bank(), session,
                                  [{"questionNumber": 10, "status": "scored", "level": "high"}])
    assert rows == [
        {"key": "eyes", "label": "眼部", "level": "high", "status": "scored"},
        {"key": "skin", "label": "皮肤", "level": None, "status": "need_only"},
    ]


def test_v3_report_contains_score_interpretations_and_no_empty_dimension_map():
    from service.engines.formal_profile import finalize_formal_report
    from tests_py.test_v3 import prepared, walk

    bank, session = prepared()
    needs = {field["key"]: "no" for field in bank.question("FQ-008")["inputs"]}
    needs.update({"eyes": "yes", "sleep": "yes", "joints": "yes"})
    walk(bank, session, {
        8: needs,
        10: ["畏光", "干涩", "异物感", "眼痛眼酸"],
        20: ["睡眠问题已经对生活造成影响"],
        35: ["1", "2", "4"],
    })
    session["optionalDietDecision"] = "skipped"
    session["confirmedProfileRevision"] = bank.profile_library(session)["revision"]
    report = finalize_formal_report(session, bank)

    assert report["dimensionRiskMap"] == []
    assert report["nutritionScore"]["status"] == "scored"
    assert 0 <= report["nutritionScore"]["value"] <= 100
    assert report["nutritionScore"]["levelLabel"] in {"良好", "一般", "需关注"}
    status = {item["key"]: item for item in report["dimensionStatus"]}
    assert report["dimensionStatus"]
    assert all(item["status"] == "scored" and item["level"] for item in report["dimensionStatus"])
    assert status["eyes"]["level"] == "high"
    assert status["joints"]["level"] == "high"
    assert "skin" not in status and "aging" not in status
    for item in report["questionnaireResults"]:
        if item.get("status") == "scored":
            assert item["interpretation"]["advice"]

    final = report["finalReport"]
    assert final["headline"] and final["disclaimer"]
    assert final["summary"]
    sections = {item["key"]: item for item in final["sections"]}
    assert set(sections) == {"eyes", "sleep", "joints"}
    eye = sections["eyes"]
    assert eye["level"] == "high" and eye["levelLabel"] == "高关注"
    assert eye["answers"] and eye["answers"][0]["label"] == "眼部不适表现"
    assert eye["knowledge"] and all(item["text"] for item in eye["knowledge"])
    assert {"NUT-004", "NUT-005"} & {item["id"] for item in eye["knowledge"]}
    assert eye["advice"]
    assert all(item["id"].startswith("NUT-") for item in eye["knowledge"])


def test_final_report_shows_needs_without_scores_as_recorded_only():
    from service.engines.formal_profile import finalize_formal_report
    from tests_py.test_v3 import prepared, walk

    bank, session = prepared()
    needs = {field["key"]: "no" for field in bank.question("FQ-008")["inputs"]}
    needs.update({"skin": "yes", "aging": "yes", "activity": "yes"})
    walk(bank, session, {8: needs})
    session["optionalDietDecision"] = "skipped"
    session["confirmedProfileRevision"] = bank.profile_library(session)["revision"]
    report = finalize_formal_report(session, bank)

    status = {item["key"]: item for item in report["dimensionStatus"]}
    assert status["skin"]["status"] == "need_only" and status["skin"]["level"] is None
    assert status["aging"]["status"] == "need_only"
    sections = {item["key"]: item for item in report["finalReport"]["sections"]}
    assert sections["skin"]["levelLabel"] == "已记录诉求"
    assert sections["skin"]["note"]
    assert sections["skin"]["knowledge"]
    assert not sections["skin"]["advice"]