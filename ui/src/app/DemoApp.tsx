import { BookOpen, ListTree, Pause } from "lucide-react";
import { useCallback, useState } from "react";
import { RightRail } from "../components/reading/RightRail";
import { RouteRail } from "../components/reading/RouteRail";
import { ChapterHandoff } from "../components/reading/ChapterHandoff";
import { SelectionAsk } from "../components/reading/SelectionAsk";
import { ResumeBanner } from "../components/system/ResumeBanner";
import type { LearningEventDraft } from "../chapter/LearningRuntime";
import {
  createLearningEvent,
  isChapterLearningEventType,
  isInteractionLearningEventType,
} from "../events/learning-events";
import { eventStore } from "../events/event-store";
import { ChapterPage } from "../pages/ChapterPage";
import { CreateTaskPage } from "../pages/CreateTaskPage";
import { ContentsPage } from "../pages/ContentsPage";
import { HomePage } from "../pages/HomePage";
import { ProgressPage } from "../pages/ProgressPage";
import { createCustomBook } from "../reading/library";
import { countPendingQuestions } from "../reading/pending";
import { ReadingSessionProvider } from "../reading/ReadingSession";
import { useWorkspace } from "../reading/use-workspace";
import { AppShell } from "./AppShell";

type AppView = "home" | "contents" | "chapter" | "progress" | "create";

export function DemoApp() {
  const [view, setView] = useState<AppView>("home");
  const [evidenceCount, setEvidenceCount] = useState(0);
  const [paused, setPaused] = useState(false);
  const workspace = useWorkspace(view === "chapter" || view === "progress" ? view : "home");
  const beginHandoff = workspace.beginHandoff;
  const openBook = workspace.openBook;

  const recordEvent = useCallback((draft: LearningEventDraft) => {
    if (isInteractionLearningEventType(draft.type)) {
      eventStore.append(createLearningEvent({
        type: draft.type,
        chapterId: draft.chapter_id,
        chapterVersion: draft.chapter_version,
        interactionId: draft.interaction_id,
        attempt: draft.attempt,
        payload: draft.payload,
      }));
    } else if (isChapterLearningEventType(draft.type)) {
      eventStore.append(createLearningEvent({
        type: draft.type,
        chapterId: draft.chapter_id,
        chapterVersion: draft.chapter_version,
        payload: draft.payload,
      }));
    } else {
      return;
    }
    setEvidenceCount((count) => count + 1);
    if (draft.type === "chapter_feedback_submitted") beginHandoff();
  }, [beginHandoff]);

  const showContents = (taskId: string) => {
    openBook(taskId);
    setView("contents");
    setPaused(false);
  };

  if (view === "home") {
    return <HomePage onOpen={showContents} onCreate={() => setView("create")} />;
  }

  if (view === "create") {
    return (
      <CreateTaskPage
        onBack={() => setView("home")}
        onStart={(draft) => showContents(createCustomBook(draft).id)}
      />
    );
  }

  if (view === "contents") {
    return (
      <ContentsPage
        taskId={workspace.taskId}
        unlockedIds={workspace.chapters.filter((chapter) => chapter.unlocked).map((chapter) => chapter.id)}
        preferences={workspace.preferences}
        onTogglePreference={workspace.togglePreference}
        onAddPreference={workspace.addPreference}
        onBack={() => setView("home")}
        onOpen={(chapterId) => {
          workspace.switchChapter(chapterId);
          setView("chapter");
          setPaused(false);
        }}
      />
    );
  }

  const onProgressPage = view === "progress";
  const pending = countPendingQuestions(workspace.chapter);

  return (
    <ReadingSessionProvider value={workspace}>
      <AppShell
        title={workspace.headerTitle}
        onHome={() => setView("home")}
        actions={
          <>
            <button type="button" className="text-button header-tool" onClick={() => setView("contents")}>
              <ListTree size={15} />目录
            </button>
            <button type="button" className="text-button header-tool" onClick={() => setView(onProgressPage ? "chapter" : "progress")}>
              {onProgressPage ? <BookOpen size={15} /> : <ListTree size={15} />}
              {onProgressPage ? "返回当前章节" : "查看学习进度"}
            </button>
            <button type="button" className="text-button header-tool" onClick={() => setPaused(true)}>
              <Pause size={15} />今天先到这里
            </button>
          </>
        }
        left={(
          <RouteRail
            evidenceCount={evidenceCount}
            onOpenChapter={() => {
              setView("chapter");
              setPaused(false);
            }}
          />
        )}
        main={
          <>
            {onProgressPage ? <ProgressPage roadmap={workspace.roadmap} /> : (
              <>
                {paused && (
                  <ResumeBanner
                    place={workspace.currentNodeTitle}
                    pending={pending}
                    onDismiss={() => setPaused(false)}
                  />
                )}
                <SelectionAsk />
                <ChapterPage
                  chapter={workspace.chapter}
                  assessment={workspace.assessment}
                  bridge={workspace.bridge}
                  current={workspace.chapterNumber}
                  total={workspace.roadmap.length}
                  onEvent={recordEvent}
                />
                <ChapterHandoff />
              </>
            )}
          </>
        }
        right={<RightRail />}
      />
    </ReadingSessionProvider>
  );
}
