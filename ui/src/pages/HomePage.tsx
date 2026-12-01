import { Plus } from "lucide-react";
import { allTasks } from "../reading/library";
import { ThemeToggle } from "../components/system/ThemeToggle";
import type { DemoTask } from "../app/sample-data";

const tones = ["sand", "ink", "moss", "clay"] as const;

function chunkBooks(books: DemoTask[], size = 6) {
  if (books.length === 0) return [[]];
  const rows: DemoTask[][] = [];
  for (let index = 0; index < books.length; index += size) rows.push(books.slice(index, index + size));
  return rows;
}

export function HomePage({ onOpen, onCreate }: { onOpen: (taskId: string) => void; onCreate: () => void }) {
  const books = allTasks();
  const shelves = chunkBooks(books);
  const lastFull = (shelves.at(-1)?.length ?? 0) >= 6;

  return (
    <div className="home-page">
      <header className="home-header">
        <div className="brand" aria-label="ChapterFlow">
          <span className="brand-mark" aria-hidden="true"><span /><span /><span /></span>
          <span>ChapterFlow</span>
        </div>
        <div className="header-actions">
          <span className="demo-badge">演示模式</span>
          <ThemeToggle />
        </div>
      </header>
      <main className="home-main">
        <p className="eyebrow">书架</p>
        <h1>我的交互书</h1>
        <p className="home-lead">点开一本书，先看目录。读的时候，右边可以问陪读。</p>
        <div className="bookshelf">
          {shelves.map((row, rowIndex) => (
            <section key={row.map((book) => book.id).join("-") || "empty"} className="shelf">
              <div className="shelf-row">
                {row.map((book, index) => (
                  <button
                    key={book.id}
                    type="button"
                    className="book-cover"
                    aria-label={book.title}
                    onClick={() => onOpen(book.id)}
                  >
                    <span className={`cover-band tone-${tones[(rowIndex * 6 + index) % tones.length]}`} />
                    <span className="cover-title">{book.title}</span>
                    <span className="cover-meta">{book.chapters.length} 章</span>
                  </button>
                ))}
                {rowIndex === shelves.length - 1 && !lastFull && <AddBook onCreate={onCreate} />}
              </div>
              <div className="shelf-plank" aria-hidden="true" />
            </section>
          ))}
          {lastFull && (
            <section className="shelf">
              <div className="shelf-row">
                <AddBook onCreate={onCreate} />
              </div>
              <div className="shelf-plank" aria-hidden="true" />
            </section>
          )}
        </div>
      </main>
    </div>
  );
}

function AddBook({ onCreate }: { onCreate: () => void }) {
  return (
    <button type="button" className="book-cover is-new" onClick={onCreate}>
      <Plus size={18} aria-hidden="true" />
      <span>加一本</span>
    </button>
  );
}
