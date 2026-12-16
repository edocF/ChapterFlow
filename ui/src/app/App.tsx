import { lazy, Suspense, useEffect, useState } from "react";
import { BookLibrary } from "../pages/BookLibrary";
import { BookWorkspace } from "../pages/BookWorkspace";
import "../styles/books.css";

const DemoApp = lazy(() => import("./DemoApp").then((module) => ({ default: module.DemoApp })));

function route() {
  const params = new URLSearchParams(window.location.hash.slice(1));
  return { demo: params.has("demo"), bookId: params.get("book"), chapterId: params.get("chapter") ?? undefined };
}
export function App() {
  const [current, setCurrent] = useState(route);
  useEffect(() => {
    const changed = () => setCurrent(route());
    window.addEventListener("hashchange", changed);
    return () => window.removeEventListener("hashchange", changed);
  }, []);
  function navigate(bookId?: string, chapterId?: string) {
    const params = new URLSearchParams();
    if (bookId) params.set("book", bookId);
    if (chapterId) params.set("chapter", chapterId);
    window.location.hash = params.toString();
    setCurrent(route());
  }
  if (current.demo) return <><button className="demo-return-button" onClick={() => navigate()}>返回真实书架</button><Suspense fallback={<p className="book-loading" role="status">正在打开演示…</p>}><DemoApp /></Suspense></>;
  if (current.bookId) return <BookWorkspace key={current.bookId} bookId={current.bookId} chapterId={current.chapterId}
    onHome={() => navigate()} onSelectChapter={(chapter) => navigate(current.bookId!, chapter)} />;
  return <BookLibrary onOpen={(id) => navigate(id)} onDemo={() => { window.location.hash = "demo"; setCurrent(route()); }} />;
}
