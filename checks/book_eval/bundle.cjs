// Build the existing chapter reader in memory. No server or book data on disk.
const path = require("node:path");
const ui = path.resolve(__dirname, "../../ui");
const { buildSync } = require(require.resolve("esbuild", {paths: [ui]}));
const result = buildSync({
  stdin: { resolveDir: ui, contents: `
    import React from "react";
    import {createRoot} from "react-dom/client";
    import {ChapterRenderer} from "./src/chapter/ChapterRenderer";
    import "katex/dist/katex.min.css";
    import "./src/styles/books.css";
    import "./src/styles/tokens.css";
    import "./src/styles/global.css";
    window.renderBook = chapters => createRoot(document.getElementById("root")).render(
      chapters.map((chapter,i) => React.createElement(ChapterRenderer, {
        key:i, chapter, chapterNumber:i+1, assessment:chapter.assessment, onEvent:()=>{}
      })));
  `},
  write:false, bundle:true, minify:true, jsx:"automatic", outdir:"out",
  loader:{".woff":"dataurl",".woff2":"dataurl",".ttf":"dataurl"}
});
process.stdout.write(JSON.stringify(Object.fromEntries(result.outputFiles.map(f=>[path.extname(f.path),f.text]))));
