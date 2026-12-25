import { defineRegistry } from "@json-render/react";
import { Callout } from "../components/content/Callout";
import { ChapterImage } from "../components/content/ChapterImage";
import { ChapterRoot } from "../components/content/ChapterRoot";
import { CodeBlock } from "../components/content/CodeBlock";
import { Columns } from "../components/content/Columns";
import { Concept } from "../components/content/Concept";
import { Divider } from "../components/content/Divider";
import { Example } from "../components/content/Example";
import { Formula } from "../components/content/Formula";
import { Quote } from "../components/content/Quote";
import { RichText } from "../components/content/RichText";
import { Section } from "../components/content/Section";
import { SourceList } from "../components/content/SourceList";
import { Stack } from "../components/content/Stack";
import { ChapterFeedback } from "../components/interactive/ChapterFeedback";
import { ChoiceQuestion } from "../components/interactive/ChoiceQuestion";
import { ConfidenceCheck } from "../components/interactive/ConfidenceCheck";
import { Hint } from "../components/interactive/Hint";
import { InteractiveDemo } from "../components/interactive/InteractiveDemo";
import { RemotionAnimation } from "../components/interactive/RemotionAnimation";
import { InlineFeedback } from "../components/interactive/InlineFeedback";
import { MatchingTask } from "../components/interactive/MatchingTask";
import { OrderingTask } from "../components/interactive/OrderingTask";
import { ShortAnswer } from "../components/interactive/ShortAnswer";
import { SynthesisTask } from "../components/interactive/SynthesisTask";
import { ScenarioSandbox } from "./ScenarioSandbox";
import { chapterCatalog } from "./catalog";

export const { registry: chapterRegistry } = defineRegistry(chapterCatalog, {
  components: {
    ChapterRoot: ({ children }) => <ChapterRoot>{children}</ChapterRoot>,
    Section: ({ props, children }) => <Section {...props}>{children}</Section>,
    Stack: ({ props, children }) => <Stack {...props}>{children}</Stack>,
    Columns: ({ props, children }) => <Columns {...props}>{children}</Columns>,
    Divider: ({ props }) => <Divider {...props} />,
    RichText: ({ props }) => <RichText {...props} />,
    Concept: ({ props }) => <Concept {...props} />,
    Example: ({ props }) => <Example {...props} />,
    Callout: ({ props }) => <Callout {...props} />,
    Quote: ({ props }) => <Quote {...props} />,
    Image: ({ props }) => <ChapterImage {...props} />,
    CodeBlock: ({ props }) => <CodeBlock {...props} />,
    InteractiveDemo: ({ props }) => <InteractiveDemo {...props} />,
    ScenarioSandbox: ({ props }) => <ScenarioSandbox {...props} />,
    RemotionAnimation: ({ props }) => <RemotionAnimation {...props} />,
    Formula: ({ props }) => <Formula {...props} />,
    SourceList: ({ props }) => <SourceList {...props} />,
    ChoiceQuestion: ({ props }) => <ChoiceQuestion {...props} />,
    ShortAnswer: ({ props }) => <ShortAnswer {...props} />,
    OrderingTask: ({ props }) => <OrderingTask {...props} />,
    MatchingTask: ({ props }) => <MatchingTask {...props} />,
    Hint: ({ props }) => <Hint {...props} />,
    InlineFeedback: ({ props }) => <InlineFeedback {...props} />,
    SynthesisTask: ({ props, children }) => <SynthesisTask {...props}>{children}</SynthesisTask>,
    ConfidenceCheck: ({ props }) => <ConfidenceCheck {...props} />,
    ChapterFeedback: ({ props }) => <ChapterFeedback {...props} />,
  },
});
