/**
 * 本地多形态意图路由 + 动态上下文融合模块（完整对齐桌面端 templates.py）
 *
 * - 防误触与边界校验：长度校验、代码特征过滤、标点过滤、防重复增强拦截
 * - 12 种细分场景 × 差异化提问骨架
 * - 动态上下文抽取（人群对象 / 紧迫度 / 性价比 / 对比决策 / 委婉体面）
 */

import { getStyleInfo } from "./config_schema.js";

export const TEMPLATE_MARKER = "[原问:";
export const MIN_TEXT_LENGTH = 2;
export const MAX_TEXT_LENGTH = 120;

const CODE_KEYWORDS = [
  "def ",
  "import ",
  "from ",
  "class ",
  "return ",
  "function ",
  "const ",
  "let ",
  "var ",
  "public ",
  "private ",
  "#include",
  "console.log",
  "print(",
];

const CODE_PATTERNS = [
  /\{\s*\}|\{[^}\n]{2,}\}/,
  /<\/?[a-zA-Z][^>\n]*>/,
  /==|!=|=>|->|&&|\|\|/,
];

export const SCENE_NAMES = {
  health_diet: "饮食忌口",
  health_report: "体检指标解读",
  health_symptom: "症状分诊参考",
  social_reply: "高情商话术",
  practical_doc: "实用文书起草",
  blessing_post: "祝福与朋友圈",
  process_guide: "办事流程攻略",
  scam_check: "防骗与真伪核查",
  concept_explain: "大白话概念解读",
  shopping_compare: "导购选品避坑",
  howto_device: "手把手操作排障",
  cooking_recipe: "家常做菜速查",
  general: "日常贴心解答",
};

const SCENE_KEYWORDS = {
  health_diet: [
    ["能不能吃", 5], ["能吃吗", 5], ["可以吃吗", 5], ["吃什么好", 4], ["吃什么", 3],
    ["忌口", 5], ["食谱", 3], ["喝什么", 3], ["发物", 4], ["水果", 2],
    ["海鲜", 2], ["西瓜", 2], ["降血糖", 3], ["降血压", 3], ["补钙", 2],
  ],
  health_report: [
    ["体检", 5], ["化验单", 5], ["报告", 3], ["指标", 5], ["偏高", 4], ["偏低", 4],
    ["阳性", 4], ["阴性", 4], ["结节", 5], ["尿酸", 4], ["血脂", 4], ["胆固醇", 4],
    ["转氨酶", 5], ["白细胞", 5], ["血糖高", 2], ["血压高", 2],
  ],
  health_symptom: [
    ["疼", 3], ["痛", 3], ["发烧", 4], ["头晕", 4], ["失眠", 4], ["咳嗽", 4],
    ["感冒", 4], ["过敏", 4], ["拉肚子", 4], ["恶心", 3], ["挂什么科", 6],
    ["看医生", 4], ["吃什么药", 5], ["副作用", 4], ["医院", 3], ["症状", 3],
  ],
  social_reply: [
    ["怎么回复", 6], ["怎么回", 5], ["回消息", 5], ["怎么开口", 5], ["微信怎么回", 6],
    ["婉拒", 6], ["拒绝", 5], ["借钱", 4], ["道歉", 5], ["赔礼", 5],
    ["安慰", 4], ["圆场", 5], ["吵架", 4], ["高情商", 5], ["怎么说", 3],
  ],
  practical_doc: [
    ["请假条", 6], ["假条", 5], ["请假", 5], ["检讨", 6], ["通知", 4], ["申请书", 6],
    ["感谢信", 6], ["发言稿", 6], ["发言", 4], ["自我介绍", 6], ["总结", 3],
    ["证明", 4], ["写一个", 2], ["写个", 2], ["帮我写", 2], ["起草", 5], ["致辞", 5],
  ],
  blessing_post: [
    ["祝福语", 6], ["祝福", 4], ["朋友圈", 6], ["配文", 5], ["贺词", 6],
    ["生日快乐", 5], ["拜年", 5], ["乔迁", 5], ["晒图", 5], ["发圈", 6],
    ["文案", 3], ["新年", 3], ["结婚", 3],
  ],
  process_guide: [
    ["怎么办理", 6], ["异地就医", 6], ["备案", 6], ["补办", 6], ["在哪里办", 6],
    ["流程", 4], ["手续", 5], ["材料", 4], ["报销", 5], ["过户", 5],
    ["挂失", 5], ["预约", 4], ["怎么办", 2], ["申请", 3],
  ],
  scam_check: [
    ["骗局", 6], ["是骗子", 6], ["靠谱吗", 6], ["真的吗", 5], ["可信吗", 6],
    ["中奖", 4], ["刷单", 6], ["高收益", 5], ["保健品", 4], ["推销", 4],
    ["链接", 3], ["防骗", 6], ["安全吗", 4],
  ],
  concept_explain: [
    ["是什么意思", 6], ["啥意思", 6], ["解释一下", 5], ["通俗讲", 6], ["什么是", 4],
    ["政策", 4], ["原理", 5], ["为什么", 3], ["区别", 4], ["规定", 3],
    ["新闻", 3], ["划算吗", 3], ["LPR", 5], ["降息", 4], ["医保", 3],
  ],
  shopping_compare: [
    ["哪个好", 6], ["怎么选", 6], ["值得买", 6], ["性价比", 5], ["避坑", 5],
    ["买什么", 5], ["推荐", 4], ["对比", 4], ["牌子", 4], ["型号", 4],
    ["预算", 4], ["多少钱", 2], ["买哪款", 6],
  ],
  howto_device: [
    ["怎么调", 5], ["怎么设置", 6], ["怎么关", 5], ["怎么开", 4], ["打不开", 6],
    ["连不上", 6], ["没声音", 6], ["卡顿", 5], ["不排水", 6], ["不制冷", 6],
    ["字体", 4], ["微信", 2], ["手机", 2], ["电视", 3], ["洗衣机", 4],
    ["空调", 3], ["路由器", 5], ["坏了", 5], ["怎么用", 4],
  ],
  cooking_recipe: [
    ["怎么做", 4], ["好吃", 4], ["菜谱", 6], ["炖", 3], ["炒", 3], ["红烧", 5],
    ["煲汤", 5], ["腌制", 5], ["几分钟", 4], ["放多少", 4], ["配料", 5],
    ["去腥", 5], ["蒸", 3], ["煮", 2],
  ],
};

const AUDIENCE_RULES = [
  [["老人", "爸", "妈", "爷爷", "奶奶", "外公", "外婆", "长辈", "老年人", "退休"], "长辈/老人", "家里长辈"],
  [["孩子", "小孩", "宝宝", "娃", "儿子", "女儿", "小朋友", "儿童"], "孩子/儿童", "家里孩子"],
  [["孕妇", "怀孕", "哺乳", "月子"], "孕产妇", "孕期/哺乳期家人"],
  [["领导", "老板", "上司", "经理", "主管", "老师"], "领导/师长", "领导或师长"],
  [["亲戚", "姑", "姨", "舅", "叔", "嫂", "表哥", "表姐"], "亲戚", "亲戚"],
  [["朋友", "闺蜜", "兄弟", "同事", "同学"], "朋友/同事", "朋友或同事"],
];

function includesAny(text, keywords) {
  return keywords.some((kw) => text.includes(kw));
}

export function detectSignals(text) {
  let audienceTag = "";
  let audiencePhrase = "";
  for (const [keywords, tag, phrase] of AUDIENCE_RULES) {
    if (includesAny(text, keywords)) {
      audienceTag = tag;
      audiencePhrase = phrase;
      break;
    }
  }

  const isUrgent = includesAny(text, ["急", "马上", "立刻", "今天", "现在", "紧急", "在线等"]);
  const isBudget = includesAny(text, ["省钱", "便宜", "实惠", "性价比", "免费", "平价", "预算"]);
  const isCompare = includesAny(text, ["还是", "哪个", "对比", "区别", "比起来", "选哪"]);
  const isOnline = includesAny(text, ["手机", "微信", "支付宝", "网上", "小程序", "在家"]);
  const isGentle = includesAny(text, ["委婉", "不得罪", "留面子", "好听点", "柔和", "不伤和气"]);

  const tags = [];
  if (audienceTag) tags.push(audienceTag);
  if (isUrgent) tags.push("紧急");
  if (isBudget) tags.push("看重性价比");
  if (isCompare) tags.push("对比决策");
  if (isGentle) tags.push("委婉体面");

  return {
    audienceTag,
    audiencePhrase,
    isUrgent,
    isBudget,
    isCompare,
    isOnline,
    isGentle,
    tags,
  };
}

export function shouldEnhance(text) {
  if (!text || !String(text).trim()) {
    return { ok: false, reason: "输入框为空或未抓取到有效文本" };
  }

  const cleaned = String(text).trim();

  if (
    cleaned.includes(TEMPLATE_MARKER) ||
    cleaned.includes("【我的原始需求】") ||
    cleaned.includes("（原始问题：")
  ) {
    return { ok: false, reason: "检测到内容已增强过，防止重复套娃" };
  }

  if (!/[\u4e00-\u9fffA-Za-z0-9]/.test(cleaned)) {
    return { ok: false, reason: "仅包含标点或符号，无有效文本内容，跳过增强" };
  }

  const length = cleaned.length;
  if (length < MIN_TEXT_LENGTH) {
    return { ok: false, reason: `文本过短（${length} 字 < ${MIN_TEXT_LENGTH} 字），跳过增强` };
  }
  if (length > MAX_TEXT_LENGTH) {
    return {
      ok: false,
      reason: `文本过长（${length} 字 > ${MAX_TEXT_LENGTH} 字，疑似长文或完整指令），跳过增强`,
    };
  }

  const lowerText = cleaned.toLowerCase();
  for (const kw of CODE_KEYWORDS) {
    if (lowerText.includes(kw)) {
      return { ok: false, reason: `检测到代码关键字 \`${kw.trim()}\`，跳过增强以防破坏代码` };
    }
  }

  for (const pattern of CODE_PATTERNS) {
    if (pattern.test(cleaned)) {
      return { ok: false, reason: "检测到编程符号/标签特征，跳过增强以防破坏代码" };
    }
  }

  return { ok: true, reason: "" };
}

export function classifyIntent(text) {
  const cleaned = String(text || "").trim();
  let bestScene = "general";
  let bestScore = 0;

  for (const [sceneId, keywordWeights] of Object.entries(SCENE_KEYWORDS)) {
    let score = 0;
    for (const [keyword, weight] of keywordWeights) {
      if (cleaned.includes(keyword)) {
        score += weight;
      }
    }
    if (score > bestScore) {
      bestScore = score;
      bestScene = sceneId;
    }
  }

  if (bestScore <= 0) {
    return { sceneId: "general", sceneName: SCENE_NAMES.general, score: 0 };
  }

  return { sceneId: bestScene, sceneName: SCENE_NAMES[bestScene], score: bestScore };
}

export function buildEnhancedPrompt(text, style = "plain", userProfile = "", recentContext = "") {
  const cleaned = String(text || "").trim();
  const { sceneId, sceneName } = classifyIntent(cleaned);
  const sig = detectSignals(cleaned);

  const aud = sig.audiencePhrase;
  const urgentHead = sig.isUrgent ? "我现在比较急，请先把立刻要做的第一步放最前面。" : "";
  const compareTail = sig.isCompare ? "涉及多个选项时，直接用一张简明对比表列出优缺点。" : "";

  let body = "";

  if (sceneId === "health_diet") {
    const who = aud ? `给${aud}吃，` : "";
    body =
      `${who}关于「${cleaned}」，请直接按红绿灯清单给我讲明白（先加一句仅供参考）：\n` +
      "🟢 能不能吃 + 每次最多吃多少、什么时间吃最稳妥；\n" +
      "🟡 吃的时候有什么搭配讲究；\n" +
      "🔴 哪些类似食物要避雷，以及更安全的替代选择。\n" +
      "全程大白话、别长篇大论。";
  } else if (sceneId === "health_report") {
    const who = aud ? `这是${aud}的情况：` : "";
    body =
      `${who}「${cleaned}」。我看不懂专业医学词，请像耐心的门诊医生一样用生活例子打比方告诉我：\n` +
      "1. 先给句定心丸：这事大概严不严重，常见是什么原因引起的？\n" +
      "2. 接下来该复查还是直接看病？如果要去医院，挂【什么科】最对口？\n" +
      "3. 平时饮食和作息最该改掉哪 2~3 个习惯？\n" +
      "（开头提示非医疗诊断即可；如果缺具体数值，最后顺便问我一句。）";
  } else if (sceneId === "health_symptom") {
    const who = aud ? `${aud}遇到这个情况：` : "";
    body =
      `${urgentHead}${who}「${cleaned}」。请按轻重缓急帮我分三档判断（加一句仅供参考）：\n` +
      "【居家观察】大概率是什么原因，在家能做哪些安全缓解措施？\n" +
      "【尽快门诊】持续多久或什么情况该去医院，直接挂哪个科？\n" +
      "【立刻急诊红线】出现哪 2~3 种危险信号必须马上去急诊？\n" +
      "重点请加粗，最后可以问我 1~2 个症状细节帮你继续收窄。";
  } else if (sceneId === "social_reply") {
    const who = aud ? `对方是${aud}，` : "";
    const toneNote = sig.isGentle
      ? "重点是把面子给足、尽量不伤和气。"
      : "语气要像真人发微信，自然不尴尬。";
    body =
      `${who}遇到这事不知道怎么回：「${cleaned}」。${toneNote}\n` +
      "别讲大道理，直接给我 3 条能直接复制发微信的短回复：\n" +
      "- 一条【温和兜底版】\n" +
      "- 一条【礼貌但划清边界版】\n" +
      "- 如果对方听完还继续追问，再给一句【顺势收尾话术】。";
  } else if (sceneId === "practical_doc") {
    const who = aud ? `这是要发给${aud}的：` : "";
    body =
      `${who}帮我写一下「${cleaned}」。\n` +
      "直接出 2 份拿来就能用的成品，别写废话：\n" +
      "① 【正式书面版】（带称呼与落款，需要我填姓名/日期的地方用【】空出来）；\n" +
      "② 【微信精简版】（三五句话说清楚，适合手机直接发）。";
  } else if (sceneId === "blessing_post") {
    const who = aud ? `面向${aud}，` : "";
    body =
      `${who}想发一段内容：「${cleaned}」。\n` +
      "直接给我 4 条拿来就能发的短文案，每条控制在 50 字以内：\n" +
      "风格分别覆盖【走心真诚】【轻松俏皮】【大气简短】【带点小幽默】。\n" +
      "要求：拒绝烂大街鸡汤和 AI 套话，不需要任何解释，直接列正文。";
  } else if (sceneId === "process_guide") {
    const who = aud ? `帮${aud}办这件事：` : "";
    const onlineTip = sig.isOnline
      ? "优先告诉我能不能在手机（微信/支付宝/政务小程序）上直接办完，"
      : "先说能不能手机线上办，";
    body =
      `${urgentHead}${who}「${cleaned}」。请直接给一份保姆级办事通关清单：\n` +
      `1. ${onlineTip}具体搜哪个小程序或去哪个窗口；\n` +
      "2. 提前备好哪几样材料（用清单列出来）；\n" +
      "3. 一步步操作流程，以及最容易白跑一趟的【避坑提醒】。\n" +
      "若各地政策不同，先按全国通用做法讲，最后问我所在城市。";
  } else if (sceneId === "scam_check") {
    const who = aud ? `${aud}碰到了这个事：` : "";
    body =
      `${urgentHead}${who}「${cleaned}」。请直接从【防骗核查】角度帮我把关：\n` +
      "- 第一句先亮明判断：这大概率是正规的、擦边推销，还是典型骗局？\n" +
      "- 拆解它最常见的套路或风险点在哪里；\n" +
      "- 给 2 条立刻能验证真假的笨办法，以及绝对不能做的底线（比如转账、点链接、给验证码）。";
  } else if (sceneId === "concept_explain") {
    body = (
      `「${cleaned}」这个我没太搞明白，请别照搬百科，按三步剥洋葱讲透：\n` +
      "第一步：用一句大白话翻译，它到底是个啥；\n" +
      "第二步：拿日常生活中买菜、存钱之类的小事打个比方；\n" +
      "第三步：说清楚它跟我普通人的生活或钱包有什么实际关系。\n" +
      compareTail
    ).trim();
  } else if (sceneId === "shopping_compare") {
    const who = aud ? `打算给${aud}买，` : "";
    const budgetTip = sig.isBudget ? "我比较看重性价比、不想花冤枉钱。" : "";
    body = (
      `${who}想搞清楚「${cleaned}」。${budgetTip}\n` +
      "请像懂行的朋友一样给我一份避坑导购：\n" +
      "1. 挑选时只看哪 2~3 个硬指标就够了，哪些宣传词纯属智商税；\n" +
      "2. 按【入门实用 / 主流性价比 / 一步到位】三个档位给选购方向；\n" +
      "3. 加粗提醒最容易踩的 2 个坑。\n" +
      compareTail
    ).trim();
  } else if (sceneId === "howto_device") {
    const who = aud ? `要教${aud}操作，` : "";
    body =
      `${urgentHead}${who}遇到了操作/设备问题：「${cleaned}」。\n` +
      "请像手把手教家里长辈一样写步骤：\n" +
      "- 每一步只写一个动作，点屏幕哪个位置、图标长什么样都写清楚（例如：点右下角【我】→【设置】）；\n" +
      "- 如果是设备故障，按从简单到复杂的顺序给 3 个最常见的排查动作，别一上来就让我拆机。";
  } else if (sceneId === "cooking_recipe") {
    const who = aud ? `做给${aud}吃，` : "";
    body =
      `${who}想做这道菜：「${cleaned}」。别写美食散文，直接给家常厨房速查卡：\n` +
      "- 【备料清单】主料和调料精确到“几勺/几克/几片”；\n" +
      "- 【实操步骤】写清楚火候大小和大概几分钟；\n" +
      "- 【防翻车秘诀】点出最容易做老、做腥或粘锅的那 1 个关键细节。";
  } else {
    const who = aud ? `这是关于${aud}的问题：` : "";
    const budgetTip = sig.isBudget ? "优先给省钱、实惠的做法。" : "";
    body = (
      `${urgentHead}${who}「${cleaned}」。${budgetTip}\n` +
      "请第一句话直接给核心结论，然后用 1、2、3 分点把具体做法写清楚，重点加粗、全程大白话。\n" +
      compareTail +
      "如果我没说清前提，先按最常见情况回答，最后再顺口问我 1~2 个补充问题。"
    ).trim();
  }

  const styleInfo = getStyleInfo(style);
  const extraLines = [];
  if (styleInfo.id === "concise" || styleInfo.id === "detailed") {
    extraLines.push(styleInfo.localHint);
  }

  const cleanProfile = String(userProfile || "").trim();
  if (cleanProfile) {
    let compact = cleanProfile
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean)
      .join("；");
    if (compact.length > 120) {
      compact = compact.slice(0, 120).replace(/[；，,\s]+$/, "") + "...";
    }
    if (compact) {
      extraLines.push(`补充背景：${compact}（仅与本问题相关时参考）。`);
    }
  }

  const cleanCtx = String(recentContext || "").trim();
  if (cleanCtx) {
    const shortCtx = cleanCtx.length > 80 ? cleanCtx.slice(0, 80) + "…" : cleanCtx;
    body = `承接上一轮对话（「${shortCtx}」），${body}`;
  }

  if (extraLines.length > 0) {
    body = `${body}\n${extraLines.join("\n")}`;
  }

  return {
    enhancedText: `${body}\n${TEMPLATE_MARKER}${cleaned}]`,
    sceneId,
    sceneName,
    tags: sig.tags,
  };
}
