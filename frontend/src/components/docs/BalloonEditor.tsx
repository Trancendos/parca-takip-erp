// Balloon editor: pick a parts-table row, click its spot on the picture, the circle is placed around the part
// (server layout, lines do not cross). Circles and targets can be dragged. Balloons keep the row id, the label
// (A7 ...) is worked out from the document, so moving rows or units renumbers the pictures too.
import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowDownUp, Check, MousePointerClick, Sparkles, Trash2, X } from "lucide-react";
import { api } from "../../api/client";
import { tx } from "../../api/i18n";
import { errText, useToast } from "../Toast";
import { Balloon, BalloonStyle, Block, DEFAULT_STYLE, DocImage, PartRow } from "./model";

type Props = {
  docId: number; image: DocImage; blocks: Block[]; labels: Record<string, string>; images: DocImage[];
  partsId: string | null; onClose: () => void; onSaved: (img: DocImage) => void;
  onReorder: (partsId: string, rows: PartRow[]) => void;
};

function diameter(st: BalloonStyle, w: number, label: string): number {
  const ppm = w / Math.max(st.print_width_mm, 1e-6);
  let d = st.circle_mm * ppm;
  if (st.auto_grow) d = Math.max(d, 0.62 * st.font_mm * ppm * label.length + 0.9 * st.font_mm * ppm * 0.6);
  return d;
}

function clockwise(items: Balloon[], w: number, h: number): number[] {
  const cx = w / 2, cy = h / 2, start = Math.atan2(-cy, -cx), tau = 2 * Math.PI;
  const ang = (i: number) => ((Math.atan2(items[i].circle[1] - cy, items[i].circle[0] - cx) - start) % tau + tau) % tau;
  return items.map((_, i) => i).sort((a, b) => ang(a) - ang(b));
}

export default function BalloonEditor({ docId, image, blocks, labels, images, partsId, onClose, onSaved, onReorder }: Props) {
  const toast = useToast();
  const W = image.width, H = image.height;
  const [items, setItems] = useState<Balloon[]>(() => image.balloons?.items ?? []);
  const [style, setStyle] = useState<BalloonStyle>(() => ({ ...DEFAULT_STYLE, ...(image.balloons?.style ?? {}) }));
  const [tableId, setTableId] = useState<string | null>(partsId ?? blocks.find((b) => b.type === "parts")?.id ?? null);
  const [current, setCurrent] = useState<string | null>(null);     // row to place next
  const [freeText, setFreeText] = useState("");
  const [sel, setSel] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [dirty, setDirty] = useState(false);
  const svg = useRef<SVGSVGElement>(null);
  const drag = useRef<{ i: number; part: "circle" | "target"; dx: number; dy: number } | null>(null);

  const tables = blocks.filter((b) => b.type === "parts");
  const rows = (tables.find((t) => t.id === tableId)?.rows ?? []) as PartRow[];
  const label = (b: Balloon) => (b.row ? labels[b.row] ?? "?" : b.text || "?");
  const here = new Set(items.map((b) => b.row).filter(Boolean) as string[]);
  const elsewhere = useMemo(() => {
    const s = new Set<string>();
    images.filter((i) => i.id !== image.id).forEach((i) => i.balloons?.items.forEach((b) => b.row && s.add(b.row)));
    return s;
  }, [images, image.id]);

  // start with the first row that has no balloon anywhere yet
  useEffect(() => {
    if (current && rows.some((r) => r.id === current)) return;
    setCurrent(rows.find((r) => !here.has(r.id) && !elsewhere.has(r.id))?.id ?? rows.find((r) => !here.has(r.id))?.id ?? null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tableId]);

  const change = (next: Balloon[]) => { setItems(next); setDirty(true); };

  const point = (e: { clientX: number; clientY: number }): [number, number] => {
    const el = svg.current;
    const m = el?.getScreenCTM();
    if (!el || !m) return [0, 0];
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(m.inverse());
    return [Math.min(Math.max(p.x, 0), W), Math.min(Math.max(p.y, 0), H)];
  };

  async function add(target: [number, number]) {
    const row = current;
    const text = row ? "" : freeText.trim();
    if (!row && !text) {
      toast(tx("Önce soldan bir satır seçin ya da serbest etiket yazın."), true);
      return;
    }
    const lb = row ? labels[row] ?? "?" : text;
    const r = diameter(style, W, lb) / 2;
    const guess: [number, number] = [target[0], Math.max(r, target[1] - 4 * r)];
    const b: Balloon = { row, text, target, circle: guess };
    const next = [...items, b];
    change(next);
    const k = next.length - 1;
    if (row) {        // move on to the next row without a balloon
      const used = new Set([...here, row]);
      const at = rows.findIndex((x) => x.id === row);
      const after = [...rows.slice(at + 1), ...rows.slice(0, at)].find((x) => !used.has(x.id) && !elsewhere.has(x.id))
        ?? [...rows.slice(at + 1), ...rows.slice(0, at)].find((x) => !used.has(x.id));
      setCurrent(after?.id ?? null);
    }
    try {
      const res = await api.post<{ circles: [number, number][] }>(`/documents/${docId}/images/${image.id}/layout`, {
        targets: [target], labels: [lb], style,
        fixed: items.map((x) => ({ target: x.target, circle: x.circle, label: label(x) })),
      });
      setItems((cur) => cur.map((x, i) => (i === k && x.target === target ? { ...x, circle: res.circles[0] } : x)));
    } catch (e) {
      toast(errText(e), true);
    }
  }

  async function autoLayout() {
    if (!items.length) return;
    setBusy(true);
    try {
      const res = await api.post<{ circles: [number, number][] }>(`/documents/${docId}/images/${image.id}/layout`, {
        targets: items.map((b) => b.target), labels: items.map(label), style,
      });
      change(items.map((b, i) => ({ ...b, circle: res.circles[i] ?? b.circle })));
    } catch (e) {
      toast(errText(e), true);
    } finally {
      setBusy(false);
    }
  }

  /** Puts the table rows of this picture in clockwise balloon order (top-left first), in the places those rows
   *  already had, so labels grow clockwise as the document format wants. */
  function sortClockwise() {
    const t = tables.find((x) => x.id === tableId);
    if (!t) return;
    const own = items.map((b, i) => ({ b, i })).filter(({ b }) => b.row && rows.some((r) => r.id === b.row));
    if (own.length < 2) return;
    const order = clockwise(own.map((o) => o.b), W, H).map((k) => own[k].b.row as string);
    const slots = rows.map((r, i) => (order.includes(r.id) ? i : -1)).filter((i) => i >= 0);
    const next = [...rows];
    slots.forEach((slot, k) => { next[slot] = rows.find((r) => r.id === order[k]) as PartRow; });
    onReorder(t.id, next);
    toast(tx("Tablo satırları balon sırasına göre dizildi."));
  }

  async function save() {
    setBusy(true);
    try {
      const out = await api.put<DocImage>(`/documents/${docId}/images/${image.id}`, {
        balloons: items.length ? { style, items } : null,
      });
      onSaved(out);
      setDirty(false);
      onClose();
    } catch (e) {
      toast(errText(e), true);
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.key === "Delete" || e.key === "Backspace") && sel !== null && !(e.target instanceof HTMLInputElement)
        && !(e.target instanceof HTMLSelectElement)) {
        change(items.filter((_, i) => i !== sel));
        setSel(null);
      }
      if (e.key === "Escape") setSel(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const ppm = W / Math.max(style.print_width_mm, 1e-6);
  const lw = Math.max(1, style.line_mm * ppm);
  const font = style.font_mm * ppm * 1.35;
  const num = (k: keyof BalloonStyle, v: string) => { setStyle({ ...style, [k]: Number(v) || 0 }); setDirty(true); };

  return (
    <div className="modal-back" onClick={() => (!dirty || confirm(tx("Kaydedilmemiş balon değişiklikleri kaybolacak. Kapatılsın mı?"))) && onClose()}>
      <div className="modal bal-modal" role="dialog" aria-label={tx("Balon editörü")} onClick={(e) => e.stopPropagation()}>
        <div className="row bal-head">
          <b>{tx("Balon editörü")}</b>
          <span className="muted">{image.filename}</span>
          <span style={{ flex: 1 }} />
          <button className="btn small" disabled={busy || !items.length} onClick={autoLayout} title={tx("Tüm yuvarlakları parçanın çevresine, çizgiler kesişmeyecek şekilde dizer")}>
            <Sparkles size={14} /> {tx("Otomatik yerleştir")}
          </button>
          <button className="btn small" disabled={busy || items.length < 2} onClick={sortClockwise} title={tx("Sol üstten başlayıp saat yönünde artacak şekilde tablo satırlarını sıralar")}>
            <ArrowDownUp size={14} /> {tx("Saat yönünde numarala")}
          </button>
          <button className="btn small" disabled={!items.length} onClick={() => confirm(tx("Bu görseldeki tüm balonlar silinsin mi?")) && change([])}>
            <Trash2 size={14} /> {tx("Tümünü sil")}
          </button>
          <button className="btn primary small" disabled={busy} onClick={save}><Check size={14} /> {tx("Kaydet")}</button>
          <button className="btn small" onClick={onClose} title={tx("Kapat")}><X size={14} /></button>
        </div>
        <div className="bal-body">
          <aside className="bal-side">
            <label className="muted">{tx("Ürün tablosu")}</label>
            <select value={tableId ?? ""} onChange={(e) => setTableId(e.target.value || null)}>
              {!tables.length && <option value="">{tx("Dokümanda ürün tablosu yok")}</option>}
              {tables.map((t) => <option key={t.id} value={t.id}>{t.title || tx("Ürün tablosu")}</option>)}
            </select>
            <div className="bal-rows">
              {rows.map((r) => (
                <button key={r.id} type="button" className={`bal-row${current === r.id ? " on" : ""}`}
                  onClick={() => { setCurrent(r.id); setFreeText(""); }}>
                  <b>{labels[r.id] ?? "?"}</b>
                  <span>{r.part_no && r.part_no !== "-" ? r.part_no : ""} {r.name}</span>
                  {here.has(r.id) ? <Check size={13} className="ok" /> : elsewhere.has(r.id) ? <span className="muted" title={tx("Başka görselde balonu var")}>•</span> : null}
                </button>
              ))}
            </div>
            <label className="muted">{tx("Serbest etiket (tabloda olmayan)")}</label>
            <input value={freeText} maxLength={20} placeholder="Örn. X1" onChange={(e) => { setFreeText(e.target.value); setCurrent(null); }} />
            <div className="bal-style">
              <label>{tx("Baskı genişliği (mm)")}<input type="number" min={10} max={1000} value={style.print_width_mm} onChange={(e) => num("print_width_mm", e.target.value)} /></label>
              <label>{tx("Yuvarlak (mm)")}<input type="number" step={0.5} min={1} max={50} value={style.circle_mm} onChange={(e) => num("circle_mm", e.target.value)} /></label>
              <label>{tx("Yazı (mm)")}<input type="number" step={0.1} min={0.5} max={30} value={style.font_mm} onChange={(e) => num("font_mm", e.target.value)} /></label>
              <label>{tx("Çizgi (mm)")}<input type="number" step={0.05} min={0.05} max={5} value={style.line_mm} onChange={(e) => num("line_mm", e.target.value)} /></label>
            </div>
            {sel !== null && items[sel] && (
              <div className="card flat bal-sel">
                <div className="row"><b>{label(items[sel])}</b><span style={{ flex: 1 }} />
                  <button className="btn small danger" onClick={() => { change(items.filter((_, i) => i !== sel)); setSel(null); }}>
                    <Trash2 size={13} /> {tx("Sil")}</button></div>
                <select value={items[sel].row ?? ""} onChange={(e) => change(items.map((b, i) => (i === sel ? { ...b, row: e.target.value || null } : b)))}>
                  <option value="">{tx("Serbest etiket")}</option>
                  {rows.map((r) => <option key={r.id} value={r.id}>{labels[r.id]} {r.part_no} {r.name}</option>)}
                </select>
                {!items[sel].row && (
                  <input value={items[sel].text} maxLength={20} onChange={(e) => change(items.map((b, i) => (i === sel ? { ...b, text: e.target.value } : b)))} />
                )}
              </div>
            )}
            <p className="muted bal-help"><MousePointerClick size={13} /> {tx("Satırı seçip görselde parçanın üstüne tıklayın. Yuvarlağı ya da ucu sürükleyerek taşıyın; seçili balonu Delete ile silin.")}</p>
          </aside>
          <div className="bal-canvas">
            <svg ref={svg} viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="xMidYMid meet"
              onPointerDown={(e) => {
                if (e.target !== e.currentTarget && (e.target as Element).tagName !== "image") return;
                setSel(null);
                add(point(e));
              }}
              onPointerMove={(e) => {
                const d = drag.current;
                if (!d) return;
                const [x, y] = point(e);
                setItems((cur) => cur.map((b, i) => (i !== d.i ? b : d.part === "circle"
                  ? { ...b, circle: [x - d.dx, y - d.dy] } : { ...b, target: [x - d.dx, y - d.dy] })));
                setDirty(true);
              }}
              onPointerUp={() => { drag.current = null; }}
              onPointerLeave={() => { drag.current = null; }}>
              <image href={`/api/documents/${docId}/images/${image.id}/file`} x={0} y={0} width={W} height={H} />
              {items.map((b, i) => {
                const r = diameter(style, W, label(b)) / 2;
                const [tx_, ty] = b.target, [cx, cy] = b.circle;
                const dist = Math.hypot(tx_ - cx, ty - cy) || 1;
                const ex = cx + ((tx_ - cx) * r) / dist, ey = cy + ((ty - cy) * r) / dist;
                return dist > r ? <line key={`l${i}`} x1={ex} y1={ey} x2={tx_} y2={ty} stroke={style.color} strokeWidth={lw} /> : null;
              })}
              {items.map((b, i) => {
                const r = diameter(style, W, label(b)) / 2;
                const dot = Math.max(style.dot_mm * ppm / 2, lw);
                const grab = (part: "circle" | "target") => (e: React.PointerEvent) => {
                  e.stopPropagation();
                  (e.currentTarget as Element).setPointerCapture?.(e.pointerId);
                  const [x, y] = point(e);
                  const base = part === "circle" ? b.circle : b.target;
                  drag.current = { i, part, dx: x - base[0], dy: y - base[1] };
                  setSel(i);
                };
                return (
                  <g key={`b${i}`} className={sel === i ? "bal-on" : undefined}>
                    <circle cx={b.target[0]} cy={b.target[1]} r={dot * 2.2} fill="transparent" onPointerDown={grab("target")} style={{ cursor: "move" }} />
                    <circle cx={b.target[0]} cy={b.target[1]} r={dot} fill={style.color} pointerEvents="none" />
                    <circle cx={b.circle[0]} cy={b.circle[1]} r={r} fill={style.fill} stroke={sel === i ? "#2563eb" : style.color}
                      strokeWidth={sel === i ? lw * 2.5 : lw} onPointerDown={grab("circle")} style={{ cursor: "move" }} />
                    <text x={b.circle[0]} y={b.circle[1]} fontSize={font} textAnchor="middle" dominantBaseline="central"
                      fill={style.color} fontFamily="Arial, sans-serif" pointerEvents="none">{label(b)}</text>
                  </g>
                );
              })}
            </svg>
          </div>
        </div>
      </div>
    </div>
  );
}
