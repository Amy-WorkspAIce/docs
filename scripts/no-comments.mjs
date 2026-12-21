/**
 * Fails if frontend code has comments (the suite's no-comments rule): TypeScript and JavaScript
 * (by the compiler's scanner), CSS and HTML. JSDoc blocks on declarations are allowed, like
 * Python docstrings, and so are linter directives. Run from the frontend folder after npm ci:
 *
 *     node ../scripts/no-comments.mjs
 *
 * Explain code with names and JSDoc. A workaround or a to-do belongs on a card, not a comment.
 */
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";

const ts = createRequire(join(process.cwd(), "package.json"))("typescript");
const ALLOWED = /^\/\/\/\s*<reference|eslint-|@ts-(ignore|expect-error|nocheck)|prettier-ignore|@vite-ignore|#__PURE__/;

function scriptComments(text, tsx) {
  const kind = tsx ? ts.ScriptKind.TSX : ts.ScriptKind.TS;
  const sf = ts.createSourceFile(tsx ? "x.tsx" : "x.ts", text, ts.ScriptTarget.Latest, true, kind);
  const seen = new Map();
  const add = (ranges) => ranges && ranges.forEach((r) => seen.set(r.pos, r));
  const visit = (node) => {
    if (node.kind === ts.SyntaxKind.JsxText) return;
    add(ts.getLeadingCommentRanges(text, node.pos));
    add(ts.getTrailingCommentRanges(text, node.end));
    if (ts.isJsxExpression(node) && !node.expression) {
      const start = node.getStart(sf);
      if (/^\{\s*\/\*[\s\S]*\*\/\s*\}$/.test(text.slice(start, node.end))) seen.set(start, { pos: start, end: node.end });
    }
    node.getChildren(sf).forEach(visit);
  };
  visit(sf);
  add(ts.getLeadingCommentRanges(text, sf.endOfFileToken.pos));
  return [...seen.values()].filter((r) => !text.startsWith("/**", r.pos));
}

function matches(text, re) {
  return [...text.matchAll(re)].map((m) => ({ pos: m.index, end: m.index + m[0].length }));
}

function htmlComments(text) {
  const found = matches(text, /<!--[\s\S]*?-->/g);
  for (const m of text.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/g)) {
    const at = m.index + m[0].indexOf(m[1]);
    for (const r of scriptComments(m[1], false)) found.push({ pos: at + r.pos, end: at + r.end });
  }
  for (const m of text.matchAll(/<style\b[^>]*>([\s\S]*?)<\/style>/g)) {
    const at = m.index + m[0].indexOf(m[1]);
    for (const r of matches(m[1], /\/\*[\s\S]*?\*\//g)) found.push({ pos: at + r.pos, end: at + r.end });
  }
  return found;
}

const root = execFileSync("git", ["rev-parse", "--show-toplevel"], { encoding: "utf8" }).trim();
const files = execFileSync("git", ["ls-files"], { cwd: root, encoding: "utf8" }).split("\n").filter(Boolean);
const bad = [];
for (const name of files) {
  let ranges;
  let text;
  try {
    if (/\.(tsx|jsx)$/.test(name)) ranges = scriptComments((text = readFileSync(join(root, name), "utf8")), true);
    else if (/\.(ts|mts|cts|js|mjs|cjs)$/.test(name)) ranges = scriptComments((text = readFileSync(join(root, name), "utf8")), false);
    else if (/\.css$/.test(name)) ranges = matches((text = readFileSync(join(root, name), "utf8")), /\/\*[\s\S]*?\*\//g);
    else if (/\.html$/.test(name)) ranges = htmlComments((text = readFileSync(join(root, name), "utf8")));
    else continue;
  } catch {
    continue;
  }
  for (const r of ranges) {
    const body = text.slice(r.pos, r.end);
    if (ALLOWED.test(body.replace(/^\{\s*\/\*\s*/, "/*"))) continue;
    const line = text.slice(0, r.pos).split("\n").length;
    bad.push(`${name}:${line}: ${body.split("\n")[0]}`);
  }
}
for (const line of bad) console.log(line);
if (bad.length) {
  console.log(`\n${bad.length} comment(s). Use clear names or JSDoc; put workarounds and to-dos on a card.`);
  process.exit(1);
}
