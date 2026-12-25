# Book source format

The writable sandbox workspace is /workspace. The client stores formal books in
its own database. You author source files; formal IDs and versions are assigned by code.

<files>

## Files

```text
work/book.json
work/chapters/01/chapter.json
work/chapters/01/components/root.json
work/chapters/01/components/explanation.json
work/chapters/01/assessment.json
```

`work/book.json`:

```json
{"chapters":["01"]}
```

The array defines chapter order. Use stable lowercase source keys matching
`[a-z0-9][a-z0-9_-]{0,63}` for chapters and component file IDs; avoid Windows
device names such as con, aux, nul, com1 or lpt1. Keep a chapter key when changing
its title or content. Only indexed chapters enter the saved book.

For an append-one request, read the existing index and keep its entries in order.
Add exactly one fresh chapter key at the end. Keep **ALL** existing chapter
packages intact, including their assessment and handoff. The client checks the
saved baseline before execution and checks the full book again before saving.

`work/chapters/01/chapter.json`:

```json
{
  "schema_version":"chapter-package-v1",
  "title":"理解事件循环",
  "learning_goal":"解释任务在 await 前后的交替",
  "estimated_minutes":20,
  "root":"root",
  "sources":[{"title":"Python asyncio Event Loop Documentation","url":"https://docs.python.org/3/library/asyncio-eventloop.html"}],
  "handoff":{"summary":"理解基本调度","next_focus":"控制并发"}
}
```

Each entry in `sources` must be an object with required `title` (non-empty string) and `url` (`https://` or `http://` URI), plus optional `source_id` or extra metadata—never a bare URL string (use `[]` when no external sources apply).

`components/root.json`:

```json
{"type":"ChapterRoot","props":{},"children":["explanation"]}
```

`components/explanation.json`:

```json
{"type":"RichText","props":{"content":"事件循环推进已经就绪的任务。"},"children":[]}
```

`assessment.json`:

```json
{}
```

Each component file is exactly one render element: type, props and optional
children. Its file stem is its element ID. Children reference IDs in this same
chapter; do not use paths or cross-chapter references. The root must be ChapterRoot.
**ALL** component files in the chapter must be reachable from that root and form an
acyclic graph. chapter_id, version, render_spec and assessment do not belong in
chapter.json; these are assembled from files by the client.

</files>

<interactions>

## Interactive elements

For new chapters, use optional open-ended exercises and reference solutions in Markdown. Do not create multiple-choice questions, confidence checks or feedback widgets. Legacy question shapes remain readable by the package contract. Use stable interaction_id values. ChoiceQuestion, OrderingTask and MatchingTask
require a matching assessment entry keyed by interaction_id. ShortAnswer and
SynthesisTask do not require automatic grading. A Hint references an existing
interaction. Keep answers out of render props.

For example, preserve the explanation and link the new question in `components/root.json`:

```json
{"type":"ChapterRoot","props":{},"children":["explanation","question"]}
```

Then write `components/question.json`:

```json
{"type":"ChoiceQuestion","props":{"interaction_id":"q1","prompt":"await 的作用是什么？","selection":"single","options":[{"id":"a","label":"等待时允许调度其他任务"},{"id":"b","label":"启动一个新线程"}]},"children":[]}
```

And `assessment.json`:

```json
{"q1":{"kind":"choice","correct_option_ids":["a"],"explanation":"await 等待可等待对象时，当前协程可以让出执行；它本身不会启动新线程。"}}
```

Each graded assessment **MUST** include an `explanation`. For choice questions, option IDs
must exist and a single-selection question has one correct option. Use only
component props and assessment shapes you know from an available contract or a
validated example; use RichText for explanations instead of inventing a component.

</interactions>

<component_formats>

## Common component props

Every file has `type`, `props`, and `children` (empty for a leaf). These are the
available formats; preserve the exact prop names. `RichText`, `Concept.body`,
`Example.body`, `Callout.body`, `Quote.text`, `Hint.content`, and `InlineFeedback.body`
all support Markdown (GFM tables, lists, line breaks, fenced code, and KaTeX math
`$...$` / `$$...$$`). Prefer `CodeBlock` when code is a separate teaching step, and
`Formula` for standalone numbered/labelled display equations.

| Type | Props |
| --- | --- |
| Section | `title`, optional `purpose`, `label`; children are section blocks |
| Stack | optional `gap`: `small`, `medium`, `large`; child blocks |
| Columns | optional `layout`: `equal`, `content_aside`; child blocks |
| Divider | optional `label` |
| RichText | `content` (Markdown) |
| Concept | `title`, `body` |
| Example | `title`, `body`, optional `kind`: `example`, `counterexample`, `application` |
| Callout | `tone`: `note`, `tip`, `warning`, `misconception`; `body`, optional `title` |
| CodeBlock | `code`, optional `language`, `title` |
| Quote | `text`, optional `cite` |
| Image | `src` (URL), `alt`; optional `caption`, `attribution`, `aspect`: `wide`, `standard`, `square`, `portrait` |
| Formula | `latex` (static display), optional `label` |
| SourceList | `sources`: array of `{title,url,publisher?,note?}`, optional `title` |
| ShortAnswer | `interaction_id`, `prompt`, optional `placeholder`, `min_length` |
| OrderingTask | `interaction_id`, `prompt`, `items`: array of `{id,label}`; assessment `{kind:"ordering",correct_item_ids:[ids],explanation:"..."}` |
| MatchingTask | `interaction_id`, `prompt`, `left`, `right`: arrays of `{id,label}`; assessment `{kind:"matching",correct_pairs:{left_id:"right_id"},explanation:"..."}` |
| Hint | `interaction_id` of an existing question, `content`, optional `label` |
| SynthesisTask | `interaction_id`, `title`, `prompt`, optional child blocks |
| ConfidenceCheck | `interaction_id`, optional `prompt` |
| ChapterFeedback | `interaction_id`, optional `prompt` |
| InlineFeedback | `tone`: `correct`, `incorrect`, `pending`, `neutral`; `title`, `body` |

ChoiceQuestion and its assessment are shown above; InteractiveDemo is specified
below. The write tools report exact contract errors. No framework imports, JSX or
arbitrary new component types are accepted.
</component_formats>

<interactive_demo>

## Agent-authored experiments

Use `InteractiveDemo` when the learner benefits from changing a parameter and
observing a result. Write the experiment's actual HTML/CSS/JavaScript into its props;
the client renders it inside the chapter. This is browser JavaScript, not Python
execution. The learner clicks to start and can reset/stop it. It has no parent app,
database, filesystem or network API bridge; external dependencies and resources
are blocked by its content policy. Use plain DOM APIs and self-contained code.

Add the experiment to `components/root.json`:

```json
{"type":"ChapterRoot","props":{},"children":["explanation","question","experiment"]}
```

Write `components/experiment.json`:

```json
{"type":"InteractiveDemo","props":{"title":"观察并发上限","description":"改变并发数，观察 8 个各需 2 秒的任务的理想完成时间。先预测，再拖动。","html":"<label>并发数 <input id='n' type='range' min='1' max='8' value='2'></label><p id='result' aria-live='polite'></p>","css":"input{width:100%}#result{font-size:1.2rem;font-weight:600}","javascript":"const n=document.getElementById('n');const out=document.getElementById('result');function update(){out.textContent=n.value+' 个并发：约 '+(Math.ceil(8/Number(n.value))*2)+' 秒（不计调度开销）';}n.addEventListener('input',update);update();","height":240},"children":[]}
```

Required: `title` (1–120 chars), `html` (1–32,000 chars). Optional: `description`
(up to 600), `css` (up to 16,000), `javascript` (up to 32,000), `height` (200–900;
default 360). Use labels, keyboard controls, readable text and responsive layouts.
Explain assumptions and limits of a simulation.

**Theme consistency (REQUIRED):** Every `InteractiveDemo` iframe automatically
receives the host page's light/dark CSS variables and updates live when the user
toggles theme:
`--bg-canvas`, `--bg-elevated`, `--bg-inset`, `--bg-hover`, `--border-subtle`,
`--border-strong`, `--text-primary`, `--text-secondary`, `--text-tertiary`,
`--accent`, `--accent-hover`, `--on-accent`, `--accent-soft`, `--accent-border`,
`--success`, `--success-soft`, `--warning`, `--warning-soft`, `--danger`,
`--danger-soft`, `--code-bg`, `--code-text`, `--font-ui`, `--font-mono`.
ALWAYS style surfaces, borders, text, SVG strokes/fills, and controls using these
CSS variables. **NEVER** hardcode light-only colors such as `#fff`, `#ffffff`,
`#f5f5f5`, `#222`, `#333`, or `black` in `css` or inline `style`/`svg`.

Design diverse, meaningful interactions (step-by-step trace players, clickable state
diagrams, parameter sliders with live charts/SVG feedback, fault-injection toggles,
mini sandboxes) rather than static text blocks. Verify the JS with available tools
when practical; structural validation cannot prove teaching or runtime correctness.
No `interaction_id` or assessment entry is needed for an experiment. Its local
controls are not recorded as learner answers. For questions whose responses need
to be retained or assessed, use the existing question components alongside it.
</interactive_demo>

<remotion_animation>

## Frame-driven Remotion animations (`RemotionAnimation`)

When a concept is best taught as a paced, frame-driven motion explainer (e.g., step-by-step
data flows, architecture walkthroughs, timeline transitions), use `RemotionAnimation` rendered
by `@remotion/player`. Follow the installed `remotion-best-practices` (frame-driven timing,
clamped interpolation, spring physics, `<Sequence>` pacing) and `remotion-video-director`
(creative style presets: `minimal`, `data`, `narrative`, `terminal`) skills.

```json
{
  "type": "RemotionAnimation",
  "props": {
    "interaction_id": "anim_event_loop",
    "title": "Event Loop Tick Walkthrough",
    "fps": 30,
    "width": 960,
    "height": 540,
    "style": "terminal",
    "scenes": [
      {
        "id": "s1",
        "title": "1. Ready Queue",
        "duration_frames": 90,
        "transition": "fade",
        "caption": "Callbacks run one per tick.",
        "elements": [
          {"id": "h1", "kind": "heading", "content": "FIFO Ready Queue", "enter_frame": 0, "motion": "slide_up", "tone": "accent"},
          {"id": "b1", "kind": "box", "content": "Task A -> yield -> Task B", "enter_frame": 18, "motion": "scale_spring", "tone": "success"}
        ]
      }
    ]
  },
  "children": []
}
```

</remotion_animation>

<research_and_images>

## Research and chapter illustrations

- Use `web_search` to discover URLs. Rank them by summary or snippet.
  Use `web_fetch` to read promising originals before citing facts or quotes.
  When sources leave a gap, mark important uncertainty in the book.
- Actively search for suitable visuals while drafting a chapter using `image_search`.
  Default `category="all"` searches both illustrations and photographs; pass
  `category="illustration"` or `category="photograph"` only when you want a specific style.
  Use 1–3 concrete English words for a visible subject. If automatic retries find nothing, try a different object.
  When `inspect_image` is available, inspect shortlisted `image_url` candidates before
  selecting one and writing its `alt` text. Favor images that explain a concept, show a
  concrete example, or add relevant visual variety. When no suitable image turns up,
  proceed with the available material.
- Choose a relevant, accurate image and write an `Image` component in the chapter's
  `components/` directory. Use `image_url` for `src`, describe the image with `alt`,
  and copy the returned `attribution`. Add the component ID to the appropriate section's
  `children`. Add `source_url` and `license_url` to a `SourceList`.
- When an illustration was requested and the search returns no suitable image,
  mention that in the completion message. Save temporary research under `work/`.
</research_and_images>

<completion>

## Validation and completion

Write complete valid JSON files. write_file/edit_file validate a whole candidate
file before replacing the old one. During authoring, children and assessment can
refer to components you have not created yet; final validation requires every
reference and corresponding answer to be valid. Read existing files before editing.

Errors name a source file, field path and reason. Correct those fields; do not
rewrite unrelated material or insert formal IDs. Single files are limited to
256 KiB, tool input to 64 KiB, the captured book to 8 MiB and 1,000 source files.
JSON nesting is limited to 64 levels; use valid Unicode text and finite numbers.
Use small component files. Invalid files created with exec still fail final validation.

In normal conversation, call `publish_book` after authoring `work/book.json` and all
referenced chapters to validate and save the book transactionally; if it returns
`repair_needed`, fix the reported issues in the same turn and call `publish_book` again.
When the current request explicitly sets `required_output=book`, you **MUST** finish
the indexed book, then return a concise reply; the client validates and saves automatically.
A storage or revision conflict requires recovery, not invented success. No `published/`
file archive is used.

</completion>
