import { parseChapterPackage } from "../chapter/adapter";
import type { ChapterPackage } from "../chapter/package-schema";
import type { AssessmentMap } from "../chapter/LearningRuntime";

export type RoadmapNode = {
  id: string;
  title: string;
  description: string;
  contentStatus: "尚未覆盖" | "已讲解" | "已练习" | "已验证";
  masteryStatus: "未知" | "学习中" | "基本掌握" | "已验证掌握";
  evidence: string;
  current?: boolean;
};

export const sampleRoadmap: RoadmapNode[] = [
  {
    id: "market-language",
    title: "读懂市场的基本语言",
    description: "价格、数量、需求与供给",
    contentStatus: "已验证",
    masteryStatus: "已验证掌握",
    evidence: "能够准确解释价格与需求量的关系。",
  },
  {
    id: "curve-change",
    title: "判断曲线为什么移动",
    description: "区分沿曲线移动与曲线本身移动",
    contentStatus: "已练习",
    masteryStatus: "基本掌握",
    evidence: "概念判断正确，但还需要迁移到陌生情境。",
    current: true,
  },
  {
    id: "equilibrium",
    title: "推演均衡的变化",
    description: "同时追踪价格与成交量",
    contentStatus: "尚未覆盖",
    masteryStatus: "未知",
    evidence: "等待完成当前前置节点。",
  },
  {
    id: "news-analysis",
    title: "解释一条真实经济新闻",
    description: "综合使用供需框架",
    contentStatus: "尚未覆盖",
    masteryStatus: "未知",
    evidence: "最终综合任务。",
  },
];

function requireChapter(input: unknown): ChapterPackage {
  const parsed = parseChapterPackage(input);
  if (!parsed.ok) {
    throw new Error(`Invalid sample chapter: ${parsed.issues.map((issue) => issue.path).join(", ")}`);
  }
  return parsed.chapter;
}

export const sampleAssessment: AssessmentMap = {
  "choice-weather": {
    kind: "choice",
    correct_option_ids: ["shift-right"],
    explanation: "天气变热是冰淇淋价格之外的条件，它改变了每个价格下的购买意愿，所以整条需求曲线向右移动。",
    allow_retry: true,
  },
  "order-reasoning": {
    kind: "ordering",
    correct_item_ids: ["identify", "classify", "direction"],
    explanation: "先找出发生变化的条件，再判断它在曲线内还是曲线外，最后判断移动方向。",
  },
  "match-causes": {
    kind: "matching",
    correct_pairs: {
      price: "along",
      income: "shift",
      preference: "shift",
    },
    explanation: "商品自身价格改变曲线上的位置；收入与偏好属于曲线外部条件。",
  },
};

export const sampleChapter = requireChapter({
  schema_version: "chapter-package-v1",
  chapter_id: "chapter-02",
  version: 1,
  title: "看懂一条需求曲线的两种变化",
  learning_goal: "面对一个新情境，能够判断是沿需求曲线移动，还是需求曲线本身移动。",
  estimated_minutes: 24,
  render_spec: {
    root: "root",
    elements: {
      root: {
        type: "ChapterRoot",
        props: {},
        children: [
          "section-intro", "section-rule", "image-market", "choice-weather", "hint-weather",
          "section-method", "order-reasoning", "section-transfer", "match-causes",
          "synthesis", "summary", "confidence", "feedback", "sources",
        ],
      },
      "section-intro": {
        type: "Section",
        props: { label: "01 · 建立直觉", title: "同一条曲线，还是一条新曲线？", purpose: "先从变化发生在哪里开始判断" },
        children: ["intro-text", "concept-two-moves", "example-coffee"],
      },
      "intro-text": {
        type: "RichText",
        props: {
          content: "看到需求量发生变化时，我们很容易笼统地说“需求变了”。但在经济学里，这句话可能指向两个完全不同的动作。\n\n**商品自身价格变化**时，消费者只是在原来的选择关系上换了一个位置；**价格之外的条件变化**时，原有关系本身被改写了。",
        },
        children: [],
      },
      "concept-two-moves": {
        type: "Concept",
        props: {
          title: "先问：变化的原因是不是商品自身价格？",
          body: "如果是，沿原曲线移动；如果不是，再判断这个外部条件让每个价格下的购买意愿增加还是减少。",
        },
        children: [],
      },
      "example-coffee": {
        type: "Example",
        props: {
          title: "咖啡降价",
          body: "咖啡本身价格下降，购买量上升。消费者从原需求曲线上的一个点移动到另一个点，曲线没有换。",
          kind: "example",
        },
        children: [],
      },
      "section-rule": {
        type: "Section",
        props: { label: "02 · 一条规则", title: "原因决定动作，动作决定画法", purpose: "把直觉压缩成可重复使用的判断规则" },
        children: ["rule-text", "misconception"],
      },
      "rule-text": {
        type: "RichText",
        props: {
          content: "把需求曲线看成一张“条件不变时的选择地图”。横轴是购买数量，纵轴是商品自身价格。\n\n- 自身价格改变：地图没变，人沿着地图走。\n- 收入、偏好、相关商品价格、预期或消费者数量改变：地图的地形变了，需要画一条新曲线。",
        },
        children: [],
      },
      misconception: {
        type: "Callout",
        props: {
          tone: "misconception",
          title: "“购买量增加”不等于“需求增加”",
          body: "前者可能只是价格下降后的沿曲线移动；只有外部条件改变了整套购买意愿时，才说需求增加。",
        },
        children: [],
      },
      "image-market": {
        type: "Image",
        props: {
          src: "https://images.pexels.com/photos/302899/pexels-photo-302899.jpeg?auto=compress&cs=tinysrgb&w=1200",
          alt: "咖啡师正在制作咖啡，用于思考咖啡价格与消费者购买选择",
          caption: "同一个咖啡市场里，价格变化与偏好变化会留下不同的曲线痕迹。",
          attribution: "Photo by Chevanon Photography on Pexels",
          aspect: "wide",
        },
        children: [],
      },
      "choice-weather": {
        type: "ChoiceQuestion",
        props: {
          prompt: "天气突然变热，冰淇淋需求发生什么变化？",
          selection: "single",
          options: [
            { id: "along", label: "沿原需求曲线向右下方移动" },
            { id: "shift-right", label: "需求曲线整体向右移动" },
            { id: "shift-left", label: "需求曲线整体向左移动" },
          ],
          interaction_id: "choice-weather",
        },
        children: [],
      },
      "hint-weather": {
        type: "Hint",
        props: {
          interaction_id: "choice-weather",
          label: "需要一点提示",
          content: "先不要看购买量，先问天气是不是冰淇淋自身的价格。",
        },
        children: [],
      },
      "section-method": {
        type: "Section",
        props: { label: "03 · 稳定方法", title: "用三步判断任何新情境", purpose: "减少凭图形或关键词猜答案" },
        children: ["method-text", "method-example"],
      },
      "method-text": {
        type: "RichText",
        props: {
          content: "**第一步：找变化源。** 到底是什么发生了改变？\n\n**第二步：做内外分类。** 它是纵轴上的商品自身价格，还是曲线之外的条件？\n\n**第三步：判断方向。** 外部条件让每个价格下的购买意愿更强，曲线右移；更弱，曲线左移。",
        },
        children: [],
      },
      "method-example": {
        type: "Example",
        props: {
          title: "新能源汽车补贴增加",
          body: "补贴改变消费者实际承担的成本与购买意愿。分析题目如何定义价格后，通常把它视为外部条件，推断需求曲线向右移动。",
          kind: "application",
        },
        children: [],
      },
      "order-reasoning": {
        type: "OrderingTask",
        props: {
          prompt: "把判断流程排成可重复使用的顺序",
          interaction_id: "order-reasoning",
          items: [
            { id: "identify", label: "找出发生变化的条件" },
            { id: "direction", label: "判断购买意愿增强还是减弱" },
            { id: "classify", label: "判断它在曲线内还是曲线外" },
          ],
        },
        children: [],
      },
      "section-transfer": {
        type: "Section",
        props: { label: "04 · 迁移应用", title: "别背清单，追踪因果", purpose: "在陌生例子中仍能使用同一框架" },
        children: ["transfer-text", "warning"],
      },
      "transfer-text": {
        type: "RichText",
        props: {
          content: "清单可以帮助起步，但真正稳定的能力是追踪因果：这个变化是否改写了“在每一个可能价格下，人们愿意买多少”这条关系？\n\n如果改写了，就是曲线移动；如果只是沿着既有关系选择另一个点，就是沿曲线移动。",
        },
        children: [],
      },
      warning: {
        type: "Callout",
        props: {
          tone: "warning",
          title: "题目中的“价格”可能不是纵轴价格",
          body: "例如替代品价格、互补品价格都属于外部条件。始终先确认题目纵轴所代表的商品。",
        },
        children: [],
      },
      "match-causes": {
        type: "MatchingTask",
        props: {
          prompt: "把变化原因与曲线动作配对",
          interaction_id: "match-causes",
          left: [
            { id: "price", label: "商品自身价格下降" },
            { id: "income", label: "消费者收入提高" },
            { id: "preference", label: "消费者更偏爱该商品" },
          ],
          right: [
            { id: "along", label: "沿原曲线移动" },
            { id: "shift", label: "曲线本身移动" },
          ],
        },
        children: [],
      },
      synthesis: {
        type: "SynthesisTask",
        props: {
          title: "解释一次看似矛盾的市场变化",
          prompt: "某城市奶茶价格上涨，同时销量也上涨。请提出一个能用需求曲线解释的合理原因，并说明曲线发生了什么。",
          interaction_id: "synthesis-market",
        },
        children: ["short-synthesis"],
      },
      "short-synthesis": {
        type: "ShortAnswer",
        props: {
          prompt: "用 2～3 句话写出你的解释",
          interaction_id: "synthesis-market",
          placeholder: "例如：虽然价格上涨，但……",
          min_length: 12,
        },
        children: [],
      },
      summary: {
        type: "Callout",
        props: {
          tone: "tip",
          title: "带走这一句",
          body: "商品自身价格变化让我们沿曲线移动；价格之外的条件变化会移动整条曲线。",
        },
        children: [],
      },
      confidence: {
        type: "ConfidenceCheck",
        props: { interaction_id: "confidence-chapter-02", prompt: "现在遇到新情境时，你有多大把握判断是哪一种变化？" },
        children: [],
      },
      feedback: {
        type: "ChapterFeedback",
        props: { interaction_id: "feedback-chapter-02", prompt: "这一章的难度和节奏怎么样？" },
        children: [],
      },
      sources: {
        type: "SourceList",
        props: {
          title: "资料来源与延伸阅读",
          sources: [
            {
              title: "Principles of Economics — Demand",
              url: "https://openstax.org/books/principles-economics-3e/pages/3-1-demand-supply-and-equilibrium-in-markets-for-goods-and-services",
              publisher: "OpenStax",
              note: "用于核对需求量变化与需求变化的标准定义。",
            },
          ],
        },
        children: [],
      },
    },
  },
  assessment: sampleAssessment,
  sources: [{ title: "OpenStax Principles of Economics", url: "https://openstax.org/books/principles-economics-3e/pages/3-1-demand-supply-and-equilibrium-in-markets-for-goods-and-services" }],
  handoff: {
    summary: "用户已经学习区分沿需求曲线移动与需求曲线本身移动。",
    next_focus: "在陌生市场情境中独立判断并解释移动方向。",
  },
});

function makeSimpleChapter(id: string, title: string, goal: string, body: string) {
  return requireChapter({
    schema_version: "chapter-package-v1",
    chapter_id: id,
    version: 1,
    title,
    learning_goal: goal,
    estimated_minutes: 20,
    render_spec: {
      root: "root",
      elements: {
        root: { type: "ChapterRoot", props: {}, children: ["section"] },
        section: { type: "Section", props: { title: "从一个真实任务开始" }, children: ["text"] },
        text: { type: "RichText", props: { content: body }, children: [] },
      },
    },
    assessment: {},
    sources: [],
    handoff: { summary: "完成第一轮理解。", next_focus: "进入应用练习。" },
  });
}

export const sampleChapters = [
  sampleChapter,
  makeSimpleChapter("python-01", "让数据清洗步骤可以复用", "能够把一段重复的数据处理拆成函数", "我们会从一段能运行但难维护的代码开始，逐步找到稳定的输入与输出。"),
  makeSimpleChapter("english-01", "在会议中清楚表达不同意见", "能够先认可对方信息，再提出有依据的不同判断", "有效的不同意见不是更委婉的否定，而是让对方同时听见共同目标、分歧依据和下一步建议。"),
];
