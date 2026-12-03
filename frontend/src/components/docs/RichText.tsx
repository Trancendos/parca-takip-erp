// Small rich-text field: bold, italic, underline, numbered/bullet lists (with indent), sub/superscript.
// The HTML is cleaned on the server (only p, br, b, i, u, sub, sup, ol, ul, li survive) before it is stored
// or shown again, and pasting inserts plain text, so nothing from outside lands in the page.
import { useEffect, useRef } from "react";
import { Bold, IndentDecrease, IndentIncrease, Italic, List, ListOrdered, RemoveFormatting, Subscript, Superscript,
  Underline } from "lucide-react";
import { tx } from "../../api/i18n";

const TOOLS: { cmd: string; icon: typeof Bold; title: string }[] = [
  { cmd: "bold", icon: Bold, title: "Kalın (Ctrl+B)" },
  { cmd: "italic", icon: Italic, title: "İtalik (Ctrl+I)" },
  { cmd: "underline", icon: Underline, title: "Altı çizili (Ctrl+U)" },
  { cmd: "insertOrderedList", icon: ListOrdered, title: "Numaralı liste" },
  { cmd: "insertUnorderedList", icon: List, title: "Madde işaretli liste" },
  { cmd: "indent", icon: IndentIncrease, title: "Alt madde yap (Tab)" },
  { cmd: "outdent", icon: IndentDecrease, title: "Üst maddeye al (Shift+Tab)" },
  { cmd: "subscript", icon: Subscript, title: "Alt simge" },
  { cmd: "superscript", icon: Superscript, title: "Üst simge" },
  { cmd: "removeFormat", icon: RemoveFormatting, title: "Biçimi temizle" },
];

export default function RichText({ value, onChange, readOnly, boxed, placeholder }: {
  value: string; onChange: (html: string) => void; readOnly?: boolean; boxed?: boolean; placeholder?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const last = useRef<string>("");

  // the field is uncontrolled while it has focus; outside changes (reload, undo of a block) are written in
  useEffect(() => {
    const el = ref.current;
    if (!el || value === last.current || document.activeElement === el) return;
    el.innerHTML = value || "<p></p>";
    last.current = el.innerHTML;      // the browser may write the same HTML slightly differently
  }, [value]);

  const emit = () => {
    const el = ref.current;
    if (!el || el.innerHTML === last.current) return;     // a click through the text is not a change
    last.current = el.innerHTML;
    onChange(el.innerHTML);
  };

  const run = (cmd: string) => {
    ref.current?.focus();
    document.execCommand("defaultParagraphSeparator", false, "p");
    document.execCommand(cmd, false);
    emit();
  };

  return (
    <div className={`rt${boxed ? " rt-box" : ""}`}>
      {!readOnly && (
        <div className="rt-tools" onMouseDown={(e) => e.preventDefault()}>
          {TOOLS.map((t) => (
            <button key={t.cmd} type="button" className="rt-tool" title={tx(t.title)} onClick={() => run(t.cmd)}>
              <t.icon size={14} />
            </button>
          ))}
        </div>
      )}
      <div
        ref={ref}
        className="rt-area"
        contentEditable={!readOnly}
        suppressContentEditableWarning
        data-placeholder={placeholder ?? tx("Metin yazın…")}
        onFocus={() => document.execCommand("defaultParagraphSeparator", false, "p")}
        onInput={emit}
        onBlur={emit}
        onKeyDown={(e) => {
          if (e.key === "Tab") {
            e.preventDefault();
            run(e.shiftKey ? "outdent" : "indent");
          }
        }}
        onPaste={(e) => {
          e.preventDefault();
          const text = e.clipboardData.getData("text/plain");
          document.execCommand("insertText", false, text);
          emit();
        }}
        onDrop={(e) => e.preventDefault()}
      />
    </div>
  );
}
