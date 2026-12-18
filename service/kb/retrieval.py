from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


CORPUS_DIR = Path(__file__).resolve().parent / "corpus"
KB_FILES = {
    "nutrition": "nutrition.json",
    "medical": "medical.json",
    "drug": "drug.json",
    "particle": "particle.json",
}
DIMENSION_TERMS = {
    "baseline": ("营养", "基础", "身体指标", "baseline"),
    "eye": ("眼部", "眼", "eye"),
    "digestion": ("肠胃", "消化", "排便", "digestion"),
    "energy": ("精力", "体能", "疲劳", "energy"),
    "hair_nails": ("毛发", "头发", "指甲", "hair"),
    "sleep": ("睡眠", "失眠", "sleep"),
    "mood": ("情绪", "压力", "心情", "mood"),
    "bone_joint": ("骨骼", "关节", "bone"),
    "cardiometabolic": ("代谢", "心血管", "血糖", "血压", "cardiometabolic"),
    "female_health": ("女性", "月经", "生殖", "female"),
    "male_health": ("男性", "前列腺", "male"),
    "immune_aging": ("免疫", "机能", "抗衰", "immune"),
    "appearance": ("皮肤", "外观", "appearance"),
    "weight_management": ("体重", "减重", "weight"),
    "liver": ("肝脏", "饮酒", "liver"),
    "safety": ("过敏", "用药", "药物", "safety"),
}


class KnowledgeRetriever:
    def __init__(self, corpus_dir: Path = CORPUS_DIR):
        self.corpus_dir = corpus_dir
        self.entries: dict[str, list[dict[str, Any]]] = {}
        for kb_name, file_name in KB_FILES.items():
            path = corpus_dir / file_name
            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload.get("kb") != kb_name or not isinstance(payload.get("entries"), list):
                raise ValueError(f"Invalid knowledge corpus: {path}")
            self.entries[kb_name] = payload["entries"]

    @staticmethod
    def _tokens(text: str) -> set[str]:
        # 中文按二字滑窗切分，避免长句被切成整段后再无交集；英文/数字按词切分。
        folded = (text or "").casefold()
        tokens = set(re.findall(r"[a-z0-9_-]+", folded))
        for run in re.findall(r"[\u4e00-\u9fff]+", folded):
            if len(run) == 1:
                tokens.add(run)
            else:
                tokens.update(run[i:i + 2] for i in range(len(run) - 1))
        return tokens

    def search(self, query: str, kb_names: tuple[str, ...] | None = None, top_k: int = 4, *, require_keyword: bool = False) -> list[dict[str, Any]]:
        names = kb_names or tuple(KB_FILES)
        query_tokens = self._tokens(query)
        folded = query.casefold()
        ranked = []
        for kb_name in names:
            for entry in self.entries.get(kb_name, []):
                keyword_matches = sum(self._matches_keyword(keyword, folded) for keyword in entry.get("keywords", [])) if require_keyword else 0
                if require_keyword and (not keyword_matches or entry.get("synthetic")):
                    continue
                searchable = " ".join([
                    entry.get("title", ""), entry.get("text", ""),
                    " ".join(entry.get("dimensions", [])),
                    " ".join(entry.get("keywords", [])),
                ])
                tokens = self._tokens(searchable)
                score = len(query_tokens & tokens) + 10 * keyword_matches
                if score:
                    ranked.append((score, kb_name, entry))
        ranked.sort(key=lambda item: (-item[0], item[1], item[2]["id"]))
        return [
            {
                "kb": kb_name,
                **entry,
                "retrievalScore": score,
            }
            for score, kb_name, entry in ranked[:top_k]
        ]

    @staticmethod
    def _matches_keyword(keyword: str, query: str) -> bool:
        keyword = keyword.strip().casefold()
        if not keyword:
            return False
        if keyword.isascii():
            return bool(re.search(r'(?<![a-z0-9])' + re.escape(keyword) + r'(?![a-z0-9])', query))
        return keyword in query

    def evidence_for_dimension(self, dimension: str, label: str, risk_reason: str) -> list[dict[str, Any]]:
        terms = DIMENSION_TERMS.get(dimension, (dimension, label))
        query_tokens = self._tokens(" ".join((dimension, label, risk_reason, *terms)))
        ranked = []
        for kb_name, entries in self.entries.items():
            for entry in entries:
                entry_dimensions = entry.get("dimensions", [])
                if entry_dimensions and dimension not in entry_dimensions:
                    continue
                searchable = " ".join([
                    entry.get("title", ""), entry.get("text", ""),
                    " ".join(entry_dimensions), " ".join(entry.get("keywords", [])),
                ])
                score = len(query_tokens & self._tokens(searchable))
                if dimension in entry_dimensions:
                    score += 5
                if score:
                    ranked.append((score, kb_name, entry))
        ranked.sort(key=lambda item: (-item[0], item[1], item[2]["id"]))
        return [
            {"kb": kb_name, **entry, "retrievalScore": score}
            for score, kb_name, entry in ranked[:8]
        ]

    @staticmethod
    def to_citation(entry: dict[str, Any]) -> dict[str, str]:
        return {
            "kb": entry["kb"],
            "sourceId": entry["id"],
            "title": entry["title"],
            "reviewStatus": entry["reviewStatus"],
        }
