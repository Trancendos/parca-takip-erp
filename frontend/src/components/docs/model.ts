// Document blocks and the numbering rules; mirror of backend app/core/docgen/blocks.py (outline, row_labels,
// figure_numbers), so the editor shows the same numbers the Word file will have while you type.

export type BlockType =
  | "heading" | "text" | "box" | "table" | "figure" | "parts"
  | "toc" | "figures" | "revisions" | "unit_order" | "missing" | "page_break";

export type Unit = { part_no: string; name: string; parent: string; parent_name: string };
export type PartRow = { id: string; part_no: string; name: string; qty: string; torque: string; image_id: number | null };

export type Block = {
  id: string; type: BlockType;
  level?: number; text?: string; numbered?: boolean; unit?: Unit;    // heading
  html?: string;                                                     // text, box
  title?: string; rows?: string[][] | PartRow[]; header_rows?: number; // table, parts
  image_id?: number | null; caption?: string; width?: number;        // figure
};

export type Revision = { rev: string; date: string; desc: string; by: string };
export type Meta = Record<string, unknown> & {
  title?: string; subtitle?: string; project?: string; customer?: string; doc_no?: string; revision?: string;
  date?: string; company?: string; profile?: string; cover?: string; accent?: string; number_start?: number;
  chapter_new_page?: boolean; revisions?: Revision[]; logo_image_id?: number | null; cover_image_id?: number | null;
  header_text?: string; footer_text?: string; notes?: string; template?: string;
};

export type Balloon = { row: string | null; text: string; target: [number, number]; circle: [number, number] };
export type BalloonStyle = { print_width_mm: number; circle_mm: number; font_mm: number; line_mm: number; dot_mm: number;
  color: string; fill: string; auto_grow: boolean };
export type DocImage = {
  id: number; filename: string; width: number; height: number; size: number; part_no: string; kind: string;
  caption: string; balloons: { style: BalloonStyle; items: Balloon[] } | null; balloon_count: number;
  uploaded_by: string; uploaded_at: string;
};

export type Heading = { id: string; level: number; number: string; text: string; chapter: number; letter: string; unit?: Unit };

export const AUTO_TITLES: Record<string, string> = {
  toc: "İçindekiler", figures: "Şekiller listesi", revisions: "Revizyon geçmişi",
  unit_order: "Montaj sırası tablosu", missing: "Eksik görseller listesi", page_break: "Sayfa sonu",
};

export const PARTS_COLUMNS = ["Montaj Sıra Nu.", "Parça Numarası", "Parça Tanımı", "Parça Miktarı",
  "Cıvata Tork Değerleri (Nm)", "Ürün Görseli"];

export const DEFAULT_STYLE: BalloonStyle = { print_width_mm: 80, circle_mm: 6, font_mm: 2.5, line_mm: 0.25, dot_mm: 1,
  color: "#000000", fill: "#FFFFFF", auto_grow: true };

export function newId(): string {
  return Math.random().toString(16).slice(2, 14).padEnd(12, "0");
}

export function letters(n: number): string {
  let out = "";
  while (n > 0) {
    const r = (n - 1) % 26;
    out = String.fromCharCode(65 + r) + out;
    n = Math.floor((n - 1) / 26);
  }
  return out;
}

export function outline(blocks: Block[], start = 1): Heading[] {
  const cnt = [start - 1, 0, 0];
  let chapter = 0, letter = "", units = 0;
  const out: Heading[] = [];
  for (const b of blocks) {
    if (b.type !== "heading") continue;
    const lvl = Math.min(Math.max(b.level ?? 1, 1), 3);
    let number = "";
    if (b.numbered !== false) {
      cnt[lvl - 1] += 1;
      for (let i = lvl; i < 3; i++) cnt[i] = 0;
      number = lvl === 1 ? `${cnt[0]}.` : cnt.slice(0, lvl).join(".");
    }
    if (lvl === 1) {
      if (b.numbered !== false) chapter = cnt[0];
      if (b.unit) { units += 1; letter = letters(units); } else letter = "";
    }
    out.push({ id: b.id, level: lvl, number, text: b.text ?? "", chapter, letter, unit: b.unit });
  }
  return out;
}

/** Each block with the heading it sits under. */
function walk(blocks: Block[], start: number): [Block, Heading | null][] {
  const info = new Map(outline(blocks, start).map((h) => [h.id, h]));
  let cur: Heading | null = null;
  return blocks.map((b) => {
    if (b.type === "heading") cur = info.get(b.id) ?? null;
    return [b, cur];
  });
}

export function rowLabels(blocks: Block[], start = 1): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [b, h] of walk(blocks, start)) {
    if (b.type !== "parts") continue;
    (b.rows as PartRow[] ?? []).forEach((r, i) => { out[r.id] = `${h?.letter ?? ""}${i + 1}`; });
  }
  return out;
}

export function figureNumbers(blocks: Block[], start = 1): Record<string, string> {
  const out: Record<string, string> = {};
  const seq: Record<number, number> = {};
  for (const [b, h] of walk(blocks, start)) {
    if (b.type !== "figure") continue;
    const ch = h?.chapter ?? 0;
    seq[ch] = (seq[ch] ?? 0) + 1;
    out[b.id] = `${ch}-${seq[ch]}`;
  }
  return out;
}

/** The parts table of the level-1 section that holds block `id` (balloons of a figure default to it). */
export function sectionParts(blocks: Block[], id: string): Block | null {
  let start = 0;
  const at = blocks.findIndex((b) => b.id === id);
  for (let i = 0; i <= at; i++) if (blocks[i].type === "heading" && (blocks[i].level ?? 1) === 1) start = i;
  for (let i = start; i < blocks.length; i++) {
    if (i > start && blocks[i].type === "heading" && (blocks[i].level ?? 1) === 1) break;
    if (blocks[i].type === "parts") return blocks[i];
  }
  return null;
}

export function blank(type: BlockType): Block {
  const id = newId();
  switch (type) {
    case "heading": return { id, type, level: 2, text: "", numbered: true };
    case "text": return { id, type, html: "<p></p>" };
    case "box": return { id, type, html: "<p><b>Montaj adımları:</b></p><ol><li></li></ol>" };
    case "table": return { id, type, title: "", header_rows: 1, rows: [["Sütun 1", "Sütun 2", "Sütun 3"], ["", "", ""], ["", "", ""]] };
    case "figure": return { id, type, image_id: null, caption: "", width: 80 };
    case "parts": return { id, type, title: "", rows: [{ id: newId(), part_no: "", name: "", qty: "1", torque: "", image_id: null }] };
    default: return { id, type };
  }
}

export const KIND_ORDER = ["montaj", "kademe", "yer", "parca", "foto", "diger"];
