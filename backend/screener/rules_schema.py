"""规则标准 hash 工具。

2026-12-16 简化：freeform 标准翻译（LLM 输出契约 + validate_rules + RULES_JSON_SCHEMA）
已随 LLM 退役删除，本模块只保留仍在用的 `hash_criteria`（run.criteria_hash 计算）。
"""

from __future__ import annotations


def hash_criteria(text: str) -> str:
    """标准文档 hash（sha256 前 16 位）— run 的标准指纹。"""
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
