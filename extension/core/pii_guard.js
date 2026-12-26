/**
 * 本地 PII 敏感信息自动脱敏与无损还原中间件（v3.5，对齐 pii_guard.py）
 *
 * 在发往云端 LLM 之前自动屏蔽：
 * - 18 位身份证号 -> [证件号N]
 * - 16~19 位银行卡号 -> [卡号N]
 * - 11 位大陆手机号 -> [手机号N]
 * - 电子邮箱 -> [邮箱N]
 * 敏感明文永不发往第三方模型，返回后在本地无损还原。
 */

const ID_CARD_RE =
  /(?<![0-9A-Za-z])([1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx])(?![0-9A-Za-z])/g;
const BANK_CARD_RE = /(?<!\d)((?:\d{4}[\s-]?){3,4}\d{3,4})(?!\d)/g;
const PHONE_RE = /(?<!\d)(1[3-9]\d[\s-]?\d{4}[\s-]?\d{4})(?!\d)/g;
const EMAIL_RE =
  /(?<![A-Za-z0-9._%+-])([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})(?![A-Za-z0-9._%+-])/g;

function isValidBankCardDigits(raw) {
  const digits = String(raw || "").replace(/\D/g, "");
  return digits.length >= 16 && digits.length <= 19;
}

export function maskPII(text, existingMapping = null) {
  const source = String(text || "");
  const mapping = existingMapping ? { ...existingMapping } : {};
  const reverse = {};
  for (const [token, orig] of Object.entries(mapping)) {
    reverse[orig] = token;
  }

  const counters = {
    证件号: Object.keys(mapping).filter((k) => k.startsWith("[证件号")).length,
    卡号: Object.keys(mapping).filter((k) => k.startsWith("[卡号")).length,
    手机号: Object.keys(mapping).filter((k) => k.startsWith("[手机号")).length,
    邮箱: Object.keys(mapping).filter((k) => k.startsWith("[邮箱")).length,
  };

  function alloc(label, rawVal) {
    if (reverse[rawVal]) return reverse[rawVal];
    counters[label] += 1;
    const token = `[${label}${counters[label]}]`;
    mapping[token] = rawVal;
    reverse[rawVal] = token;
    return token;
  }

  let masked = source.replace(ID_CARD_RE, (_m, val) => alloc("证件号", val));
  masked = masked.replace(BANK_CARD_RE, (_m, val) =>
    isValidBankCardDigits(val) ? alloc("卡号", val) : val
  );
  masked = masked.replace(PHONE_RE, (_m, val) => alloc("手机号", val));
  masked = masked.replace(EMAIL_RE, (_m, val) => alloc("邮箱", val));

  return {
    masked,
    mapping,
    count: Object.keys(mapping).length,
  };
}

export function restorePII(text, mapping) {
  let result = String(text || "");
  if (!mapping || typeof mapping !== "object") return result;
  for (const [token, orig] of Object.entries(mapping)) {
    if (result.includes(token)) {
      result = result.split(token).join(orig);
    }
  }
  return result;
}
