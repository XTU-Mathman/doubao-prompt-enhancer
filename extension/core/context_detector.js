/**
 * 多轮追问上下文感知检测模块（v3.2）
 *
 * 识别用户在多轮对话中的省略/指代追问（如“那它多少钱”“换老人能吃吗”“第二步看不懂”），
 * 决定是否附带上一轮只读对话摘要供改写器补全指代；完整独立提问绝不误带历史。
 */

const PRONOUN_OR_REF_PATTERNS = [
  /^(那|那如果|那要是|如果换|换成|要是换|还有|另外|顺便|继续|接着|然后|再问)/,
  /(它|这个|那个|这种|那种|这款|那款|这俩|那俩|前者|后者|上面|刚才|刚刚|前面|上一段)/,
  /(第一步|第二步|第三步|第[一二三四五1-5]点|下一步)/,
];

const ELLIPSIS_FOLLOWUP_PATTERNS = [
  /^(多少钱|贵不贵|划算吗|靠谱吗|怎么买|怎么用|怎么选|怎么吃|能吃吗|副作用|有副作用|忌口|注意事项|有效期|保质期|区别|对比|为什么|具体点|详细点|举个例子|太长了|简单点|说人话|白话点)/,
  /(呢[？?]?$|吗[？?]?$)/,
];

const STANDALONE_ENTITY_HINT_RE =
  /(西瓜|红烧肉|鲈鱼|尿酸|结节|转氨酶|医保|异地就医|护眼台灯|血压计|身份证|微信|路由器|请假条|感谢信|祝福语|朋友圈|保健品|LPR|头孢|痛风)/;

const UI_NOISE_PATTERNS = [
  /^(复制|点赞|踩|分享|重新生成|朗读|播放|编辑|继续生成|深度思考|联网搜索|已深度思考)$/i,
];

export function isFollowUpQuery(text) {
  const cleaned = String(text || "").trim();
  if (!cleaned || cleaned.length > 26) {
    return { isFollowUp: false, matchedHints: [] };
  }

  const matchedHints = [];
  for (const re of PRONOUN_OR_REF_PATTERNS) {
    const m = cleaned.match(re);
    if (m) matchedHints.push(m[0]);
  }

  // 强指代词或承接词直接命中
  if (matchedHints.length > 0) {
    return { isFollowUp: true, matchedHints };
  }

  // 极短无主语省略追问（<= 14 字且不含明确独立主实体）
  if (cleaned.length <= 14 && !STANDALONE_ENTITY_HINT_RE.test(cleaned)) {
    const headMatch = cleaned.match(ELLIPSIS_FOLLOWUP_PATTERNS[0]);
    if (headMatch) {
      matchedHints.push(headMatch[0]);
      return { isFollowUp: true, matchedHints };
    }
    if (cleaned.length <= 8 && ELLIPSIS_FOLLOWUP_PATTERNS[1].test(cleaned)) {
      matchedHints.push("短句追问");
      return { isFollowUp: true, matchedHints };
    }
  }

  return { isFollowUp: false, matchedHints: [] };
}

export function sanitizeContext(rawContext, maxChars = 140) {
  const lines = String(rawContext || "")
    .replace(/\u200B/g, "")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.length >= 2 && !UI_NOISE_PATTERNS.some((re) => re.test(line)));

  const joined = lines.join(" ").replace(/\s+/g, " ").trim();
  if (!joined) return "";
  if (joined.length <= maxChars) return joined;
  return joined.slice(0, Math.max(20, maxChars - 1)).trim() + "…";
}
