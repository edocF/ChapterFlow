import { readFile, mkdir, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { createServer } from "vite";
import { z } from "zod";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const server = await createServer({ root, configFile: false, server: { middlewareMode: true }, appType: "custom", logLevel: "error" });
try {
  const { chapterPackageSchema } = await server.ssrLoadModule("/src/chapter/package-schema.ts");
  const { componentSchemas } = await server.ssrLoadModule("/src/chapter/catalog.ts");
  const { protectedAssessmentProps, gradedComponents, interactionContainers } = await server.ssrLoadModule("/src/chapter/assessment-schema.ts");
  const schema = z.toJSONSchema(chapterPackageSchema, { target: "draft-2020-12", io: "input" });
  schema.$id = "https://chapterflow.local/contracts/chapter-package-v1";
  schema.$defs ??= {};
  const element = schema.properties.render_spec.properties.elements.additionalProperties;
  element.properties.type.enum = Object.keys(componentSchemas).sort();
  element.allOf = [];
  for (const [name, props] of Object.entries(componentSchemas)) {
    const definition = z.toJSONSchema(props, { target: "draft-2020-12", io: "input" });
    delete definition.$schema;
    schema.$defs[`props_${name}`] = definition;
    element.allOf.push({ if: { properties: { type: { const: name } }, required: ["type"] }, then: { properties: { props: { $ref: `#/$defs/props_${name}` } } } });
  }
  schema["x-protected-assessment-props"] = protectedAssessmentProps;
  schema["x-graded-components"] = gradedComponents;
  schema["x-interaction-containers"] = interactionContainers;
  function sorted(value) {
    if (Array.isArray(value)) return value.map(sorted);
    if (value && typeof value === "object") return Object.fromEntries(Object.keys(value).sort().map(key => [key, sorted(value[key])]));
    return value;
  }
  const key = { type: "string", pattern: "^[a-z0-9][a-z0-9_-]{0,63}$" };
  const source = {
    $schema: schema.$schema,
    $id: "https://chapterflow.local/contracts/chapter-source-v1",
    $defs: structuredClone(schema.$defs),
    "x-protected-assessment-props": protectedAssessmentProps,
  };
  source.$defs.book = { type: "object", additionalProperties: false, required: ["chapters"], properties: { chapters: { type: "array", minItems: 1, maxItems: 1000, uniqueItems: true, items: key } } };
  const metadataFields = ["schema_version", "title", "learning_goal", "estimated_minutes", "sources", "handoff"];
  source.$defs.chapter = { type: "object", additionalProperties: false, required: [...metadataFields, "root"], properties: { ...Object.fromEntries(metadataFields.map(name => [name, structuredClone(schema.properties[name])])), root: key } };
  source.$defs.component = structuredClone(element);
  source.$defs.component.properties.children.items = key;
  source.$defs.assessment = structuredClone(schema.properties.assessment);
  const targets = [
    ["../contracts/chapter-package.schema.json", schema],
    ["../chapterflow/livingbook/chapter-package.schema.json", schema],
    ["../contracts/chapter-source.schema.json", source],
    ["../chapterflow/livingbook/chapter-source.schema.json", source],
  ];
  for (const [target, document] of targets) {
    const content = JSON.stringify(sorted(document), null, 2) + "\n";
    const file = path.resolve(root, target);
    if (process.argv.includes("--check")) {
      const existing = await readFile(file, "utf8").catch(() => null);
      if (existing !== content) throw new Error(`Chapter contract is stale: ${target}; run npm --prefix ui run contract:export`);
    } else {
      await mkdir(path.dirname(file), { recursive: true });
      await writeFile(file, content);
    }
  }
  console.log(process.argv.includes("--check") ? "PASS: chapter contracts match Zod/Catalog" : "Exported shared and packaged chapter contracts");
} finally {
  await server.close();
}
