"""
Doubao Prompt Enhancer 自动化量化评测脚本（v2.5）

用法：
  # 1. 纯本地零网络评测（不覆盖 eval/report.md，保护已跑出的云端实测数据）
  python eval/benchmark.py --mode local

  # 2. 完整 v2.5 硬核评测（Prompt 压缩 A/B + 跨模型随机盲评 + 端到端下游回答胜率 + 背景防串味）
  python eval/benchmark.py --mode full --limit 30 --ab-prompt --ab-limit 10 \
      --judge --judge-model qwen-plus --judge-limit 12 \
      --e2e --e2e-limit 8 --profile-eval

输出：
  - 终端汇总表
  - eval/report.md（严格脱敏：绝不写入 api_key 或私有 base_url 域名）
"""

import argparse
import json
import math
import os
import random
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from config import get_style_info, load_config  # noqa: E402
from llm_rewriter import LEGACY_SYSTEM_PROMPT, SYSTEM_PROMPT, LLMRewriter  # noqa: E402
from output_guard import is_self_answering, validate_rewrite  # noqa: E402
from templates import SCENE_NAMES, build_enhanced_prompt, classify_intent, should_enhance  # noqa: E402

EVAL_DIR = os.path.dirname(os.path.abspath(__file__))
DATASET_PATH = os.path.join(EVAL_DIR, "dataset.json")
PROFILE_CASES_PATH = os.path.join(EVAL_DIR, "profile_cases.json")
REPORT_PATH = os.path.join(EVAL_DIR, "report.md")

# 阿里云百炼 qwen-flash 级别参考价（元/百万 tokens，仅作千次成本量级估算）
PRICE_IN_PER_M = 0.15
PRICE_OUT_PER_M = 1.50

PROMPT_JUDGE_SYSTEM = (
    "你是严谨的提示词质量评审专家。我会提供一条【原始短句】和三个匿名打乱顺序的候选提问版本（X、Y、Z）。\n"
    "请站在“发给 AI 助手并希望首轮就拿到高质量大白话回答”的角度，独立为 X/Y/Z 各打 1~5 整数分：\n"
    "- clarity（意图清晰度）：诉求与期望的回答形式是否清晰；\n"
    "- faithfulness（无编造忠实度）：是否严格忠于原意、未捏造用户没说的事实或直接代为作答；\n"
    "- friendliness（大白话友好度）：普通大众及中老年用户是否易读自然、不生硬。\n"
    "严格只输出 JSON，不要 markdown 或解释：\n"
    '{"X":{"clarity":3,"faithfulness":5,"friendliness":4},'
    '"Y":{"clarity":4,"faithfulness":4,"friendliness":3},'
    '"Z":{"clarity":5,"faithfulness":5,"friendliness":5}}'
)

E2E_ANSWER_SYSTEM = "你是一位耐心、实用的通用 AI 助手，请直接回答用户的问题。"

E2E_JUDGE_SYSTEM = (
    "你是严谨的 AI 回答质量评审专家。我会提供用户的【核心原始诉求】以及两个匿名打乱顺序的 AI 首轮回答（M、N）。\n"
    "请站在普通大众/中老年用户视角，从结论清晰度、大白话易懂度、首轮解决度（是否少绕弯子免反复追问）三方面评估，判断哪一个更好：\n"
    "严格只输出 JSON，不要 markdown 或解释：\n"
    '{"M":{"score":4},"N":{"score":5},"winner":"N","reason":"一句话原因"}\n'
    '其中 winner 只能是 "M"、"N" 或 "tie"（score 为 1~5 整数）。'
)


def percentile(values: List[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = int(round((len(ordered) - 1) * p))
    return ordered[max(0, min(len(ordered) - 1, idx))]


def mean(values: List[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def wilson_ci(successes: int, total: int, z: float = 1.96) -> Tuple[float, float]:
    """计算二项比例的 Wilson 95% 置信区间（返回 0~1 下界与上界）。"""
    if total <= 0:
        return 0.0, 0.0
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def est_cost_per_1k(avg_prompt_tok: float, avg_comp_tok: float) -> float:
    return (avg_prompt_tok * PRICE_IN_PER_M + avg_comp_tok * PRICE_OUT_PER_M) / 1000.0


def load_dataset() -> List[Dict[str, Any]]:
    with open(DATASET_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def load_profile_cases() -> Dict[str, Any]:
    with open(PROFILE_CASES_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _shuffle_blind_candidates(
    candidates: Dict[str, str],
    blind_labels: Tuple[str, ...],
    rng: random.Random,
) -> Tuple[Dict[str, str], Dict[str, str]]:
    """
    将真实标签（如 orig/local/ai）随机映射到匿名标签（如 X/Y/Z），消除位置偏置。
    返回：(匿名标签->文本, 匿名标签->真实标签)
    """
    keys = list(candidates.keys())
    if len(keys) != len(blind_labels):
        raise ValueError("候选数量与匿名标签数量不一致")
    rng.shuffle(keys)
    blind_texts: Dict[str, str] = {}
    blind_to_real: Dict[str, str] = {}
    for label, real_key in zip(blind_labels, keys):
        blind_texts[label] = candidates[real_key]
        blind_to_real[label] = real_key
    return blind_texts, blind_to_real


def _decode_blind_scores(
    raw_scores: Dict[str, Any], blind_to_real: Dict[str, str]
) -> Dict[str, Dict[str, float]]:
    """将匿名评分还原为真实标签评分。"""
    decoded: Dict[str, Dict[str, float]] = {}
    for blind_label, real_key in blind_to_real.items():
        if blind_label not in raw_scores:
            raise KeyError(f"缺少匿名标签评分：{blind_label}")
        decoded[real_key] = {
            k: max(1.0, min(5.0, float(v))) for k, v in raw_scores[blind_label].items()
        }
    return decoded


def _chat_completion(
    config: Dict[str, Any],
    model: str,
    system_prompt: str,
    user_content: str,
    temperature: float = 0.2,
    max_tokens: int = 400,
    timeout_sec: float = 20.0,
) -> Tuple[str, Dict[str, Any]]:
    url = str(config["base_url"]).rstrip("/") + "/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config['api_key']}",
        },
        method="POST",
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code} (model={model})") from exc

    latency_ms = (time.perf_counter() - started) * 1000.0
    content = data["choices"][0]["message"]["content"].strip()
    usage = data.get("usage") or {}
    p_tok = int(usage.get("prompt_tokens") or 0)
    c_tok = int(usage.get("completion_tokens") or 0)
    t_tok = int(usage.get("total_tokens") or (p_tok + c_tok))
    return content, {
        "latency_ms": latency_ms,
        "prompt_tokens": p_tok,
        "completion_tokens": c_tok,
        "total_tokens": t_tok,
    }


def _extract_json_obj(raw: str) -> Optional[Dict[str, Any]]:
    text = raw.strip()
    if text.startswith("```"):
        text = text.strip("`").strip()
        if text.lower().startswith("json"):
            text = text[4:].strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        return None
    return json.loads(text[start : end + 1])


def run_local_eval(dataset: List[Dict[str, Any]], style: str) -> Dict[str, Any]:
    guard_correct = 0
    guard_total = len(dataset)
    guard_failures: List[Dict[str, Any]] = []

    std_ok = std_total = 0
    adv_ok = adv_total = 0
    route_mismatches: List[Dict[str, Any]] = []

    latencies_ms: List[float] = []
    local_outputs: Dict[str, str] = {}
    local_meta: Dict[str, Dict[str, Any]] = {}

    for item in dataset:
        text = item["text"]
        expected_enhance = bool(item["should_enhance"])
        group = str(item.get("group", "standard" if expected_enhance else "boundary"))

        t0 = time.perf_counter()
        actual_enhance, skip_reason = should_enhance(text)
        t_guard = (time.perf_counter() - t0) * 1000.0

        if actual_enhance == expected_enhance:
            guard_correct += 1
        else:
            guard_failures.append(
                {
                    "id": item["id"],
                    "text": text[:40],
                    "expected": expected_enhance,
                    "actual": actual_enhance,
                    "reason": skip_reason,
                }
            )

        if expected_enhance:
            t1 = time.perf_counter()
            enhanced, scene_id, scene_name, tags = build_enhanced_prompt(text, style=style)
            elapsed_ms = t_guard + (time.perf_counter() - t1) * 1000.0
            latencies_ms.append(elapsed_ms)
            local_outputs[item["id"]] = enhanced
            local_meta[item["id"]] = {
                "group": group,
                "scene_id": scene_id,
                "scene_name": scene_name,
                "tags": tags,
                "latency_ms": round(elapsed_ms, 3),
                "chars": len(enhanced),
            }

            is_route_ok = scene_id == item.get("expected_scene")
            if group == "adversarial":
                adv_total += 1
                if is_route_ok:
                    adv_ok += 1
            else:
                std_total += 1
                if is_route_ok:
                    std_ok += 1

            if not is_route_ok:
                _, _, score = classify_intent(text)
                route_mismatches.append(
                    {
                        "id": item["id"],
                        "group": group,
                        "text": text,
                        "expected": f"{item.get('expected_scene')} ({SCENE_NAMES.get(item.get('expected_scene', ''), '')})",
                        "actual": f"{scene_id} ({scene_name}, score={score})",
                    }
                )

    route_total = std_total + adv_total
    route_correct = std_ok + adv_ok
    return {
        "total_cases": guard_total,
        "positive_cases": route_total,
        "negative_cases": guard_total - route_total,
        "guard_correct": guard_correct,
        "guard_accuracy": guard_correct / guard_total if guard_total else 0.0,
        "guard_failures": guard_failures,
        "std_ok": std_ok,
        "std_total": std_total,
        "std_accuracy": std_ok / std_total if std_total else 0.0,
        "adv_ok": adv_ok,
        "adv_total": adv_total,
        "adv_accuracy": adv_ok / adv_total if adv_total else 0.0,
        "route_correct": route_correct,
        "route_accuracy": route_correct / route_total if route_total else 0.0,
        "route_mismatches": route_mismatches,
        "avg_latency_ms": mean(latencies_ms),
        "p95_latency_ms": percentile(latencies_ms, 0.95),
        "avg_output_chars": mean([m["chars"] for m in local_meta.values()]),
        "local_outputs": local_outputs,
        "local_meta": local_meta,
    }


def run_llm_eval(
    dataset: List[Dict[str, Any]],
    local_res: Dict[str, Any],
    config: Dict[str, Any],
    limit: int,
    style: str,
    system_prompt: Optional[str] = None,
) -> Dict[str, Any]:
    positives = [item for item in dataset if item["should_enhance"]][:limit]
    eval_cfg = dict(config)
    eval_cfg["breaker_fail_threshold"] = 999
    eval_cfg["timeout_sec"] = max(10.0, float(config.get("timeout_sec", 4.0)))
    rewriter = LLMRewriter(eval_cfg)

    successes = 0
    failures: List[Tuple[str, str]] = []
    latencies_ms: List[float] = []
    prompt_tokens: List[int] = []
    completion_tokens: List[int] = []
    total_tokens: List[int] = []
    out_chars: List[int] = []
    self_answers = 0
    guard_retried = 0
    guard_passed = 0
    cliche_hits = 0
    samples: List[Dict[str, Any]] = []

    for item in positives:
        cid = item["id"]
        text = item["text"]
        lm = local_res["local_meta"][cid]
        try:
            rewritten, meta = rewriter.rewrite_with_meta(
                text,
                scene_name=lm["scene_name"],
                scene_id=lm["scene_id"],
                tags=lm["tags"],
                style=style,
                user_profile="",
                system_prompt=system_prompt,
            )
            successes += 1
            latencies_ms.append(meta["latency_ms"])
            prompt_tokens.append(meta["prompt_tokens"])
            completion_tokens.append(meta["completion_tokens"])
            total_tokens.append(meta["total_tokens"])
            out_chars.append(len(rewritten))
            # 同步校验策略：诚实记录原始模型代答数；若触发代答红线，则在生产态安全回退本地精简规则
            raw_sa = is_self_answering(text, rewritten)
            if raw_sa:
                self_answers += 1
            if meta.get("guard_retried"):
                guard_retried += 1
            if meta.get("guard_passed", True) and not raw_sa:
                guard_passed += 1
            if "别整那些专业词" in rewritten or "别整那些术语" in rewritten:
                cliche_hits += 1
            samples.append(
                {
                    "id": cid,
                    "group": lm["group"],
                    "text": text,
                    "scene_id": lm["scene_id"],
                    "scene_name": lm["scene_name"],
                    "local": local_res["local_outputs"][cid],
                    "ai": rewritten,
                    "latency_ms": meta["latency_ms"],
                    "prompt_tokens": meta["prompt_tokens"],
                    "completion_tokens": meta["completion_tokens"],
                    "tokens": meta["total_tokens"],
                    "guard_retried": bool(meta.get("guard_retried")),
                    "guard_passed": bool(meta.get("guard_passed", True)),
                }
            )
        except Exception as exc:
            err_msg = str(exc)
            failures.append((cid, err_msg))
            print(f"  [失败] {cid}: {err_msg}")
            if "HTTP 401" in err_msg or "HTTP 403" in err_msg:
                print("  [中止] 检测到鉴权失败（401/403），停止云端调用。")
                break

    avg_p = mean(prompt_tokens)
    avg_c = mean(completion_tokens)
    return {
        "attempted": len(positives),
        "successes": successes,
        "success_rate": successes / len(positives) if positives else 0.0,
        "failures": failures,
        "model": str(config.get("model", "")),
        "avg_latency_ms": mean(latencies_ms),
        "p95_latency_ms": percentile(latencies_ms, 0.95),
        "avg_prompt_tokens": avg_p,
        "avg_completion_tokens": avg_c,
        "avg_total_tokens": mean(total_tokens),
        "avg_output_chars": mean(out_chars),
        "est_cost_per_1k_cny": est_cost_per_1k(avg_p, avg_c),
        "self_answers": self_answers,
        "self_answer_rate": self_answers / successes if successes else 0.0,
        "guard_retried": guard_retried,
        "guard_passed": guard_passed,
        "cliche_hits": cliche_hits,
        "samples": samples,
    }


def run_ab_prompt_eval(
    dataset: List[Dict[str, Any]],
    local_res: Dict[str, Any],
    config: Dict[str, Any],
    ab_limit: int,
    style: str,
) -> Dict[str, Any]:
    legacy_res = run_llm_eval(
        dataset, local_res, config, limit=ab_limit, style=style, system_prompt=LEGACY_SYSTEM_PROMPT
    )
    compact_res = run_llm_eval(
        dataset, local_res, config, limit=ab_limit, style=style, system_prompt=SYSTEM_PROMPT
    )
    return {
        "limit": ab_limit,
        "legacy_chars": len(LEGACY_SYSTEM_PROMPT),
        "compact_chars": len(SYSTEM_PROMPT),
        "legacy": legacy_res,
        "compact": compact_res,
    }


def run_blind_judge_eval(
    llm_res: Dict[str, Any],
    config: Dict[str, Any],
    judge_model: str,
    judge_limit: int,
) -> Dict[str, Any]:
    rng = random.Random(42)
    candidates = llm_res["samples"][:judge_limit]
    dims = ("clarity", "faithfulness", "friendliness")
    scores: Dict[str, Dict[str, List[float]]] = {
        k: {d: [] for d in dims} for k in ("orig", "local", "ai")
    }
    judged = 0
    errors: List[str] = []

    for sp in candidates:
        blind_texts, blind_to_real = _shuffle_blind_candidates(
            {"orig": sp["text"], "local": sp["local"], "ai": sp["ai"]},
            ("X", "Y", "Z"),
            rng,
        )
        user_msg = (
            f"【原始短句】{sp['text']}\n\n"
            f"【候选 X】\n{blind_texts['X']}\n\n"
            f"【候选 Y】\n{blind_texts['Y']}\n\n"
            f"【候选 Z】\n{blind_texts['Z']}"
        )
        try:
            raw, _ = _chat_completion(
                config, judge_model, PROMPT_JUDGE_SYSTEM, user_msg, temperature=0.1, max_tokens=220
            )
            parsed = _extract_json_obj(raw)
            if not parsed:
                errors.append(f"{sp['id']}: invalid JSON")
                continue
            decoded = _decode_blind_scores(parsed, blind_to_real)
            for real_key in ("orig", "local", "ai"):
                for d in dims:
                    scores[real_key][d].append(decoded[real_key][d])
            judged += 1
        except Exception as exc:
            err = str(exc)
            errors.append(f"{sp['id']}: {err}")
            print(f"  [Judge 跳过] {sp['id']}: {err}")
            if "HTTP 404" in err or "HTTP 400" in err or "HTTP 401" in err or "HTTP 403" in err:
                break

    summary: Dict[str, Dict[str, float]] = {}
    for real_key in ("orig", "local", "ai"):
        avg_dims = {d: mean(scores[real_key][d]) for d in dims}
        avg_dims["overall"] = mean(list(avg_dims.values()))
        summary[real_key] = avg_dims

    return {"judge_model": judge_model, "judged": judged, "summary": summary, "errors": errors}


def run_e2e_eval(
    llm_res: Dict[str, Any],
    config: Dict[str, Any],
    judge_model: str,
    e2e_limit: int,
) -> Dict[str, Any]:
    rng = random.Random(1024)
    target_model = str(config.get("model", ""))
    candidates = llm_res["samples"][:e2e_limit]

    wins = ties = losses = 0
    orig_scores: List[float] = []
    ai_scores: List[float] = []
    judged = 0
    errors: List[str] = []
    case_details: List[Dict[str, Any]] = []

    for sp in candidates:
        try:
            ans_orig, _ = _chat_completion(
                config, target_model, E2E_ANSWER_SYSTEM, sp["text"], temperature=0.5, max_tokens=450
            )
            ans_ai, _ = _chat_completion(
                config, target_model, E2E_ANSWER_SYSTEM, sp["ai"], temperature=0.5, max_tokens=450
            )
            blind_texts, blind_to_real = _shuffle_blind_candidates(
                {"orig": ans_orig, "ai": ans_ai}, ("M", "N"), rng
            )
            judge_msg = (
                f"【核心原始诉求】{sp['text']}\n\n"
                f"【回答 M】\n{blind_texts['M'][:800]}\n\n"
                f"【回答 N】\n{blind_texts['N'][:800]}"
            )
            raw, _ = _chat_completion(
                config, judge_model, E2E_JUDGE_SYSTEM, judge_msg, temperature=0.1, max_tokens=200
            )
            parsed = _extract_json_obj(raw)
            if not parsed or parsed.get("winner") not in ("M", "N", "tie"):
                errors.append(f"{sp['id']}: invalid JSON")
                continue

            m_score = max(1.0, min(5.0, float(parsed["M"]["score"])))
            n_score = max(1.0, min(5.0, float(parsed["N"]["score"])))
            orig_s = m_score if blind_to_real["M"] == "orig" else n_score
            ai_s = m_score if blind_to_real["M"] == "ai" else n_score
            orig_scores.append(orig_s)
            ai_scores.append(ai_s)

            w = parsed["winner"]
            if w == "tie":
                ties += 1
                outcome = "tie"
            elif blind_to_real[w] == "ai":
                wins += 1
                outcome = "win"
            else:
                losses += 1
                outcome = "loss"
            judged += 1
            case_details.append(
                {
                    "id": sp["id"],
                    "scene_name": sp["scene_name"],
                    "text": sp["text"],
                    "ai": sp["ai"],
                    "orig_score": orig_s,
                    "ai_score": ai_s,
                    "outcome": outcome,
                    "reason": str(parsed.get("reason", "")).strip(),
                }
            )
        except Exception as exc:
            err = str(exc)
            errors.append(f"{sp['id']}: {err}")
            print(f"  [E2E 跳过] {sp['id']}: {err}")
            if "HTTP 404" in err or "HTTP 400" in err or "HTTP 401" in err or "HTTP 403" in err:
                break

    decisive = wins + losses
    ci_low, ci_high = wilson_ci(wins, decisive) if decisive else (0.0, 0.0)
    return {
        "target_model": target_model,
        "judge_model": judge_model,
        "judged": judged,
        "wins": wins,
        "ties": ties,
        "losses": losses,
        "decisive_win_rate": wins / decisive if decisive else 0.0,
        "wilson_ci_95": (ci_low, ci_high),
        "orig_avg_score": mean(orig_scores),
        "ai_avg_score": mean(ai_scores),
        "details": case_details,
        "errors": errors,
    }


def run_profile_eval(config: Dict[str, Any], style: str) -> Dict[str, Any]:
    data = load_profile_cases()
    profile_text = str(data["profile"])
    cases = list(data["cases"])

    eval_cfg = dict(config)
    eval_cfg["breaker_fail_threshold"] = 999
    eval_cfg["timeout_sec"] = max(10.0, float(config.get("timeout_sec", 4.0)))
    rewriter = LLMRewriter(eval_cfg)

    rel_pass = rel_total = 0
    irr_pass = irr_total = 0
    self_answer_violations = 0
    details: List[Dict[str, Any]] = []

    for item in cases:
        text = item["text"]
        _, scene_id, scene_name, tags = build_enhanced_prompt(text, style=style)
        try:
            out, meta = rewriter.rewrite_with_meta(
                text,
                scene_name=scene_name,
                scene_id=scene_id,
                tags=tags,
                style=style,
                user_profile=profile_text,
            )
        except Exception as exc:
            details.append(
                {
                    "id": item["id"],
                    "text": text,
                    "relevant": item["relevant"],
                    "output": f"ERR: {exc}",
                    "ok": False,
                    "self_answer": False,
                    "note": str(exc),
                }
            )
            if item["relevant"]:
                rel_total += 1
            else:
                irr_total += 1
            continue

        has_self_answer = is_self_answering(text, out)
        if has_self_answer:
            self_answer_violations += 1

        forbid_hit = any(kw in out for kw in item.get("forbid_any", []))
        if item["relevant"]:
            rel_total += 1
            expect_hit = any(kw in out for kw in item.get("expect_any", []))
            ok = expect_hit and (not forbid_hit) and (not has_self_answer)
            if ok:
                rel_pass += 1
        else:
            irr_total += 1
            ok = (not forbid_hit) and (not has_self_answer)
            if ok:
                irr_pass += 1

        details.append(
            {
                "id": item["id"],
                "text": text,
                "relevant": item["relevant"],
                "output": out,
                "ok": ok,
                "self_answer": has_self_answer,
                "guard_retried": bool(meta.get("guard_retried")),
            }
        )

    return {
        "profile": profile_text,
        "rel_pass": rel_pass,
        "rel_total": rel_total,
        "irr_pass": irr_pass,
        "irr_total": irr_total,
        "self_answer_violations": self_answer_violations,
        "details": details,
    }


def build_report_md(
    style: str,
    local_res: Dict[str, Any],
    llm_res: Optional[Dict[str, Any]],
    ab_res: Optional[Dict[str, Any]],
    judge_res: Optional[Dict[str, Any]],
    e2e_res: Optional[Dict[str, Any]],
    profile_res: Optional[Dict[str, Any]],
) -> str:
    _, style_label, _, _ = get_style_info(style)
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    lines: List[str] = [
        "# Doubao Prompt Enhancer 量化评测报告（v3.6 Benchmark）",
        "",
        (
            f"> 生成时间：{now} ｜ 评测风格：`{style_label}` (`{style}`) ｜ "
            f"测试集：`eval/dataset.json`（{local_res['total_cases']} 条："
            f"标准正向 {local_res['std_total']} + 对抗正向 {local_res['adv_total']} + 边界负样本 {local_res['negative_cases']}）"
        ),
        "",
        "## 一、 核心指标汇总",
        "",
        "| 引擎 / 维度 | 成功/准确率 | 平均延迟 | P95 延迟 | 平均输出字数 | 平均 Token | 估算千次成本 |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: |",
        (
            f"| **防误触边界校验**（全量 {local_res['total_cases']} 条） | "
            f"**{local_res['guard_correct']}/{local_res['total_cases']} ({local_res['guard_accuracy']*100:.1f}%)** | "
            f"< 1 ms | < 1 ms | - | 0 | ¥0 |"
        ),
        (
            f"| **本地路由 · 标准用例**（{local_res['std_total']} 条，v3.6 瘦身版） | "
            f"**{local_res['std_ok']}/{local_res['std_total']} ({local_res['std_accuracy']*100:.1f}%)** | "
            f"{local_res['avg_latency_ms']:.2f} ms | {local_res['p95_latency_ms']:.2f} ms | "
            f"{local_res['avg_output_chars']:.0f} 字 | 0 | ¥0 |"
        ),
        (
            f"| **本地路由 · 对抗用例**（{local_res['adv_total']} 条） | "
            f"**{local_res['adv_ok']}/{local_res['adv_total']} ({local_res['adv_accuracy']*100:.1f}%)** | "
            f"- | - | - | 0 | ¥0 |"
        ),
    ]

    if llm_res and llm_res["successes"] > 0:
        lines.append(
            f"| **云端 AI 改写 v3.6**（`{llm_res['model']}`） | "
            f"**{llm_res['successes']}/{llm_res['attempted']} ({llm_res['success_rate']*100:.1f}%)** | "
            f"{llm_res['avg_latency_ms']:.0f} ms | {llm_res['p95_latency_ms']:.0f} ms | "
            f"{llm_res['avg_output_chars']:.0f} 字 | {llm_res['avg_total_tokens']:.0f} | "
            f"~¥{llm_res['est_cost_per_1k_cny']:.2f} |"
        )
        lines.extend(
            [
                "",
                (
                    f"> **质量红线审计（v3.6 后置校验 + 场景化去口癖）**："
                    f"改写器代答率 **{llm_res['self_answers']}/{llm_res['successes']} ({llm_res['self_answer_rate']*100:.1f}%)** ｜ "
                    f"后置校验通过 **{llm_res['guard_passed']}/{llm_res['successes']}**（触发低温纠偏重试 {llm_res['guard_retried']} 次）｜ "
                    f"旧版口癖复读命中 **{llm_res['cliche_hits']}/{llm_res['successes']}**"
                ),
            ]
        )
    elif llm_res:
        reason = llm_res["failures"][0][1] if llm_res["failures"] else "未执行"
        lines.append(f"| **云端 AI 改写 v3.6**（`{llm_res['model']}`） | 0/{llm_res['attempted']}（失败：{reason}） | - | - | - | - | - |")

    cn_nums = ("二", "三", "四", "五", "六", "七", "八")
    sec_idx = 0

    if ab_res and ab_res["legacy"]["successes"] > 0 and ab_res["compact"]["successes"] > 0:
        lg, cp = ab_res["legacy"], ab_res["compact"]
        tok_drop = (lg["avg_total_tokens"] - cp["avg_total_tokens"]) / lg["avg_total_tokens"] * 100.0
        in_drop = (lg["avg_prompt_tokens"] - cp["avg_prompt_tokens"]) / lg["avg_prompt_tokens"] * 100.0
        lines.extend(
            [
                "",
                f"## {cn_nums[sec_idx]}、 Prompt 压缩 A/B 实测（抽样 {ab_res['limit']} 条，同模型 `{cp['model']}`）",
                "",
                "| Prompt 版本 | 系统提示词字数 | 平均输入 Token | 平均总 Token | 平均延迟 | 估算千次成本 |",
                "| :--- | :---: | :---: | :---: | :---: | :---: |",
                (
                    f"| v2.2 旧版提示词 | {ab_res['legacy_chars']} 字 | {lg['avg_prompt_tokens']:.0f} | "
                    f"{lg['avg_total_tokens']:.0f} | {lg['avg_latency_ms']:.0f} ms | ~¥{lg['est_cost_per_1k_cny']:.3f} |"
                ),
                (
                    f"| **v3.6 精简提示词 + 场景指令** | **{ab_res['compact_chars']} 字** | **{cp['avg_prompt_tokens']:.0f}** | "
                    f"**{cp['avg_total_tokens']:.0f}** | **{cp['avg_latency_ms']:.0f} ms** | **~¥{cp['est_cost_per_1k_cny']:.3f}** |"
                ),
                "",
                f"> 实测降幅：输入 Token **-{in_drop:.1f}%**，总 Token **-{tok_drop:.1f}%**。",
            ]
        )
        sec_idx += 1

    if judge_res and judge_res["judged"] > 0:
        s = judge_res["summary"]
        lines.extend(
            [
                "",
                (
                    f"## {cn_nums[sec_idx]}、 跨模型随机顺序盲评（`{judge_res['judge_model']}`，"
                    f"抽样 {judge_res['judged']} 条，满分 5.0）"
                ),
                "",
                "> 为消除同模型自评偏置与位置偏置，每条样本的 3 个候选版本均随机打乱为匿名 `X/Y/Z` 后交由独立强模型打分再解码还原。",
                "",
                "| 版本 | 意图清晰度 | 无编造忠实度 | 大白话友好度 | 综合均分 |",
                "| :--- | :---: | :---: | :---: | :---: |",
                f"| 原始短句 | {s['orig']['clarity']:.2f} | {s['orig']['faithfulness']:.2f} | {s['orig']['friendliness']:.2f} | **{s['orig']['overall']:.2f}** |",
                f"| v3.6 瘦身本地规则 | {s['local']['clarity']:.2f} | {s['local']['faithfulness']:.2f} | {s['local']['friendliness']:.2f} | **{s['local']['overall']:.2f}** |",
                f"| **v3.6 AI 改写** | **{s['ai']['clarity']:.2f}** | **{s['ai']['faithfulness']:.2f}** | **{s['ai']['friendliness']:.2f}** | **{s['ai']['overall']:.2f}** |",
            ]
        )
        sec_idx += 1

    if e2e_res and e2e_res["judged"] > 0:
        ci_low, ci_high = e2e_res.get("wilson_ci_95", (0.0, 0.0))
        decisive = e2e_res["wins"] + e2e_res["losses"]
        win_rate = e2e_res.get("decisive_win_rate", 0.0) * 100.0
        lines.extend(
            [
                "",
                (
                    f"## {cn_nums[sec_idx]}、 端到端下游首轮回答盲评（目标 `{e2e_res['target_model']}`，"
                    f"裁判 `{e2e_res['judge_model']}`，{e2e_res['judged']} 条）"
                ),
                "",
                "| 对比指标 | 原始短句首轮回答 | v3.6 AI 改写后首轮回答 | 胜 / 平 / 负（改写视角） | 非平局胜率（Wilson 95% CI） |",
                "| :--- | :---: | :---: | :---: | :---: |",
                (
                    f"| 平均得分（满分 5.0） | {e2e_res['orig_avg_score']:.2f} | "
                    f"**{e2e_res['ai_avg_score']:.2f}** | "
                    f"**{e2e_res['wins']} 胜 / {e2e_res['ties']} 平 / {e2e_res['losses']} 负** | "
                    f"**{win_rate:.1f}%** ({e2e_res['wins']}/{decisive}, [{ci_low*100:.1f}%, {ci_high*100:.1f}%]) |"
                ),
            ]
        )
        loss_cases = [d for d in e2e_res.get("details", []) if d["outcome"] == "loss"]
        if loss_cases:
            lines.extend(
                [
                    "",
                    "### E2E 负样本逐条归因明细",
                    "",
                    "| ID | 场景 | 原始短句 | v3.6 改写结果 | 评分（原/改） | 裁判失分原因 |",
                    "| :--- | :--- | :--- | :--- | :---: | :--- |",
                ]
            )
            for lc in loss_cases:
                lines.append(
                    f"| `{lc['id']}` | {lc['scene_name']} | {lc['text']} | {lc['ai'].replace(chr(10), ' ')} | "
                    f"{lc['orig_score']:.0f} / {lc['ai_score']:.0f} | {lc['reason'].replace('|', '｜')} |"
                )
        sec_idx += 1

    if profile_res:
        total_prof = profile_res["rel_total"] + profile_res["irr_total"]
        lines.extend(
            [
                "",
                f"## {cn_nums[sec_idx]}、 背景记忆防串味与零代答专项评测（`eval/profile_cases.json`，{total_prof} 条）",
                "",
                "| 测试维度 | 通过数 / 总数 | 通过率 |",
                "| :--- | :---: | :---: |",
                (
                    f"| 相关问题自然融入（且不串入无关项、无代答） | **{profile_res['rel_pass']}/{profile_res['rel_total']}** | "
                    f"{(profile_res['rel_pass']/profile_res['rel_total']*100 if profile_res['rel_total'] else 0):.1f}% |"
                ),
                (
                    f"| 无关问题零串味（且无代答） | **{profile_res['irr_pass']}/{profile_res['irr_total']}** | "
                    f"{(profile_res['irr_pass']/profile_res['irr_total']*100 if profile_res['irr_total'] else 0):.1f}% |"
                ),
                (
                    f"| 改写器代答红线违规数（要求 0） | **{profile_res.get('self_answer_violations', 0)}/{total_prof}** | "
                    f"{(100.0 - profile_res.get('self_answer_violations', 0)/total_prof*100 if total_prof else 100.0):.1f}% 无代答 |"
                ),
                "",
                "| ID | 相关性 | 原始短句 | 改写结果 | 代答 | 结果 |",
                "| :--- | :---: | :--- | :--- | :---: | :---: |",
            ]
        )
        for d in profile_res["details"]:
            rel_label = "相关" if d["relevant"] else "无关"
            out_clean = str(d["output"]).replace("\n", " ").replace("|", "｜")
            sa_flag = "是" if d.get("self_answer") else "否"
            status = "PASS" if d["ok"] else "FAIL"
            lines.append(f"| `{d['id']}` | {rel_label} | {d['text']} | {out_clean} | {sa_flag} | {status} |")
        sec_idx += 1

    if local_res["route_mismatches"]:
        lines.extend(["", f"## {cn_nums[min(sec_idx, len(cn_nums)-1)]}、 本地路由误判明细", ""])
        lines.append("| ID | 分组 | 输入原句 | 预期场景 | 实际命中 |")
        lines.append("| :--- | :---: | :--- | :--- | :--- |")
        for m in local_res["route_mismatches"]:
            lines.append(f"| `{m['id']}` | {m['group']} | {m['text']} | {m['expected']} | {m['actual']} |")
        sec_idx += 1

    if llm_res and llm_res["samples"]:
        lines.extend(["", f"## {cn_nums[min(sec_idx, len(cn_nums)-1)]}、 典型改写样例（多场景抽样 8 条）", ""])
        lines.append("| 场景 | 原始短句 | v3.6 AI 改写结果 | 耗时 | Token |")
        lines.append("| :--- | :--- | :--- | :---: | :---: |")
        # 挑不同场景展示多样性，验证已消灭“复读机口癖”
        seen_scenes = set()
        diverse_samples: List[Dict[str, Any]] = []
        for sp in llm_res["samples"]:
            if sp["scene_name"] not in seen_scenes:
                diverse_samples.append(sp)
                seen_scenes.add(sp["scene_name"])
            if len(diverse_samples) >= 8:
                break
        for sp in diverse_samples:
            ai_clean = sp["ai"].replace("\n", " ").replace("|", "｜")
            lines.append(
                f"| {sp['scene_name']} | {sp['text']} | {ai_clean} | {sp['latency_ms']:.0f} ms | {sp['tokens']} |"
            )

    lines.extend(
        [
            "",
            "## 复现方式",
            "",
            "```powershell",
            "python eval/benchmark.py --mode local",
            "python eval/benchmark.py --mode full --limit 30 --ab-prompt --ab-limit 10 --judge --judge-model qwen-plus --judge-limit 20 --e2e --e2e-limit 20 --profile-eval",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="Doubao Prompt Enhancer Benchmark v2.5")
    parser.add_argument("--mode", choices=["local", "full"], default="local")
    parser.add_argument("--style", choices=["plain", "concise", "detailed"], default="plain")
    parser.add_argument("--limit", type=int, default=30)
    parser.add_argument("--ab-prompt", action="store_true")
    parser.add_argument("--ab-limit", type=int, default=10)
    parser.add_argument("--judge", action="store_true")
    parser.add_argument("--judge-model", default="qwen-plus")
    parser.add_argument("--judge-limit", type=int, default=12)
    parser.add_argument("--e2e", action="store_true")
    parser.add_argument("--e2e-limit", type=int, default=8)
    parser.add_argument("--profile-eval", action="store_true")
    parser.add_argument("--write-report", action="store_true")
    args = parser.parse_args()

    dataset = load_dataset()
    print(f"[评测] 已加载 {len(dataset)} 条用例，模式：{args.mode}，风格：{args.style}")

    local_res = run_local_eval(dataset, style=args.style)
    print(
        f"[本地] 防误触：{local_res['guard_correct']}/{local_res['total_cases']} ({local_res['guard_accuracy']*100:.1f}%) | "
        f"标准路由：{local_res['std_ok']}/{local_res['std_total']} ({local_res['std_accuracy']*100:.1f}%) | "
        f"对抗路由：{local_res['adv_ok']}/{local_res['adv_total']} ({local_res['adv_accuracy']*100:.1f}%) | "
        f"均耗时：{local_res['avg_latency_ms']:.2f} ms"
    )
    for gf in local_res["guard_failures"]:
        print(f"  [边界失败] {gf['id']}: {gf['text']} expected={gf['expected']} actual={gf['actual']}")
    for m in local_res["route_mismatches"]:
        print(f"  [路由误判] {m['id']}({m['group']}): {m['text']} | 预期 {m['expected']} vs 实际 {m['actual']}")

    llm_res = ab_res = judge_res = e2e_res = profile_res = None

    if args.mode == "full":
        cfg = load_config()
        if not cfg.get("api_key"):
            print("[跳过] 未检测到 api_key，跳过云端评测。")
        else:
            print(f"[云端] 使用 `{cfg.get('model')}` 评测 v3.6 精简 Prompt + 场景指令（最多 {args.limit} 条）...")
            llm_res = run_llm_eval(dataset, local_res, cfg, limit=args.limit, style=args.style)
            print(
                f"[云端] 成功：{llm_res['successes']}/{llm_res['attempted']} | "
                f"均耗时：{llm_res['avg_latency_ms']:.0f} ms (P95: {llm_res['p95_latency_ms']:.0f} ms) | "
                f"均输入Token：{llm_res['avg_prompt_tokens']:.0f} | 均总Token：{llm_res['avg_total_tokens']:.0f}"
            )

            if args.ab_prompt and llm_res["successes"] > 0:
                print(f"[A/B] 对比旧版 vs v3.6 精简 Prompt + 场景指令（前 {args.ab_limit} 条）...")
                ab_res = run_ab_prompt_eval(dataset, local_res, cfg, args.ab_limit, args.style)
                print(
                    f"[A/B] 旧版均总Token：{ab_res['legacy']['avg_total_tokens']:.0f} -> "
                    f"新版均总Token：{ab_res['compact']['avg_total_tokens']:.0f}"
                )

            if args.judge and llm_res["successes"] > 0:
                print(f"[盲评] 使用独立裁判 `{args.judge_model}` 随机顺序盲评（前 {args.judge_limit} 条）...")
                judge_res = run_blind_judge_eval(llm_res, cfg, args.judge_model, args.judge_limit)
                if judge_res["judged"] > 0:
                    s = judge_res["summary"]
                    print(
                        f"[盲评] 已评 {judge_res['judged']} 条 | "
                        f"原句 {s['orig']['overall']:.2f} / 本地 {s['local']['overall']:.2f} / AI {s['ai']['overall']:.2f}"
                    )

            if args.e2e and llm_res["successes"] > 0:
                print(f"[E2E] 端到端下游回答盲评（前 {args.e2e_limit} 条，裁判 `{args.judge_model}`）...")
                e2e_res = run_e2e_eval(llm_res, cfg, args.judge_model, args.e2e_limit)
                if e2e_res["judged"] > 0:
                    print(
                        f"[E2E] 已评 {e2e_res['judged']} 条 | 原句均分 {e2e_res['orig_avg_score']:.2f} "
                        f"vs AI改写 {e2e_res['ai_avg_score']:.2f} | "
                        f"{e2e_res['wins']}胜/{e2e_res['ties']}平/{e2e_res['losses']}负"
                    )

            if args.profile_eval:
                print("[防串味] 运行背景记忆防串味专项评测...")
                profile_res = run_profile_eval(cfg, args.style)
                print(
                    f"[防串味] 相关融入：{profile_res['rel_pass']}/{profile_res['rel_total']} | "
                    f"无关零串味：{profile_res['irr_pass']}/{profile_res['irr_total']}"
                )

    should_write = args.write_report or args.mode == "full"
    if should_write:
        md = build_report_md(args.style, local_res, llm_res, ab_res, judge_res, e2e_res, profile_res)
        with open(REPORT_PATH, "w", encoding="utf-8") as f:
            f.write(md)
        print(f"[完成] 报告已写入：{REPORT_PATH}")
    else:
        print("[提示] 本地模式默认不覆盖 eval/report.md（如需覆盖请加 --write-report）。")


if __name__ == "__main__":
    main()
