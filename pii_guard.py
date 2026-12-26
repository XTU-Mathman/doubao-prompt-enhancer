"""
本地 PII 敏感信息自动脱敏与无损还原中间件（v3.5）

面向泛大众及中老年用户的隐私安全防线：
- 在发送任何文本至云端 LLM 之前，本地识别并替换为占位符：
  1. 18 位中国大陆居民身份证号 -> [证件号N]
  2. 16~19 位银行卡号（含空格/连字符分隔）-> [卡号N]
  3. 11 位中国大陆手机号 -> [手机号N]
  4. 电子邮箱地址 -> [邮箱N]
- 敏感明文绝不离开本机，也不写入运行日志；大模型返回改写结果后，再在本地无损还原。
"""

import re
from typing import Dict, List, Tuple

# 按长度与特征优先级顺序脱敏，防止手机号子串误伤身份证号或银行卡号
_ID_CARD_RE = re.compile(
    r"(?<![0-9A-Za-z])([1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx])(?![0-9A-Za-z])"
)
_BANK_CARD_RE = re.compile(
    r"(?<!\d)((?:\d{4}[\s-]?){3,4}\d{3,4})(?!\d)"
)
_PHONE_RE = re.compile(
    r"(?<!\d)(1[3-9]\d[\s-]?\d{4}[\s-]?\d{4})(?!\d)"
)
_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})(?![A-Za-z0-9._%+-])"
)


def _is_valid_bank_card_digits(raw: str) -> bool:
    digits = re.sub(r"\D", "", raw)
    return 16 <= len(digits) <= 19


def mask_pii(text: str, existing_mapping: Dict[str, str] = None) -> Tuple[str, Dict[str, str]]:
    """
    对文本中的敏感个人信息执行本地脱敏，返回 (脱敏文本, 占位符->原文映射表)。
    可传入已有 mapping 以在原句与上文间复用编号不冲突。
    """
    source = str(text or "")
    mapping: Dict[str, str] = dict(existing_mapping) if existing_mapping else {}
    reverse: Dict[str, str] = {v: k for k, v in mapping.items()}

    counters: Dict[str, int] = {
        "证件号": sum(1 for k in mapping if k.startswith("[证件号")),
        "卡号": sum(1 for k in mapping if k.startswith("[卡号")),
        "手机号": sum(1 for k in mapping if k.startswith("[手机号")),
        "邮箱": sum(1 for k in mapping if k.startswith("[邮箱")),
    }

    def _alloc(label: str, raw_val: str) -> str:
        if raw_val in reverse:
            return reverse[raw_val]
        counters[label] += 1
        token = f"[{label}{counters[label]}]"
        mapping[token] = raw_val
        reverse[raw_val] = token
        return token

    result = _ID_CARD_RE.sub(lambda m: _alloc("证件号", m.group(1)), source)

    def _bank_repl(m: re.Match) -> str:
        val = m.group(1)
        if not _is_valid_bank_card_digits(val):
            return val
        return _alloc("卡号", val)

    result = _BANK_CARD_RE.sub(_bank_repl, result)
    result = _PHONE_RE.sub(lambda m: _alloc("手机号", m.group(1)), result)
    result = _EMAIL_RE.sub(lambda m: _alloc("邮箱", m.group(1)), result)

    return result, mapping


def restore_pii(text: str, mapping: Dict[str, str]) -> str:
    """将大模型返回文本中的占位符无损还原为原始敏感信息。"""
    result = str(text or "")
    if not mapping:
        return result
    for token, original in mapping.items():
        if token in result:
            result = result.replace(token, original)
    return result


def summarize_masked_types(mapping: Dict[str, str]) -> List[str]:
    """返回本次脱敏命中的类型名称（脱敏日志/UI 提示用，绝不包含明文）。"""
    types: List[str] = []
    for label in ("证件号", "卡号", "手机号", "邮箱"):
        if any(k.startswith(f"[{label}") for k in mapping):
            types.append(label)
    return types
