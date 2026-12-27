/**
 * 输出后置校验器（Output Guardrail，v3.6，对齐 output_guard.py）
 */

const SELF_ANSWER_PATTERNS = [
  /(?:比如|例如|推荐吃|就选|选低糖的|首选|像|换成|推荐)[：:\s]*(?:柚子|草莓|苹果|梨|香蕉|蓝莓|葡萄|芒果|燕麦|鸡蛋|牛奶|布洛芬|阿莫西林|鱼跃|欧姆龙|靖港古镇)/,
  /(?:带卡去挂号|医生开单后|直接刷医保|当场结|先挂号再|直接去窗口|到医院挂.{1,6}科就行|材料带齐就行|流程是[：:]|审核后钱直接打)/,
  /(?:一般建议|通常建议|建议每天|通常是因为|大概率是因为|属于正常现象|不需要手术|不用太担心|可以放心吃|最好少吃|尽量别买甜的|别买甜的|得挑含糖低的|别买.{1,15}甜的|预算少的选|贵的反而不一定好|比较合适[；。，]|能吃[，,]但|先别信|十有八九是骗子|记住[：:]|别回电话|更别转账|真奖品都是送的|想解馋可以换成|一次别超过)/,
  /(?:^|[。！？\n])\s*(?:第一步|步骤[一1]|首先)[：:][^？?]{4,}/,
  /(?:^\s*1[.、]\s*|\s+2[.、]\s*)/,
];

const DIRECT_SALUTATION_RE =
  /^(?:领导|老板|上司|经理|老师|妈|妈妈|老妈|爸|爸爸|老爸|亲爱的|各位|哎呀)[，,：:!！]/;
const WRITE_OR_ASK_MARKER_RE =
  /(?:帮我写|写一|写个|写几|起草|给我|出[0-9一二三四]份|模板|文案|祝福语|配文|怎么写|咋写|怎么回|咋回|怎么教|咋教|教我|一步步|告诉我|请问|我想问)/;
const ARTIFACT_QUERY_RE =
  /(?:帮我写|写一个|写个|起草|请假条|病假条|感谢信|申请书|祝福语|配文|发圈|贺词|道歉|圆场|怎么回复|怎么回)/;
const REQUEST_FRAMING_RE =
  /(?:请问|请帮我|帮我|请教我|教我|告诉我|请列|请写|请解释|请分析|请判断|请说说|说说|讲讲|列一下|推荐.{0,4}什么|怎么|咋|哪|啥|什么|吗|呢|？|\?)/;

const QUESTION_MARKER_RE =
  /[？?]|(?:吗|呢|啥|什么|怎么|咋|哪|几|靠谱|可信|严不严重|能不能|可以吃|有没有|为什么|划算|合适)/;

const REQUEST_INTENT_RE =
  /[？?]|(?:请问|告诉我|帮我|给我|说说|讲讲|列一下|推荐|教我|写|起草|分析|判断|核查|解释|怎么|咋|哪|啥|什么|吗|呢|能不能|可不可以|行不行|严不严重|靠谱|划算|注意|合适)/;

const SUBJECT_GROUPS = [
  [["我妈", "妈妈", "母亲", "老妈"], ["妈", "母亲", "老人", "长辈"], "母亲/长辈"],
  [["我爸", "爸爸", "父亲", "老爸"], ["爸", "父亲", "老人", "长辈"], "父亲/长辈"],
  [["孩子", "小孩", "宝宝", "儿童", "娃"], ["孩子", "小孩", "宝宝", "儿童", "娃", "小朋友"], "孩子"],
  [
    ["老人", "老年人", "长辈", "爷爷", "奶奶", "外公", "外婆"],
    ["老人", "老年", "长辈", "爷爷", "奶奶", "外公", "外婆", "爸", "妈"],
    "老人/长辈",
  ],
  [["孕妇", "怀孕", "哺乳"], ["孕妇", "孕", "哺乳", "月子"], "孕产妇"],
  [["领导", "老板", "上司", "经理"], ["领导", "老板", "上司", "经理", "主管"], "领导/老板"],
  [["亲戚"], ["亲戚", "家里人", "长辈"], "亲戚"],
  [["朋友", "同事", "同学", "闺蜜"], ["朋友", "同事", "同学", "闺蜜", "兄弟"], "朋友/同事"],
];

export function isSelfAnswering(original, rewritten) {
  const orig = String(original || "").trim();
  const out = String(rewritten || "").trim();
  if (!out) return true;
  if (SELF_ANSWER_PATTERNS.some((re) => re.test(out))) return true;
  if (DIRECT_SALUTATION_RE.test(out)) {
    if (ARTIFACT_QUERY_RE.test(orig) && !WRITE_OR_ASK_MARKER_RE.test(out)) {
      return true;
    }
    if (/(?:教我爸|教我妈|教爸|教妈)/.test(orig) && /^(?:爸|妈|老爸|老妈)[，,]/.test(out)) {
      return true;
    }
  }
  if (out.length >= 24 && !REQUEST_FRAMING_RE.test(out)) {
    return true;
  }
  return false;
}

export function validateRewrite(original, rewritten) {
  const orig = String(original || "").trim();
  const out = String(rewritten || "").trim();
  const issues = [];

  if (!out) {
    return { ok: false, issues: ["empty_output"] };
  }

  if (isSelfAnswering(orig, out)) {
    issues.push("self_answer");
  }

  if (QUESTION_MARKER_RE.test(orig) && !REQUEST_INTENT_RE.test(out)) {
    issues.push("lost_question_intent");
  }

  for (const [origKws, allowedKws, label] of SUBJECT_GROUPS) {
    if (origKws.some((kw) => orig.includes(kw))) {
      if (!allowedKws.some((kw) => out.includes(kw))) {
        issues.push(`dropped_subject:${label}`);
        break;
      }
    }
  }

  const maxAllowedLen = Math.max(orig.length * 4, 130);
  if (out.length > maxAllowedLen) {
    issues.push("too_long");
  }

  return { ok: issues.length === 0, issues };
}

export function buildCorrectionHint(issues) {
  const notes = [];
  if (issues.includes("self_answer") || issues.includes("lost_question_intent")) {
    notes.push("上一版误写成直接回答或成品了；请改用“请问/请帮我/教我”开头，只向AI提出请求，不要给出答案或成品正文");
  }
  for (const item of issues) {
    if (item.startsWith("dropped_subject:")) {
      notes.push(`必须明确保留原句中的人物对象（${item.slice("dropped_subject:".length)}）`);
    }
  }
  if (issues.includes("too_long")) {
    notes.push("精简篇幅，控制在80字以内");
  }
  return notes.length > 0 ? notes.join("；") : "请严格只输出一句自然简短的第一人称提问";
}
