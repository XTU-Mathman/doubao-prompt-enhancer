"""
Doubao Prompt Enhancer 自动化量化评测脚本（v2.2）

用法：
  # 1. 纯本地零网络评测（边界防误触准确率 + 12 场景路由准确率 + 本地耗时）
  python eval/benchmark.py --mode local

  # 2. 全量评测（本地 + 读取 config.json 跑云端 AI 改写耗时/Token/成功率）
  python eval/benchmark.py --mode full

  # 3. 全量评测 + LLM 盲评打分（对比：原始短句 vs 本地规则 vs AI 改写）
  python eval/benchmark.py --mode full --judge --judge-limit 10

输出：
  - 终端汇总表
  - eval/report.md（严格脱敏：绝不写入 api_key 或私有 base_url 域名）
"""

import argparse
import json
import os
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
from llm_rewriter import LLMRewriter  # noqa: E402
from templates import SCENE_NAMES, build_enhanced_prompt, classify_intent, should_enhance  # noqa: E402

DATASET_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dataset.json")
REPORT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "report.md")

JUDGE_SYSTEM_PROMPT = (
    "你是提示词质量评测专家。我会给你一条【原始短句】以及三个候选提问版本（A、B、C），"
    "请站在“发给通用 AI 聊天助手并希望首轮就得到高质量大白话回答”的角度，对每个版本独立打分（1~5 整数）：\n"
    "- clarity（意图清晰度）：是否清晰表达了核心诉求与期望的回答形式；\n"
    "- faithfulness（无编造忠实度）：是否严格忠于原意，未捏造用户没说的具体事实；\n"
    "- friendliness（大白话友好度）：普通大众及中老年用户是否易懂、自然不生硬。\n"
    "请严格只输出 JSON 对象，格式如下，不要加任何 markdown 代码块或解释：\n"
    '{"A": {"clarity": 3, "faithfulness": 5, "friendliness": 4}, '
    '"B": {"clarity": 4, "faithfulness": 4, "friendliness": 3}, '
    '"C": {"clarity": 5, "faithfulness": 5, "friendliness": 5}}'
)


def percentile(values: List[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = int(round((len(ordered) - 1) * p))
    return ordered[max(0, min(len(ordered) - 1, idx))]


def mean(values: List[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def load_dataset() -> List[Dict[str, Any]]:
    with open(DATASET_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def run_local_eval(dataset: List[Dict[str, Any]], style: str) -> Dict[str, Any]:
    guard_correct = 0
    guard_details: List[Dict[str, Any]] = []

    route_correct = 0
    route_total = 0
    route_mismatches: List[Dict[str, Any]] = []

    latencies_ms: List[float] = []
    local_outputs: Dict[str, str] = {}
    local_meta: Dict[str, Dict[str, Any]] = {}

    for item in dataset:
        text = item["text"]
        expected_enhance = bool(item["should_enhance"])

        t0 = time.perf_counter()
        actual_enhance, skip_reason = should_enhance(text)
        t_guard = (time.perf_counter() - t0) * 1000.0

        is_guard_ok = actual_enhance == expected_enhance
        if is_guard_ok:
            guard_correct += 1
        guard_details.append(
            {
                "id": item["id"],
                "expected": expected_enhance,
                "actual": actual_enhance,
                "reason": skip_reason,
                "ok": is_guard_ok,
            }
        )

        if expected_enhance:
            route_total += 1
            t1 = time.perf_counter()
            enhanced, scene_id, scene_name, tags = build_enhanced_prompt(text, style=style)
            elapsed_ms = t_guard + (time.perf_counter() - t1) * 1000.0
            latencies_ms.append(elapsed_ms)
            local_outputs[item["id"]] = enhanced
            local_meta[item["id"]] = {
                "scene_id": scene_id,
                "scene_name": scene_name,
                "tags": tags,
                "latency_ms": round(elapsed_ms, 3),
                "chars": len(enhanced),
            }

            expected_scene = item.get("expected_scene")
            if scene_id == expected_scene:
                route_correct += 1
            else:
                _, _, score = classify_intent(text)
                route_mismatches.append(
                    {
                        "id": item["id"],
                        "text": text,
                        "expected": f"{expected_scene} ({SCENE_NAMES.get(expected_scene, '')})",
                        "actual": f"{scene_id} ({scene_name}, score={score})",
                    }
                )

    avg_chars = mean([m["chars"] for m in local_meta.values()])
    return {
        "total_cases": len(dataset),
        "positive_cases": route_total,
        "negative_cases": len(dataset) - route_total,
        "guard_correct": guard_correct,
        "guard_accuracy": guard_correct / len(dataset) if dataset else 0.0,
        "guard_details": guard_details,
        "route_correct": route_correct,
        "route_accuracy": route_correct / route_total if route_total else 0.0,
        "route_mismatches": route_mismatches,
        "avg_latency_ms": mean(latencies_ms),
        "p95_latency_ms": percentile(latencies_ms, 0.95),
        "avg_output_chars": avg_chars,
        "local_outputs": local_outputs,
        "local_meta": local_meta,
    }


def _call_judge_api(
    config: Dict[str, Any], original: str, local_text: str, ai_text: str
) -> Optional[Dict[str, Dict[str, int]]]:
    url = str(config["base_url"]).rstrip("/") + "/chat/completions"
    user_msg = (
        f"【原始短句】{original}\n\n"
        f"【版本 A】\n{original}\n\n"
        f"【版本 B】\n{local_text}\n\n"
        f"【版本 C】\n{ai_text}"
    )
    payload = {
        "model": config["model"],
        "messages": [
            {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
        "temperature": 0.1,
        "max_tokens": 220,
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
    with urllib.request.urlopen(req, timeout=max(10.0, float(config.get("timeout_sec", 4.0)))) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    raw = data["choices"][0]["message"]["content"].strip()
    if raw.startswith("```"):
        raw = raw.strip("`").strip()
        if raw.lower().startswith("json"):
            raw = raw[4:].strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1:
        return None
    parsed = json.loads(raw[start : end + 1])
    for k in ("A", "B", "C"):
        if k not in parsed:
            return None
    return parsed


def run_llm_eval(
    dataset: List[Dict[str, Any]],
    local_res: Dict[str, Any],
    config: Dict[str, Any],
    limit: int,
    style: str,
) -> Dict[str, Any]:
    positives = [item for item in dataset if item["should_enhance"]][:limit]
    eval_cfg = dict(config)
    eval_cfg["breaker_fail_threshold"] = 999  # 评测中关闭熔断，真实记录每条响应情况
    eval_cfg["timeout_sec"] = max(8.0, float(config.get("timeout_sec", 4.0)))
    rewriter = LLMRewriter(eval_cfg)

    successes = 0
    failures: List[Tuple[str, str]] = []
    latencies_ms: List[float] = []
    prompt_tokens: List[int] = []
    completion_tokens: List[int] = []
    total_tokens: List[int] = []
    out_chars: List[int] = []
    ai_outputs: Dict[str, str] = {}
    samples: List[Dict[str, Any]] = []

    for item in positives:
        cid = item["id"]
        text = item["text"]
        lm = local_res["local_meta"][cid]
        try:
            rewritten, meta = rewriter.rewrite_with_meta(
                text,
                scene_name=lm["scene_name"],
                tags=lm["tags"],
                style=style,
                user_profile="",
            )
            successes += 1
            latencies_ms.append(meta["latency_ms"])
            prompt_tokens.append(meta["prompt_tokens"])
            completion_tokens.append(meta["completion_tokens"])
            total_tokens.append(meta["total_tokens"])
            out_chars.append(len(rewritten))
            ai_outputs[cid] = rewritten
            samples.append(
                {
                    "id": cid,
                    "text": text,
                    "scene_name": lm["scene_name"],
                    "local": local_res["local_outputs"][cid],
                    "ai": rewritten,
                    "latency_ms": meta["latency_ms"],
                    "tokens": meta["total_tokens"],
                }
            )
        except Exception as exc:
            err_msg = str(exc)
            failures.append((cid, err_msg))
            print(f"  [失败] {cid} ({text[:16]}): {err_msg}")
            if "HTTP 401" in err_msg or "HTTP 403" in err_msg:
                print("  [中止] 检测到鉴权失败（401/403），停止继续调用云端接口。")
                break

    avg_prompt = mean(prompt_tokens)
    avg_comp = mean(completion_tokens)
    avg_total = mean(total_tokens)
    # 按极速小模型参考价估算（例如 ¥0.15/百万输入、¥1.5/百万输出，仅作量级参考）
    est_cost_per_1k_cny = (avg_prompt * 0.15 + avg_comp * 1.5) / 1000.0

    return {
        "attempted": len(positives),
        "successes": successes,
        "success_rate": successes / len(positives) if positives else 0.0,
        "failures": failures,
        "model": str(config.get("model", "")),
        "avg_latency_ms": mean(latencies_ms),
        "p95_latency_ms": percentile(latencies_ms, 0.95),
        "avg_prompt_tokens": avg_prompt,
        "avg_completion_tokens": avg_comp,
        "avg_total_tokens": avg_total,
        "avg_output_chars": mean(out_chars),
        "est_cost_per_1k_cny": est_cost_per_1k_cny,
        "ai_outputs": ai_outputs,
        "samples": samples,
    }


def run_judge_eval(
    llm_res: Dict[str, Any], config: Dict[str, Any], judge_limit: int
) -> Dict[str, Any]:
    candidates = llm_res["samples"][:judge_limit]
    dims = ("clarity", "faithfulness", "friendliness")
    scores: Dict[str, Dict[str, List[float]]] = {
        label: {d: [] for d in dims} for label in ("A", "B", "C")
    }
    judged = 0

    for sample in candidates:
        try:
            res = _call_judge_api(config, sample["text"], sample["local"], sample["ai"])
            if not res:
                continue
            for label in ("A", "B", "C"):
                for d in dims:
                    val = float(res[label][d])
                    scores[label][d].append(max(1.0, min(5.0, val)))
            judged += 1
        except Exception as exc:
            print(f"  [Judge 跳过] {sample['id']}: {exc}")

    summary: Dict[str, Dict[str, float]] = {}
    for label in ("A", "B", "C"):
        avg_dims = {d: mean(scores[label][d]) for d in dims}
        avg_dims["overall"] = mean(list(avg_dims.values()))
        summary[label] = avg_dims

    return {"judged": judged, "summary": summary}


def build_report_md(
    style: str,
    local_res: Dict[str, Any],
    llm_res: Optional[Dict[str, Any]],
    judge_res: Optional[Dict[str, Any]],
) -> str:
    _, style_label, _, _ = get_style_info(style)
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    lines: List[str] = [
        "# Doubao Prompt Enhancer 量化评测报告（Benchmark）",
        "",
        f"> 生成时间：{now} ｜ 评测风格：`{style_label}` (`{style}`) ｜ 测试集：`eval/dataset.json`（{local_res['total_cases']} 条：正向 {local_res['positive_cases']} 条 + 边界负样本 {local_res['negative_cases']} 条）",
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
            f"| **本地 12 场景路由**（正向 {local_res['positive_cases']} 条） | "
            f"**{local_res['route_correct']}/{local_res['positive_cases']} ({local_res['route_accuracy']*100:.1f}%)** | "
            f"{local_res['avg_latency_ms']:.2f} ms | {local_res['p95_latency_ms']:.2f} ms | "
            f"{local_res['avg_output_chars']:.0f} 字 | 0 | ¥0 |"
        ),
    ]

    if llm_res and llm_res["successes"] > 0:
        lines.append(
            (
                f"| **云端 AI 改写**（`{llm_res['model']}`） | "
                f"**{llm_res['successes']}/{llm_res['attempted']} ({llm_res['success_rate']*100:.1f}%)** | "
                f"{llm_res['avg_latency_ms']:.0f} ms | {llm_res['p95_latency_ms']:.0f} ms | "
                f"{llm_res['avg_output_chars']:.0f} 字 | {llm_res['avg_total_tokens']:.0f} | "
                f"~¥{llm_res['est_cost_per_1k_cny']:.2f} |"
            )
        )
    elif llm_res:
        reason = llm_res["failures"][0][1] if llm_res["failures"] else "未执行"
        lines.append(f"| **云端 AI 改写**（`{llm_res['model']}`） | 0/{llm_res['attempted']}（失败：{reason}） | - | - | - | - | - |")

    sec_num = 2
    cn_nums = ("二", "三", "四", "五")

    if local_res["route_mismatches"]:
        lines.extend(["", f"## {cn_nums[sec_num - 2]}、 本地路由误判明细", ""])
        sec_num += 1
        lines.append("| ID | 输入原句 | 预期场景 | 实际命中 |")
        lines.append("| :--- | :--- | :--- | :--- |")
        for m in local_res["route_mismatches"]:
            lines.append(f"| `{m['id']}` | {m['text']} | {m['expected']} | {m['actual']} |")

    if judge_res and judge_res["judged"] > 0:
        s = judge_res["summary"]
        lines.extend(
            [
                "",
                f"## {cn_nums[sec_num - 2]}、 LLM 质量评分对比（抽样 {judge_res['judged']} 条，满分 5.0）",
                "",
                "> 注：由同一轻量模型按 1~5 分对三个候选版本（A=原始短句，B=本地规则，C=AI 改写）进行结构化评分，仅供横向趋势参考。",
                "",
                "| 版本 | 意图清晰度 | 无编造忠实度 | 大白话友好度 | 综合均分 |",
                "| :--- | :---: | :---: | :---: | :---: |",
                f"| 原始短句 (A) | {s['A']['clarity']:.2f} | {s['A']['faithfulness']:.2f} | {s['A']['friendliness']:.2f} | **{s['A']['overall']:.2f}** |",
                f"| v1.0 本地规则 (B) | {s['B']['clarity']:.2f} | {s['B']['faithfulness']:.2f} | {s['B']['friendliness']:.2f} | **{s['B']['overall']:.2f}** |",
                f"| v2.2 AI 改写 (C) | {s['C']['clarity']:.2f} | {s['C']['faithfulness']:.2f} | {s['C']['friendliness']:.2f} | **{s['C']['overall']:.2f}** |",
            ]
        )
        sec_num += 1

    if llm_res and llm_res["samples"]:
        lines.extend(["", f"## {cn_nums[sec_num - 2]}、 典型改写样例对比（前 5 条）", ""])
        lines.append("| 场景 | 原始短句 | v2.2 AI 改写结果 | 耗时 | Token |")
        lines.append("| :--- | :--- | :--- | :---: | :---: |")
        for sp in llm_res["samples"][:5]:
            ai_clean = sp["ai"].replace("\n", " ")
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
            "python eval/benchmark.py --mode full --judge --judge-limit 10",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Doubao Prompt Enhancer Benchmark")
    parser.add_argument("--mode", choices=["local", "full"], default="local")
    parser.add_argument("--style", choices=["plain", "concise", "detailed"], default="plain")
    parser.add_argument("--limit", type=int, default=30, help="云端评测正向用例上限")
    parser.add_argument("--judge", action="store_true", help="是否启用 LLM 质量评分对比")
    parser.add_argument("--judge-limit", type=int, default=10, help="Judge 抽样条数")
    args = parser.parse_args()

    dataset = load_dataset()
    print(f"[评测] 已加载 {len(dataset)} 条用例，模式：{args.mode}，风格：{args.style}")

    local_res = run_local_eval(dataset, style=args.style)
    print(
        f"[本地] 防误触准确率：{local_res['guard_correct']}/{local_res['total_cases']} "
        f"({local_res['guard_accuracy']*100:.1f}%) | "
        f"路由准确率：{local_res['route_correct']}/{local_res['positive_cases']} "
        f"({local_res['route_accuracy']*100:.1f}%) | "
        f"均耗时：{local_res['avg_latency_ms']:.2f} ms"
    )
    if local_res["route_mismatches"]:
        for m in local_res["route_mismatches"]:
            print(f"  [误判] {m['id']}: {m['text']} | 预期 {m['expected']} vs 实际 {m['actual']}")

    llm_res: Optional[Dict[str, Any]] = None
    judge_res: Optional[Dict[str, Any]] = None

    if args.mode == "full":
        cfg = load_config()
        if not cfg.get("api_key"):
            print("[跳过] 未在 config.json 或环境变量中检测到 api_key，仅输出本地评测报告。")
        else:
            print(f"[云端] 开始使用模型 `{cfg.get('model')}` 顺序评测（最多 {args.limit} 条）...")
            llm_res = run_llm_eval(dataset, local_res, cfg, limit=args.limit, style=args.style)
            print(
                f"[云端] 成功：{llm_res['successes']}/{llm_res['attempted']} | "
                f"均耗时：{llm_res['avg_latency_ms']:.0f} ms (P95: {llm_res['p95_latency_ms']:.0f} ms) | "
                f"均 Token：{llm_res['avg_total_tokens']:.0f}"
            )
            if args.judge and llm_res["successes"] > 0:
                print(f"[Judge] 开始对前 {args.judge_limit} 条样本进行 3 维度评分...")
                judge_res = run_judge_eval(llm_res, cfg, judge_limit=args.judge_limit)
                s = judge_res["summary"]
                print(
                    f"[Judge] 已评分 {judge_res['judged']} 条 | "
                    f"综合均分：原句 {s['A']['overall']:.2f} / 本地 {s['B']['overall']:.2f} / AI {s['C']['overall']:.2f}"
                )

    md = build_report_md(args.style, local_res, llm_res, judge_res)
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        f.write(md)
    print(f"[完成] 报告已写入：{REPORT_PATH}")


if __name__ == "__main__":
    main()
