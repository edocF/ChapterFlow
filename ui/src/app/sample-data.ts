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

const pythonChapter = makeSimpleChapter("python-01", "让数据清洗步骤可以复用", "能够把一段重复的数据处理拆成函数", "我们会从一段能运行但难维护的代码开始，逐步找到稳定的输入与输出。");
const englishChapter = makeSimpleChapter("english-01", "在会议中清楚表达不同意见", "能够先认可对方信息，再提出有依据的不同判断", "有效的不同意见不是更委婉的否定，而是让对方同时听见共同目标、分歧依据和下一步建议。");

export const sampleChapters = [
  sampleChapter,
  pythonChapter,
  englishChapter,
];

export type DemoChapter = {
  chapter: ChapterPackage;
  assessment: AssessmentMap;
  number: number;
  bridge: string;
  nodeId: string;
};

export type DemoTask = {
  id: string;
  title: string;
  switchLabel: string;
  chapters: DemoChapter[];
  roadmap: RoadmapNode[];
  nextChapterId: string;
  nextReason: string;
  nextAction: string;
  nextOutline?: string[];
};

const followupChapter = makeSimpleChapter(
  "chapter-03",
  "把判断用到陌生市场",
  "能够在价格和外部条件同时出现时，说明需求曲线发生了什么。",
  "这一章不再介绍新概念。我们并排放两个市场变化：一个只改价格，一个只改偏好。你要判断该沿曲线走，还是重画一条曲线。",
);

const blockingAssessment: AssessmentMap = {
  "choice-blocking": {
    kind: "choice",
    correct_option_ids: ["get"],
    explanation: "requests.get 会一直等到网络响应回来。等待的这段时间，当前线程不能处理别的工作。",
    allow_retry: true,
  },
};

const blockingChapter = requireChapter({
  schema_version: "chapter-package-v1",
  chapter_id: "async-01",
  version: 1,
  title: "看懂一次会堵住线程的调用",
  learning_goal: "能够指出一段代码里哪一次调用会堵住当前线程，并说明事件循环为什么要等它。",
  estimated_minutes: 22,
  render_spec: {
    root: "root",
    elements: {
      root: {
        type: "ChapterRoot",
        props: {},
        children: ["section-loop", "choice-blocking", "feedback"],
      },
      "section-loop": {
        type: "Section",
        props: {
          title: "调用返回之前，线程在等什么",
          purpose: "先看见一次会占住线程的网络请求",
        },
        children: ["loop-text", "code-blocking"],
      },
      "loop-text": {
        type: "RichText",
        props: {
          content: "事件循环一次只推进一件已经就绪的工作。如果某个调用要等外部结果回来才返回，当前线程就会停在那里。\n\n下面这段下载函数看起来只是取回网页文本。先不要急着改写成异步函数，找出哪一行会把线程堵住。",
        },
        children: [],
      },
      "code-blocking": {
        type: "CodeBlock",
        props: {
          title: "阻塞的下载",
          language: "python",
          code: "import requests\n\ndef download(url):\n    page = requests.get(url)\n    return page.text\n",
        },
        children: [],
      },
      "choice-blocking": {
        type: "ChoiceQuestion",
        props: {
          prompt: "哪一行会阻塞当前线程？",
          selection: "single",
          options: [
            { id: "import", label: "import requests" },
            { id: "define", label: "def download(url):" },
            { id: "get", label: "page = requests.get(url)" },
          ],
          interaction_id: "choice-blocking",
        },
        children: [],
      },
      feedback: {
        type: "ChapterFeedback",
        props: {
          interaction_id: "feedback-async-01",
          prompt: "这一章的难度和节奏怎么样？",
        },
        children: [],
      },
    },
  },
  assessment: blockingAssessment,
  sources: [{ title: "Python asyncio", url: "https://docs.python.org/3/library/asyncio.html" }],
  handoff: {
    summary: "用户正在区分会马上返回的语句，和要等外部结果的阻塞调用。",
    next_focus: "用一组对照练习巩固阻塞调用。",
  },
});

const blockingCompareChapter = makeSimpleChapter(
  "async-02",
  "对比阻塞调用和让出控制权",
  "能够指出哪一次调用会堵住事件循环，哪一次会把等待交出去。",
  "阻塞调用要等外部结果回来才返回，线程在这段时间不能做下一件事。让出控制权的调用会先交出等待，事件循环就能继续处理其他工作。\n\n这一章把 `requests.get` 和会让出控制权的等待放在一起，方便你对照。",
);

const asyncRoadmap: RoadmapNode[] = [
  {
    id: "event-loop",
    title: "看懂事件循环何时被堵住",
    description: "区分立刻返回和占住线程的调用",
    contentStatus: "已练习",
    masteryStatus: "学习中",
    evidence: "还需要对照阻塞和让出控制权。",
  },
  {
    id: "blocking-compare",
    title: "对比阻塞调用和让出控制权",
    description: "用两组代码看事件循环能不能继续",
    contentStatus: "尚未覆盖",
    masteryStatus: "未知",
    evidence: "等待本章反馈后安排。",
  },
];

export const economicsTask: DemoTask = {
  id: "economics",
  title: "需求曲线",
  switchLabel: "返回需求曲线",
  chapters: [
    {
      chapter: sampleChapter,
      assessment: sampleAssessment,
      number: 2,
      bridge: "上一章已经建立价格、数量、需求和供给的基础语言。",
      nodeId: "curve-change",
    },
    {
      chapter: followupChapter,
      assessment: {},
      number: 3,
      bridge: "上一章已经能区分沿曲线移动和曲线本身移动。",
      nodeId: "equilibrium",
    },
  ],
  roadmap: sampleRoadmap,
  nextChapterId: "chapter-03",
  nextReason: "下一章用陌生市场练习沿曲线移动和曲线移动的对比。",
  nextAction: "先补一组迁移判断练习",
  nextOutline: [
    "只改价格时，沿原来的曲线走",
    "只改偏好时，重画一条曲线",
    "价格和偏好同时出现",
    "用一句因果把两个市场分开",
  ],
};

export const asyncTask: DemoTask = {
  id: "async",
  title: "异步编程",
  switchLabel: "异步编程演示",
  chapters: [
    {
      chapter: blockingChapter,
      assessment: blockingAssessment,
      number: 1,
      bridge: "开始之前，你已经知道函数会按书写顺序执行。",
      nodeId: "event-loop",
    },
    {
      chapter: blockingCompareChapter,
      assessment: {},
      number: 2,
      bridge: "上一章已经看见 requests.get 会占住当前线程。",
      nodeId: "blocking-compare",
    },
  ],
  roadmap: asyncRoadmap,
  nextChapterId: "async-02",
  nextReason: "下一章增加阻塞调用的对比练习",
  nextAction: "先补一组阻塞调用练习",
  nextOutline: [
    "同一段下载，阻塞和让出并排放",
    "指出哪一行占住了线程",
    "把等待交给事件循环",
    "再看一次多个请求同时发出",
  ],
};

function soloRoadmap(id: string, title: string, description: string): RoadmapNode[] {
  return [{
    id,
    title,
    description,
    contentStatus: "已讲解",
    masteryStatus: "学习中",
    evidence: "从这一章开始建立可以复用的做法。",
    current: true,
  }];
}

const pythonTask: DemoTask = {
  id: "python",
  title: "数据清洗",
  switchLabel: "数据清洗",
  chapters: [{
    chapter: pythonChapter,
    assessment: {},
    number: 1,
    bridge: "先看一段能运行、但下次还得重写的处理过程。",
    nodeId: "python-start",
  }],
  roadmap: soloRoadmap("python-start", "把重复步骤收成函数", "找到稳定的输入和输出"),
  nextChapterId: "python-01",
  nextReason: "下一章把同一种清洗再练一遍。",
  nextAction: "先把步骤收成可以复用的函数",
  nextOutline: [
    "找出这段脚本里重复的三步",
    "把输入和输出说清楚",
    "收成一个可以再调用的函数",
  ],
};

const englishTask: DemoTask = {
  id: "english",
  title: "会议表达",
  switchLabel: "会议表达",
  chapters: [{
    chapter: englishChapter,
    assessment: {},
    number: 1,
    bridge: "不同意见要让对方同时听见共同目标和依据。",
    nodeId: "english-start",
  }],
  roadmap: soloRoadmap("english-start", "先承认再提出不同判断", "把分歧说成下一步"),
  nextChapterId: "english-01",
  nextReason: "下一章换一个会议场景再练一次。",
  nextAction: "先把不同意见说完整",
  nextOutline: [
    "先复述对方刚刚给出的事实",
    "指出分歧具体在哪一句",
    "提出下一步可以一起做的事",
  ],
};

export const demoTasks = [economicsTask, asyncTask, pythonTask, englishTask];

export function getDemoTask(taskId: string) {
  return demoTasks.find((task) => task.id === taskId) ?? economicsTask;
}
