import type { ChapterPackage } from "./package-schema";
import { gradedComponents, interactionContainers } from "./assessment-schema";

export function validateAssessments(chapter: ChapterPackage) {
  const issues: { path: string; code: "invalid_assessment"; message: string }[] = [];
  const fail = (path: string, message: string) => issues.push({ path, code: "invalid_assessment", message });
  const interactions = new Map<string, { type: string; props: Record<string, any> }>();
  const hints: [string, string][] = [];
  const sameSet = (a: string[], b: string[]) => a.length === b.length && new Set(a).size === a.length && new Set(b).size === b.length && a.every(id => b.includes(id));
  for (const [id, element] of Object.entries(chapter.render_spec.elements)) {
    const props = element.props as Record<string, any>;
    const path = `render_spec.elements.${id}.props`;
    if (element.type === "Hint") {
      hints.push([path, props.interaction_id]);
    } else if (typeof props.interaction_id === "string" && !interactionContainers.includes(element.type)) {
      if (interactions.has(props.interaction_id)) fail(`${path}.interaction_id`, "互动 ID 不能重复。");
      interactions.set(props.interaction_id, { type: element.type, props });
    }
    for (const field of ["options", "items", "left", "right"]) {
      if (Array.isArray(props[field])) {
        const ids = props[field].map((item: { id: string }) => item.id);
        if (new Set(ids).size !== ids.length) fail(`${path}.${field}`, "选项或项目 ID 不能重复。");
      }
    }
  }
  for (const [path, interaction] of hints) {
    if (!interactions.has(interaction)) fail(`${path}.interaction_id`, "提示必须引用存在的互动。");
  }
  for (const [id, element] of interactions) {
    const expected = gradedComponents[element.type];
    const entry = chapter.assessment[id];
    if (expected && (!entry || entry.kind !== expected)) fail(`assessment.${id}`, "互动缺少对应类型的评分规则。");
  }
  for (const [id, entry] of Object.entries(chapter.assessment)) {
    const element = interactions.get(id);
    const path = `assessment.${id}`;
    if (!element || gradedComponents[element.type] !== entry.kind) {
      fail(path, "评分规则必须引用可自动评分的对应互动。");
      continue;
    }
    const props = element.props;
    if (entry.kind === "choice") {
      const options = props.options.map((item: { id: string }) => item.id);
      const correct = entry.correct_option_ids;
      if (new Set(correct).size !== correct.length || correct.some(value => !options.includes(value)) || (props.selection === "single" && correct.length !== 1)) fail(`${path}.correct_option_ids`, "正确答案必须引用存在且不重复的选项，单选只能有一个答案。");
    } else if (entry.kind === "ordering") {
      if (!sameSet(entry.correct_item_ids, props.items.map((item: { id: string }) => item.id))) fail(`${path}.correct_item_ids`, "正确顺序必须包含全部项目且不能重复。");
    } else if (entry.kind === "matching") {
      const right = props.right.map((item: { id: string }) => item.id);
      if (!sameSet(Object.keys(entry.correct_pairs), props.left.map((item: { id: string }) => item.id)) || Object.values(entry.correct_pairs).some(value => !right.includes(value))) fail(`${path}.correct_pairs`, "配对答案必须覆盖左侧，且引用存在的右侧项目；允许多对一。");
    }
  }
  return issues;
}
