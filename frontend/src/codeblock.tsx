import { CODE_LANGUAGES, HIGHLIGHT_LANGUAGES, LANGUAGE_ALIASES } from "@amy-workspaice/suite/code";
import "@amy-workspaice/suite/code.css";
import { Diagram, isDiagram } from "@amy-workspaice/suite/diagram";
import { CodeBlockLowlight } from "@tiptap/extension-code-block-lowlight";
import { NodeViewContent, NodeViewWrapper, ReactNodeViewRenderer, type NodeViewProps } from "@tiptap/react";
import { createLowlight } from "lowlight";
import { useState } from "react";

const registered = createLowlight(HIGHLIGHT_LANGUAGES);
const aliasesByName: Record<string, string[]> = {};
for (const [alias, name] of Object.entries(LANGUAGE_ALIASES)) (aliasesByName[name] ??= []).push(alias);
registered.registerAlias(aliasesByName);

/** Known languages are highlighted; anything else stays plain instead of being guessed. */
const lowlight = {
  ...registered,
  highlightAuto: (value: string) => ({ type: "root" as const, children: [{ type: "text" as const, value }], data: { language: undefined, relevance: 0 } }),
};

const LABELS: Record<string, string> = { mermaid: "Diagram (Mermaid)", plaintext: "Plain text", xml: "HTML / XML" };

function CodeBlockView({ node, updateAttributes, editor }: NodeViewProps) {
  const language = String(node.attrs.language || "");
  const diagram = isDiagram(language);
  const [editingDiagram, setEditingDiagram] = useState(false);
  const source = node.textContent;
  const showSource = !diagram || (editor.isEditable && (editingDiagram || !source.trim()));
  const options = language && !CODE_LANGUAGES.includes(language) ? [language, ...CODE_LANGUAGES] : CODE_LANGUAGES;
  return (
    <NodeViewWrapper
      className={diagram ? "code-node diagram-node" : "code-node"}
      data-language={language || undefined}
      data-change={node.attrs.suggestion ? node.attrs.suggestionChange || undefined : undefined}
      data-by={node.attrs.suggestion ? node.attrs.suggestionBy || undefined : undefined}
    >
      {editor.isEditable && (
        <div className="code-node-bar" contentEditable={false}>
          <select
            aria-label="Code language"
            value={language}
            onChange={(e) => updateAttributes({ language: e.target.value || null })}
          >
            <option value="">No language</option>
            {options.map((l) => (
              <option key={l} value={l}>
                {LABELS[l] ?? l}
              </option>
            ))}
          </select>
          {diagram && source.trim() && (
            <button type="button" className="link small" onClick={() => setEditingDiagram((v) => !v)}>
              {editingDiagram ? "Done" : "Edit diagram"}
            </button>
          )}
        </div>
      )}
      <pre className={showSource ? "amy-code" : "amy-code code-hidden"}>
        <NodeViewContent<"code"> as="code" className={language ? `hljs language-${language}` : "hljs"} />
      </pre>
      {diagram && source.trim() && (
        <div
          contentEditable={false}
          className="diagram-preview"
          title={editor.isEditable && !editingDiagram ? "Click to edit the diagram" : undefined}
          onClick={() => editor.isEditable && !editingDiagram && setEditingDiagram(true)}
        >
          <Diagram source={source} />
        </div>
      )}
    </NodeViewWrapper>
  );
}

/** Code blocks that keep their language, highlight it, and draw ``mermaid`` blocks (AMY-187). */
export const CodeBlock = CodeBlockLowlight.extend({
  addNodeView() {
    return ReactNodeViewRenderer(CodeBlockView);
  },
}).configure({ lowlight, defaultLanguage: null });
