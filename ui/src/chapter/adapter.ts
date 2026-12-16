import { validateSpec, type Spec } from "@json-render/core";
import { chapterCatalog, componentSchemas, type ChapterComponentName, type ChapterRenderSpec } from "./catalog";
import { chapterPackageSchema, type ChapterPackage } from "./package-schema";
import { protectedAssessmentProps } from "./assessment-schema";
import { validateAssessments } from "./assessment-validation";

export type ChapterPackageIssue = {
  path: string;
  code:
    | "invalid_package"
    | "unknown_component"
    | "invalid_props"
    | "missing_child"
    | "circular_children"
    | "invalid_root_type"
    | "protected_assessment_data"
    | "invalid_spec"
    | "invalid_assessment";
  message: string;
};

export type ChapterPackageResult =
  | { ok: true; chapter: ChapterPackage; renderSpec: ChapterRenderSpec }
  | { ok: false; issues: ChapterPackageIssue[] };

const protectedPropNames = new Set(protectedAssessmentProps);

function pathFrom(parts: PropertyKey[]) {
  return parts.map(String).join(".");
}

function findCycle(
  root: string,
  elements: Record<string, { children: string[] }>,
): { from: string } | null {
  const visiting = new Set<string>();
  const visited = new Set<string>();

  const visit = (key: string): { from: string } | null => {
    if (visiting.has(key)) return { from: key };
    if (visited.has(key) || !elements[key]) return null;

    visiting.add(key);
    for (const child of elements[key].children) {
      if (visiting.has(child)) return { from: key };
      const nested = visit(child);
      if (nested) return nested;
    }
    visiting.delete(key);
    visited.add(key);
    return null;
  };

  return visit(root);
}

export function parseChapterPackage(input: unknown): ChapterPackageResult {
  const envelope = chapterPackageSchema.safeParse(input);
  if (!envelope.success) {
    return {
      ok: false,
      issues: envelope.error.issues.map((issue) => ({
        path: pathFrom(issue.path),
        code: "invalid_package" as const,
        message: issue.message,
      })),
    };
  }

  const spec = envelope.data.render_spec;
  const safetyIssues: ChapterPackageIssue[] = [];
  const rootElement = spec.elements[spec.root];

  if (rootElement && rootElement.type !== "ChapterRoot") {
    safetyIssues.push({
      path: "render_spec.root",
      code: "invalid_root_type",
      message: "章节根元素必须是 ChapterRoot。",
    });
  }

  for (const [elementId, element] of Object.entries(spec.elements)) {
    if (!chapterCatalog.componentNames.includes(element.type)) {
      safetyIssues.push({
        path: `render_spec.elements.${elementId}.type`,
        code: "unknown_component",
        message: `组件 ${element.type} 不在 ChapterFlow Catalog 中。`,
      });
      continue;
    }

    for (const propName of Object.keys(element.props)) {
      if (protectedPropNames.has(propName)) {
        safetyIssues.push({
          path: `render_spec.elements.${elementId}.props.${propName}`,
          code: "protected_assessment_data",
          message: "正确答案和评分规则必须保存在受保护的 assessment 中。",
        });
      }
    }
  }

  const cycle = findCycle(spec.root, spec.elements);
  if (cycle) {
    safetyIssues.push({
      path: `render_spec.elements.${cycle.from}.children`,
      code: "circular_children",
      message: "章节元素不能形成循环引用。",
    });
  }

  const structural = validateSpec(spec as Spec, { checkOrphans: true });
  for (const issue of structural.issues) {
    if (issue.severity !== "error" && issue.code !== "orphaned_element") continue;
    const path = issue.code === "missing_child" && issue.elementKey
      ? `render_spec.elements.${issue.elementKey}.children`
      : issue.elementKey
        ? `render_spec.elements.${issue.elementKey}`
        : "render_spec";
    safetyIssues.push({
      path,
      code: issue.code === "missing_child" ? "missing_child" : "invalid_spec",
      message: issue.message,
    });
  }

  if (safetyIssues.length > 0) {
    return { ok: false, issues: safetyIssues };
  }

  const propIssues: ChapterPackageIssue[] = [];
  for (const [elementId, element] of Object.entries(spec.elements)) {
    const propsSchema = componentSchemas[element.type as ChapterComponentName];
    const parsedProps = propsSchema.safeParse(element.props);
    if (!parsedProps.success) {
      for (const issue of parsedProps.error.issues) {
        propIssues.push({
          path: `render_spec.elements.${elementId}.props${issue.path.length ? `.${pathFrom(issue.path)}` : ""}`,
          code: "invalid_props",
          message: issue.message,
        });
      }
    }
  }

  if (propIssues.length > 0) return { ok: false, issues: propIssues };

  const catalogResult = chapterCatalog.validate(spec);
  if (!catalogResult.success) {
    return {
      ok: false,
      issues: (catalogResult.error?.issues ?? []).map((issue) => ({
        path: `render_spec.${pathFrom(issue.path)}`,
        code: "invalid_spec" as const,
        message: issue.message,
      })),
    };
  }

  const renderSpec = catalogResult.data as ChapterRenderSpec;
  const chapter = {
    ...envelope.data,
    render_spec: renderSpec,
  } as ChapterPackage;

  const assessmentIssues = validateAssessments(chapter);
  if (assessmentIssues.length) return { ok: false, issues: assessmentIssues };
  return { ok: true, chapter, renderSpec };
}
