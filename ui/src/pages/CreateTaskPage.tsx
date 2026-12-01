import { ArrowLeft, ArrowRight, Check, Sparkles } from "lucide-react";
import { useState, type FormEvent } from "react";

type CreateTaskPageProps = {
  onStart: (book: { topic: string; goal: string; basis: string }) => void;
  onBack: () => void;
};

export function CreateTaskPage({ onStart, onBack }: CreateTaskPageProps) {
  const [phase, setPhase] = useState<"goal" | "diagnostic" | "plan">("goal");
  const [diagnosticStep, setDiagnosticStep] = useState(0);
  const [topic, setTopic] = useState("");
  const [goal, setGoal] = useState("");
  const [current, setCurrent] = useState("");

  const submitGoal = (event: FormEvent) => {
    event.preventDefault();
    if (topic.trim() && goal.trim()) setPhase("diagnostic");
  };

  const answerDiagnostic = () => {
    if (diagnosticStep === 0) setDiagnosticStep(1);
    else setPhase("plan");
  };

  return (
    <div className="create-page">
      <header className="create-header">
        <button type="button" className="text-button" onClick={onBack}><ArrowLeft size={16} />返回</button>
        <span className="create-brand">ChapterFlow</span>
        <span className="demo-badge">前端演示</span>
      </header>

      {phase === "goal" && (
        <main className="create-main">
          <span className="create-icon"><Sparkles size={19} /></span>
          <p className="page-kicker">开始一个新的学习任务</p>
          <h1>你希望真正学会什么？</h1>
          <p className="create-lead">Agent 会先判断你现在的位置，再只生成眼前最需要的一章。</p>
          <form className="goal-form" onSubmit={submitGoal}>
            <label>你想学什么？<input value={topic} onChange={(event) => setTopic(event.target.value)} placeholder="例如：宏观经济学、Python 数据分析、商务英语" /></label>
            <label>学到什么程度算成功？<textarea value={goal} onChange={(event) => setGoal(event.target.value)} placeholder="描述一个你希望最终能够完成的任务" /></label>
            <label>你目前知道什么？<textarea value={current} onChange={(event) => setCurrent(event.target.value)} placeholder="可选；不知道也没关系" /></label>
            <button type="submit" className="primary-button">开始判断当前状态 <ArrowRight size={15} /></button>
          </form>
        </main>
      )}

      {phase === "diagnostic" && (
        <main className="diagnostic-main">
          <span className="diagnostic-progress">状态判断 · {diagnosticStep + 1} / 2</span>
          <h1>先了解你现在的位置</h1>
          <p>{diagnosticStep === 0 ? `关于“${topic}”，你现在最接近哪种状态？` : "遇到一个相关的真实问题时，你通常能做到哪一步？"}</p>
          <div className="diagnostic-options">
            {(diagnosticStep === 0
              ? ["几乎从零开始", "了解一些基本概念", "学过但不太会应用"]
              : ["还不知道从哪里开始", "能跟着例子分析", "能独立分析并解释"]
            ).map((option) => <button type="button" key={option} onClick={answerDiagnostic}>{option}<ArrowRight size={15} /></button>)}
          </div>
        </main>
      )}

      {phase === "plan" && (
        <main className="plan-main">
          <span className="plan-check"><Check size={22} /></span>
          <p className="page-kicker">初始路线已建立</p>
          <h1>第一章从这里开始</h1>
          <div className="plan-card">
            <div><span>主题</span><strong>{topic}</strong></div>
            <div><span>最终目标</span><strong>{goal}</strong></div>
            <div><span>第一章方向</span><strong>建立一套可反复使用的基础判断框架</strong></div>
            <div><span>预计时长</span><strong>20～25 分钟</strong></div>
          </div>
          <button type="button" className="primary-button" onClick={() => onStart({ topic: topic.trim(), goal: goal.trim(), basis: current.trim() })}>进入第一章 <ArrowRight size={15} /></button>
        </main>
      )}
    </div>
  );
}
