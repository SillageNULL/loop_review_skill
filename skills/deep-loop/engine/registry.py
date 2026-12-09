# -*- coding: utf-8 -*-
"""
Deep Loop v2.0 — 审查维度管理系统（engine/registry.py）

支持：
  - 加载并校验 dimensions/*.json（支持 ID 或中文别名解析，如“正确性” -> fact）
  - list / show / validate / add / edit / remove 维度配置，无需修改核心引擎代码
"""
from __future__ import annotations

import json
import pathlib
import re
from typing import Any

SKILL_ROOT = pathlib.Path(__file__).resolve().parent.parent
DIMENSIONS_DIR = SKILL_ROOT / "dimensions"
PROMPTS_DIR = DIMENSIONS_DIR / "prompts"

VALID_GRANULARITIES = ("sentence", "paragraph", "section", "chapter")
VALID_STANCES = ("neutral", "interrogative")
VALID_TOOL_EVIDENCE = ("image_read_if_present", "python_calc_if_math")
VALID_CANARY_PROFILES = ("none", "factual_subtle", "structural_misfit")
VALID_GATES = ("convention_gate", "regression_gate", "compression_gate", "readability_gate")


def validate_dimension_obj(obj: dict[str, Any], dims_dir: pathlib.Path = DIMENSIONS_DIR) -> list[str]:
    """校验维度配置字典，返回错误列表（空列表表示合法）。"""
    errs: list[str] = []
    if not isinstance(obj, dict):
        return ["维度配置必须是 JSON 对象"]

    required = (
        "id", "name", "aliases", "description", "granularity",
        "chunk_size", "review_stance", "allow_outline_edit",
        "prompt_file", "guards", "gates",
    )
    for k in required:
        if k not in obj:
            errs.append(f"缺少必填字段: {k}")
    if errs:
        return errs

    dim_id = str(obj["id"])
    if not re.match(r"^[a-z][a-z0-9_]{1,31}$", dim_id):
        errs.append(f"非法 id={dim_id!r}（仅允许小写字母开头 + 字母数字下划线，长度 2~32）")
    if obj["granularity"] not in VALID_GRANULARITIES:
        errs.append(f"非法 granularity={obj['granularity']!r}，可选: {VALID_GRANULARITIES}")
    if not isinstance(obj["chunk_size"], int) or not (1 <= obj["chunk_size"] <= 100):
        errs.append(f"非法 chunk_size={obj['chunk_size']!r}（须为 1~100 整数）")
    if obj["review_stance"] not in VALID_STANCES:
        errs.append(f"非法 review_stance={obj['review_stance']!r}，可选: {VALID_STANCES}")
    if not isinstance(obj["allow_outline_edit"], bool):
        errs.append("allow_outline_edit 必须是布尔值")

    prompt_p = dims_dir / str(obj["prompt_file"])
    if not prompt_p.exists():
        errs.append(f"prompt_file 不存在: {prompt_p}")

    guards = obj["guards"]
    if not isinstance(guards, dict):
        errs.append("guards 必须是对象")
    else:
        for bkey in ("require_fresh_subagent", "blind_sanitize", "require_same_model", "require_thinking", "require_global_read"):
            if not isinstance(guards.get(bkey), bool):
                errs.append(f"guards.{bkey} 必须是布尔值")
        for ev in guards.get("require_tool_evidence", []):
            if ev not in VALID_TOOL_EVIDENCE:
                errs.append(f"非法 guards.require_tool_evidence 项: {ev!r}")
        canary = guards.get("canary")
        if not isinstance(canary, dict):
            errs.append("guards.canary 必须是对象")
        else:
            if not isinstance(canary.get("enabled"), bool):
                errs.append("guards.canary.enabled 必须是布尔值")
            if not isinstance(canary.get("count"), int) or not (0 <= canary["count"] <= 5):
                errs.append("guards.canary.count 须为 0~5 整数")
            if canary.get("profile") not in VALID_CANARY_PROFILES:
                errs.append(f"非法 guards.canary.profile={canary.get('profile')!r}")

    gates = obj["gates"]
    if not isinstance(gates, list):
        errs.append("gates 必须是数组")
    else:
        for g in gates:
            if g not in VALID_GATES:
                errs.append(f"非法门禁名: {g!r}，可选: {VALID_GATES}")

    return errs


def load_all_dimensions(dims_dir: pathlib.Path = DIMENSIONS_DIR) -> dict[str, dict[str, Any]]:
    """加载全部维度配置并附加 prompt_text 与 source_path。"""
    dims: dict[str, dict[str, Any]] = {}
    if not dims_dir.exists():
        return dims
    for p in sorted(dims_dir.glob("*.json")):
        if p.name.startswith("_"):
            continue
        obj = json.loads(p.read_text(encoding="utf-8"))
        errs = validate_dimension_obj(obj, dims_dir)
        if errs:
            raise ValueError(f"维度配置 {p.name} 校验失败: {'; '.join(errs)}")
        prompt_path = dims_dir / obj["prompt_file"]
        obj["_source_path"] = str(p)
        obj["_prompt_path"] = str(prompt_path)
        obj["_prompt_text"] = prompt_path.read_text(encoding="utf-8")
        dims[obj["id"]] = obj
    return dims


def resolve_dimension(name_or_alias: str, dims_dir: pathlib.Path = DIMENSIONS_DIR) -> dict[str, Any]:
    """按维度 ID、中文名或别名模糊匹配维度配置。"""
    dims = load_all_dimensions(dims_dir)
    key = name_or_alias.strip().lower()
    if key in dims:
        return dims[key]
    for dim in dims.values():
        if dim["name"].strip().lower() == key:
            return dim
        for al in dim.get("aliases", []):
            if str(al).strip().lower() == key:
                return dim
    for dim in dims.values():
        if key in dim["name"].lower() or any(key in str(al).lower() for al in dim.get("aliases", [])):
            return dim
    avail = ", ".join(f"{d['id']}({d['name']})" for d in dims.values())
    raise KeyError(f"未找到审查维度 {name_or_alias!r}。当前可用: {avail}")


def upsert_dimension(
    dim_obj: dict[str, Any],
    prompt_text: str | None = None,
    dims_dir: pathlib.Path = DIMENSIONS_DIR,
) -> pathlib.Path:
    """新增或修改一个审查维度，并同步写出 Prompt 文件与硬校验。"""
    dims_dir.mkdir(parents=True, exist_ok=True)
    dim_id = str(dim_obj["id"]).strip()
    if not dim_obj.get("prompt_file"):
        dim_obj["prompt_file"] = f"prompts/{dim_id}.md"
    prompt_path = dims_dir / dim_obj["prompt_file"]
    if prompt_text is not None:
        prompt_path.parent.mkdir(parents=True, exist_ok=True)
        prompt_path.write_text(prompt_text, encoding="utf-8")
    errs = validate_dimension_obj(dim_obj, dims_dir)
    if errs:
        raise ValueError(f"维度配置不合法，已拒绝写入: {'; '.join(errs)}")
    out_path = dims_dir / f"{dim_id}.json"
    clean_obj = {k: v for k, v in dim_obj.items() if not k.startswith("_")}
    out_path.write_text(json.dumps(clean_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out_path


def remove_dimension(dim_id: str, dims_dir: pathlib.Path = DIMENSIONS_DIR, remove_prompt: bool = False) -> bool:
    """删除指定维度配置（可选连带删除 Prompt 文件）。"""
    cfg_path = dims_dir / f"{dim_id}.json"
    if not cfg_path.exists():
        return False
    obj = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg_path.unlink()
    if remove_prompt and obj.get("prompt_file"):
        pp = dims_dir / obj["prompt_file"]
        if pp.exists():
            pp.unlink()
    return True
