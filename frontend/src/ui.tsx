import { Highlight, type PrismTheme } from "prism-react-renderer";
import { useEffect, useRef } from "react";

export const LANGUAGE_NAMES: Record<string, string> = {
  python: "Python", javascript: "JavaScript", typescript: "TypeScript", tsx: "TypeScript", java: "Java", docs: "Docs", config: "Config",
};

const theme: PrismTheme = {
  plain: {},
  styles: [
    { types: ["comment", "prolog"], style: { color: "var(--syn-comment)", fontStyle: "italic" } },
    { types: ["string", "attr-value", "char", "triple-quoted-string"], style: { color: "var(--syn-string)" } },
    { types: ["keyword", "boolean", "important", "atrule"], style: { color: "var(--syn-keyword)" } },
    { types: ["function", "class-name", "tag", "title"], style: { color: "var(--syn-name)" } },
    { types: ["number", "constant", "decorator", "annotation", "attr-name", "key"], style: { color: "var(--syn-number)" } },
  ],
};
// The highlighter has no Java grammar; C++ colours it closely enough.
const GRAMMAR: Record<string, string> = { java: "cpp", docs: "markdown", config: "yaml", javascript: "jsx" };

export function CodeBlock({ code, language, start = 1, marked, scrollTo, onLine }: {
  code: string; language: string; start?: number; marked?: [number, number]; scrollTo?: number; onLine?: (line: number) => void;
}) {
  const target = useRef<HTMLDivElement>(null);
  useEffect(() => { target.current?.scrollIntoView({ block: "center" }); }, [scrollTo, code]);
  return (
    <Highlight code={code} language={GRAMMAR[language] ?? language} theme={theme}>
      {({ tokens, getTokenProps }) => (
        <pre className="code" tabIndex={0}>
          {tokens.map((line, i) => {
            const number = start + i;
            const on = marked && number >= marked[0] && number <= marked[1];
            return (
              <div key={i} ref={number === scrollTo ? target : undefined} className={on ? "line on" : "line"}
                onClick={onLine && (() => onLine(number))}>
                <span className="no">{number}</span>
                <code>{line.map((token, k) => <span key={k} {...getTokenProps({ token })} />)}</code>
              </div>
            );
          })}
        </pre>
      )}
    </Highlight>
  );
}

export function Problem({ text }: { text: string }) {
  return <p className="problem" role="alert">{text}</p>;
}

export function Path({ path }: { path: string }) {
  const cut = path.lastIndexOf("/") + 1;
  return <span className="path" title={path}><span>{path.slice(0, cut)}</span><b>{path.slice(cut)}</b></span>;
}

export const count = (n: number, one: string, many = one + "s") => `${n.toLocaleString()} ${n === 1 ? one : many}`;
