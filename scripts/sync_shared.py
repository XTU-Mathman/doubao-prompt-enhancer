"""
跨端单事实源同步与一致性校验脚本（v3.5）

从 shared/rules.json 与 shared/prompts.json 生成 extension/core/shared_spec.js，
确保 Python 桌面端、MCP Server 与 Chrome/Edge 浏览器扩展三端共享同一份规则、Prompt 与预设。

用法：
  python scripts/sync_shared.py          # 生成/同步 extension/core/shared_spec.js
  python scripts/sync_shared.py --check  # CI 模式：校验是否与 shared/*.json 完全一致
"""

import argparse
import json
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RULES_PATH = os.path.join(PROJECT_ROOT, "shared", "rules.json")
PROMPTS_PATH = os.path.join(PROJECT_ROOT, "shared", "prompts.json")
TEMPLATES_PATH = os.path.join(PROJECT_ROOT, "shared", "templates.json")
TARGET_JS_PATH = os.path.join(PROJECT_ROOT, "extension", "core", "shared_spec.js")


def render_shared_js() -> str:
    with open(RULES_PATH, "r", encoding="utf-8") as f:
        rules = json.load(f)
    with open(PROMPTS_PATH, "r", encoding="utf-8") as f:
        prompts = json.load(f)
    with open(TEMPLATES_PATH, "r", encoding="utf-8") as f:
        templates = json.load(f)

    rules_json = json.dumps(rules, ensure_ascii=False, indent=2)
    prompts_json = json.dumps(prompts, ensure_ascii=False, indent=2)
    templates_json = json.dumps(templates, ensure_ascii=False, indent=2)
    return (
        "// AUTO-GENERATED from shared/rules.json, shared/prompts.json & shared/templates.json.\n"
        "// Do NOT edit manually; run `python scripts/sync_shared.py` after updating shared/*.json.\n\n"
        f"export const SHARED_RULES = {rules_json};\n\n"
        f"export const SHARED_PROMPTS = {prompts_json};\n\n"
        f"export const SHARED_TEMPLATES = {templates_json};\n"
    )


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="同步或校验跨端共享规格 (shared/*.json -> extension/core/shared_spec.js)")
    parser.add_argument("--check", action="store_true", help="仅校验是否一致，不写文件")
    args = parser.parse_args()

    expected = render_shared_js()
    if args.check:
        if not os.path.exists(TARGET_JS_PATH):
            print(f"[错误] 缺少同步产物：{TARGET_JS_PATH}", file=sys.stderr)
            return 1
        with open(TARGET_JS_PATH, "r", encoding="utf-8") as f:
            actual = f.read()
        if actual.replace("\r\n", "\n") != expected.replace("\r\n", "\n"):
            print(
                "[错误] extension/core/shared_spec.js 与 shared/*.json 不一致，请运行 `python scripts/sync_shared.py`。",
                file=sys.stderr,
            )
            return 1
        print("[通过] shared/*.json 与 extension/core/shared_spec.js 完全一致。")
        return 0

    os.makedirs(os.path.dirname(TARGET_JS_PATH), exist_ok=True)
    with open(TARGET_JS_PATH, "w", encoding="utf-8", newline="\n") as f:
        f.write(expected)
    print(f"[同步] 已生成：{TARGET_JS_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
