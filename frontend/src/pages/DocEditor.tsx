// Document editor (Dokümantasyon): block list with live numbering, rich text, tables, figures with balloons,
// parts tables from the BOM, settings and the Word export. Saves itself a moment after each change.
import { useQuery } from "@tanstack/react-query";
import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import {
  ArrowDown, ArrowUp, BookOpen, Box as BoxIcon, CircleDot, Copy, FileDown, Heading, Image as ImageIcon, ListTree,
  Plus, Rows3, Settings, Table, Trash2, Type, Undo2, Wand2,
} from "lucide-react";
import { ApiError, api, download } from "../api/client";
import { useAuth } from "../api/auth";
import { tx } from "../api/i18n";
import { Page } from "../components/Layout";
import { errText, useToast } from "../components/Toast";
import BalloonEditor from "../components/docs/BalloonEditor";
import DocSettings from "../components/docs/DocSettings";
import ImageLibrary, { imageUrl } from "../components/docs/ImageLibrary";
import RichText from "../components/docs/RichText";
import {
  AUTO_TITLES, Block, BlockType, DocImage, Meta, PARTS_COLUMNS, PartRow, blank, figureNumbers, newId, outline,
  rowLabels, sectionParts,
} from "../components/docs/model";

type DocOut = {
  id: number; title: string; template: string; project_id: number | null; meta: Meta; content: { blocks: Block[] };
  rev: number; images: DocImage[];
};
type MetaInfo = { templates: { key: string; name: string }[]; profiles: string[];
  covers: { name: string; description: string }[]; kinds: Record<string, string> };
type UnitInfo = { part_no: string; name: string; depth: number; parent: string; children: number; in_document: boolean; qty: number };
type Pick = { kind: "figure"; block: string } | { kind: "row"; block: string; row: string } | { kind: "meta"; field: "logo_image_id" | "cover_image_id" };

const INSERT: { type: BlockType; label: string; icon: typeof Type }[] = [
  { type: "heading", label: "Başlık", icon: Heading },
  { type: "text", label: "Metin", icon: Type },
  { type: "box", label: "Çerçeveli metin", icon: BoxIcon },
  { type: "table", label: "Tablo", icon: Table },
  { type: "figure", label: "Şekil", icon: ImageIcon },
  { type: "parts", label: "Ürün tablosu", icon: Rows3 },
];
const AUTO: BlockType[] = ["toc", "figures", "revisions", "unit_order", "missing", "page_break"];

function hash(s: string): string {
  let h = 0;
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
  return (h >>> 0).toString(36);
}

/** One editor per document: a new id starts a fresh editor, so one document's state can never be saved to another. */
export default function DocEditorRoute() {
  const { id } = useParams();
  return <DocEditor key={id} docId={Number(id)} />;
}

function DocEditor({ docId }: { docId: number }) {
  const toast = useToast();
  const { can } = useAuth();
  const canEdit = can("docs", "edit");
  const q = useQuery({ queryKey: ["document", docId], queryFn: () => api.get<DocOut>(`/documents/${docId}`), staleTime: Infinity });
  const info = useQuery({ queryKey: ["documents", "meta"], queryFn: () => api.get<MetaInfo>("/documents/meta"), staleTime: Infinity });

  const [blocks, setBlocks] = useState<Block[]>([]);
  const [meta, setMeta] = useState<Meta>({});
  const [images, setImages] = useState<DocImage[]>([]);
  const [loaded, setLoaded] = useState<number | null>(null);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [conflict, setConflict] = useState<string | null>(null);
  const [panel, setPanel] = useState<"" | "settings" | "images" | "units">("");
  const [pick, setPick] = useState<Pick | null>(null);
  const [balloonFor, setBalloonFor] = useState<{ image: DocImage; parts: string | null } | null>(null);
  const [insertAt, setInsertAt] = useState<number | null>(null);
  const [exporting, setExporting] = useState(false);
  const [again, setAgain] = useState(0);
  const [undoCount, setUndoCount] = useState(0);
  const revRef = useRef(0);
  const pending = useRef<Promise<void> | null>(null);
  const ver = useRef(0);                 // goes up with every change; a save clears "dirty" only if nothing changed meanwhile
  const latest = useRef<{ blocks: Block[]; meta: Meta; dirty: boolean; conflict: boolean }>({ blocks: [], meta: {}, dirty: false, conflict: false });
  const history = useRef<Block[][]>([]);  // block lists before structural changes (insert, move, delete), for "Geri al"
  latest.current = { blocks, meta, dirty, conflict: !!conflict };

  const reset = useCallback((d: DocOut) => {
    setBlocks(d.content?.blocks ?? []);
    setMeta(d.meta ?? {});
    setImages(d.images);
    revRef.current = d.rev;
    history.current = [];
    setUndoCount(0);
    setDirty(false);
    setConflict(null);
    setLoaded(d.id);
  }, []);

  useEffect(() => { if (q.data && loaded !== q.data.id) reset(q.data); }, [q.data, loaded, reset]);

  const start = Number(meta.number_start ?? 1);
  const heads = useMemo(() => outline(blocks, start), [blocks, start]);
  const headInfo = useMemo(() => new Map(heads.map((h) => [h.id, h])), [heads]);
  const labels = useMemo(() => rowLabels(blocks, start), [blocks, start]);
  const figs = useMemo(() => figureNumbers(blocks, start), [blocks, start]);
  const labelKey = useMemo(() => hash(JSON.stringify(labels)), [labels]);

  /** Change the block list; `record` keeps the old list for "Geri al" (structural changes only). */
  const edit = useCallback((fn: (b: Block[]) => Block[], record = false) => {
    setBlocks((cur) => {
      const next = fn(cur);
      if (record && next !== cur && history.current[history.current.length - 1] !== cur) {
        history.current = [...history.current.slice(-29), cur];
        setUndoCount(history.current.length);
      }
      return next;
    });
    ver.current += 1;
    setDirty(true);
  }, []);
  const update = useCallback((bid: string, patch: Partial<Block>) =>
    edit((cur) => cur.map((b) => (b.id === bid ? { ...b, ...patch } : b))), [edit]);
  const setMetaDirty = (m: Meta) => { setMeta(m); ver.current += 1; setDirty(true); };
  const undo = () => {
    const prev = history.current.pop();
    setUndoCount(history.current.length);
    if (prev) { setBlocks(prev); ver.current += 1; setDirty(true); }
  };

  const put = useCallback((force: boolean) => {
    const { blocks: b, meta: m } = latest.current;
    return api.put<{ rev: number }>(`/documents/${docId}`, {
      title: (m.title || "").trim() || undefined, meta: m, content: { blocks: b }, rev: force ? undefined : revRef.current,
    });
  }, [docId]);

  const save = useCallback(async (force = false) => {
    if (!canEdit) return;
    if (pending.current) { await pending.current; }
    const v = ver.current;
    setSaving(true);
    const run = (async () => {
      try {
        const out = await put(force);
        revRef.current = out.rev;
        setConflict(null);
        if (ver.current === v) setDirty(false);
        else setAgain((x) => x + 1);          // typed while saving: save again
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) setConflict(errText(e));
        else toast(errText(e), true);
      } finally {
        setSaving(false);
      }
    })();
    pending.current = run;
    await run;
    if (pending.current === run) pending.current = null;
  }, [canEdit, put, toast]);

  // autosave two seconds after the last change
  useEffect(() => {
    if (!dirty || conflict || !canEdit) return;
    const t = setTimeout(() => save(), 2000);
    return () => clearTimeout(t);
  }, [dirty, blocks, meta, conflict, canEdit, save, again]);

  // leaving the page (Dokümanlar link, another menu) sends what is not saved yet
  useEffect(() => () => {
    const l = latest.current;
    if (!l.dirty || l.conflict || !canEdit) return;
    const send = () => put(false).catch(() => undefined);
    if (pending.current) pending.current.then(send); else send();
  }, [canEdit, put]);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); save(); }
      const t = e.target as HTMLElement | null;
      const typing = !!t && (t.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName));
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === "z" && !typing && history.current.length) {
        e.preventDefault();
        undo();
      }
    };
    const leave = (e: BeforeUnloadEvent) => { if (dirty) { e.preventDefault(); e.returnValue = ""; } };
    window.addEventListener("keydown", key);
    window.addEventListener("beforeunload", leave);
    return () => { window.removeEventListener("keydown", key); window.removeEventListener("beforeunload", leave); };
  }, [save, dirty]);

  async function exportDocx() {
    setExporting(true);
    try {
      if (dirty) await save();
      await download(`/documents/${docId}/docx`, `${meta.doc_no || meta.title || "dokuman"}.docx`);
    } catch (e) {
      toast(errText(e), true);
    } finally {
      setExporting(false);
    }
  }

  function insert(at: number, nb: Block[]) {
    edit((cur) => [...cur.slice(0, at), ...nb, ...cur.slice(at)], true);
    setInsertAt(null);
    setTimeout(() => document.getElementById(`blk-${nb[0].id}`)?.scrollIntoView({ behavior: "smooth", block: "center" }), 50);
  }

  function move(i: number, d: -1 | 1) {
    edit((cur) => {
      const j = i + d;
      if (j < 0 || j >= cur.length) return cur;
      const next = [...cur];
      [next[i], next[j]] = [next[j], next[i]];
      return next;
    }, true);
  }

  /** Moves a heading together with everything under it (until the next heading of the same or a higher level). */
  function moveSection(i: number, d: -1 | 1) {
    edit((cur) => {
      const lvl = cur[i].level ?? 1;
      const end = (from: number) => {
        let k = from + 1;
        while (k < cur.length && !(cur[k].type === "heading" && (cur[k].level ?? 1) <= lvl)) k++;
        return k;
      };
      const e = end(i);
      if (d === 1) {
        if (e >= cur.length || cur[e].type !== "heading" || (cur[e].level ?? 1) !== lvl) return cur;
        const e2 = end(e);
        return [...cur.slice(0, i), ...cur.slice(e, e2), ...cur.slice(i, e), ...cur.slice(e2)];
      }
      let p = i - 1;
      while (p >= 0 && !(cur[p].type === "heading" && (cur[p].level ?? 1) <= lvl)) p--;
      if (p < 0 || (cur[p].level ?? 1) !== lvl) return cur;
      return [...cur.slice(0, p), ...cur.slice(i, e), ...cur.slice(p, i), ...cur.slice(e)];
    }, true);
  }

  function removeSection(i: number) {
    const b = blocks[i];
    const lvl = b.level ?? 1;
    let e = i + 1;
    while (e < blocks.length && !(blocks[e].type === "heading" && (blocks[e].level ?? 1) <= lvl)) e++;
    if (!confirm(tx("“{0}” başlığı ve altındaki {1} öğe silinsin mi?", b.text ?? "", e - i - 1))) return;
    edit((cur) => [...cur.slice(0, i), ...cur.slice(e)], true);
  }

  function applyPick(imgId: number | null) {
    if (!pick) return;
    if (pick.kind === "figure") update(pick.block, { image_id: imgId });
    else if (pick.kind === "row") {
      const p = pick;
      edit((cur) => cur.map((b) => (b.id !== p.block ? b : {
        ...b, rows: (b.rows as PartRow[]).map((r) => (r.id === p.row ? { ...r, image_id: imgId } : r)),
      })));
    } else setMetaDirty({ ...meta, [pick.field]: imgId });
    setPick(null);
  }

  // handlers for the memoized blocks: one stable object, refreshed every render, so typing in one block
  // re-renders only that block
  const act = useRef<Actions>(null as unknown as Actions);
  act.current = {
    update, edit, move, moveSection, removeSection, insert,
    toggleInsert: (at: number) => setInsertAt((cur) => (cur === at ? null : at)),
    pick: (p: Pick) => setPick(p),
    balloons: (blockId: string, imageId: number) => {
      const img = images.find((x) => x.id === imageId);
      if (img) setBalloonFor({ image: img, parts: sectionParts(latest.current.blocks, blockId)?.id ?? null });
    },
  };

  if (q.isError) return <Page><div className="card">{errText(q.error)}</div></Page>;
  if (!q.data || loaded !== docId || !info.data) return <Page><div className="muted">{tx("Yükleniyor…")}</div></Page>;
  const d = q.data;
  const imgById = new Map(images.map((i) => [i.id, i]));
  const thumb = (imgId: number | null | undefined, balloons = true, w = 1200) => {
    const img = imgId ? imgById.get(imgId) : undefined;
    if (!img) return null;
    return imageUrl(docId, img.id, balloons && img.balloon_count > 0, hash(JSON.stringify(img.balloons)) + labelKey, w);
  };

  const status = conflict ? tx("Çakışma") : saving ? tx("Kaydediliyor…") : dirty ? tx("Kaydedilmedi") : tx("Kaydedildi");

  return (
    <Page full>
      <div className="doc-top">
        <Link to={d.project_id ? `/p/${d.project_id}/documents` : "/documents"} className="btn small"><BookOpen size={14} /> {tx("Dokümanlar")}</Link>
        <input className="doc-title" value={meta.title ?? ""} disabled={!canEdit} placeholder={tx("Doküman başlığı")}
          onChange={(e) => setMetaDirty({ ...meta, title: e.target.value })} />
        <span className={`badge${conflict ? " err" : dirty ? " warn" : ""}`}>{status}</span>
        <span style={{ flex: 1 }} />
        {canEdit && <button className="btn small" disabled={!undoCount} onClick={undo} title={tx("Son ekleme, taşıma ya da silmeyi geri al (Ctrl+Z)")}><Undo2 size={14} /> {tx("Geri al")}</button>}
        {canEdit && d.project_id && <button className="btn small" onClick={() => setPanel("units")}><ListTree size={14} /> {tx("BOM'dan birim ekle")}</button>}
        <button className="btn small" onClick={() => setPanel("images")}><ImageIcon size={14} /> {tx("Görseller ({0})", images.length)}</button>
        <button className="btn small" onClick={() => setPanel("settings")}><Settings size={14} /> {tx("Ayarlar")}</button>
        <button className="btn primary small" disabled={exporting} onClick={exportDocx}><FileDown size={14} /> {exporting ? tx("Hazırlanıyor…") : tx("Word (.docx) indir")}</button>
      </div>
      {conflict && (
        <div className="card doc-conflict">
          {conflict}
          <div className="row" style={{ marginTop: 6 }}>
            <button className="btn small" onClick={async () => { const r = await q.refetch(); if (r.data) reset(r.data); }}>{tx("Son hâli yükle (benim değişikliklerim gider)")}</button>
            <button className="btn small danger" onClick={() => save(true)}>{tx("Benimkini kaydet (öbürünün üzerine yazar)")}</button>
          </div>
        </div>
      )}
      <div className="doc-layout">
        <nav className="doc-outline card">
          <div className="muted small">{tx("Başlıklar")} · {meta.profile} · {meta.cover || tx("kapaksız")}</div>
          {heads.map((h) => (
            <button key={h.id} type="button" className={`doc-ol l${h.level}`}
              onClick={() => document.getElementById(`blk-${h.id}`)?.scrollIntoView({ behavior: "smooth", block: "start" })}>
              <span className="doc-num">{h.number}</span> {h.text || <i className="muted">{tx("(boş)")}</i>}
              {h.letter && h.unit && <span className="badge doc-letter">{h.letter}</span>}
            </button>
          ))}
          {!heads.length && <div className="muted">{tx("Başlık yok")}</div>}
        </nav>
        <div className="doc-blocks">
          {canEdit && <Inserter open={insertAt === 0} onOpen={() => setInsertAt(insertAt === 0 ? null : 0)} onPick={(t) => insert(0, [blank(t)])} />}
          {blocks.map((b, i) => {
            const h = b.type === "heading" ? headInfo.get(b.id) : undefined;
            const rows = b.type === "parts" ? (b.rows as PartRow[]) ?? [] : [];
            return (
              <BlockView key={b.id} b={b} i={i} act={act} canEdit={canEdit} number={h?.number ?? ""} letter={h?.letter ?? ""}
                figNo={b.type === "figure" ? figs[b.id] ?? "" : ""}
                src={b.type === "figure" ? thumb(b.image_id) : null}
                canBalloon={b.type === "figure" && !!b.image_id && imgById.has(b.image_id)}
                rowLabels={rows.map((r) => labels[r.id] ?? "").join("|")}
                cellSrcs={rows.map((r) => thumb(r.image_id, false, 160) ?? "").join("|")}
                insertOpen={insertAt === i + 1} />
            );
          })}
        </div>
      </div>

      {panel === "settings" && (
        <DocSettings meta={meta} info={info.data} docId={docId} canEdit={canEdit} onChange={setMetaDirty} onClose={() => setPanel("")}
          onPickImage={(field) => setPick({ kind: "meta", field })} />
      )}
      {(panel === "images" || pick) && (
        <ImageLibrary docId={docId} images={images} kinds={info.data.kinds} canEdit={canEdit} onChange={setImages}
          onClose={() => { setPanel(panel === "images" ? "" : panel); setPick(null); }}
          onPick={pick ? applyPick : undefined} pickTitle={pick ? tx("Görsel seçin") : undefined}
          onBalloons={(img) => { setBalloonFor({ image: img, parts: null }); }} />
      )}
      {panel === "units" && (
        <UnitPicker docId={docId} onClose={() => setPanel("")} onAdd={(nb) => {
          const ek = blocks.findIndex((x) => x.type === "heading" && (x.level ?? 1) === 1 && x.numbered === false);
          insert(ek >= 0 ? ek : blocks.length, nb);
          setPanel("");
        }} />
      )}
      {balloonFor && (
        <BalloonEditor docId={docId} image={balloonFor.image} blocks={blocks} labels={labels} images={images} partsId={balloonFor.parts}
          onClose={() => setBalloonFor(null)}
          onSaved={(img) => setImages((cur) => cur.map((x) => (x.id === img.id ? img : x)))}
          onReorder={(pid, rows) => update(pid, { rows })} />
      )}
    </Page>
  );
}

type Actions = {
  update: (bid: string, patch: Partial<Block>) => void;
  edit: (fn: (b: Block[]) => Block[], record?: boolean) => void;
  move: (i: number, d: -1 | 1) => void;
  moveSection: (i: number, d: -1 | 1) => void;
  removeSection: (i: number) => void;
  insert: (at: number, nb: Block[]) => void;
  toggleInsert: (at: number) => void;
  pick: (p: Pick) => void;
  balloons: (blockId: string, imageId: number) => void;
};

type ViewProps = {
  b: Block; i: number; act: React.MutableRefObject<Actions>; canEdit: boolean; number: string; letter: string;
  figNo: string; src: string | null; canBalloon: boolean; rowLabels: string; cellSrcs: string; insertOpen: boolean;
};

const BlockView = memo(function BlockView({ b, i, act, canEdit, number, letter, figNo, src, canBalloon, rowLabels: rl,
  cellSrcs, insertOpen }: ViewProps) {
  const a = act.current;
  const update = (patch: Partial<Block>) => act.current.update(b.id, patch);
  const rows = b.type === "parts" ? (b.rows as PartRow[]) ?? [] : [];
  const labels = Object.fromEntries(rl.split("|").map((x, k) => [rows[k]?.id ?? "", x]));
  const cells = cellSrcs.split("|");
  const cellOf = (rowId: string) => cells[rows.findIndex((r) => r.id === rowId)] || null;
  return (
    <div id={`blk-${b.id}`} className={`doc-blk t-${b.type}${b.type === "heading" ? ` l${b.level}` : ""}`}>
      {canEdit && (
        <div className="doc-blk-tools">
          {b.type === "heading" ? (
            <>
              <button title={tx("Bölümü yukarı taşı")} onClick={() => a.moveSection(i, -1)}><ArrowUp size={13} /></button>
              <button title={tx("Bölümü aşağı taşı")} onClick={() => a.moveSection(i, 1)}><ArrowDown size={13} /></button>
              <button title={tx("Başlığı ve altını sil")} onClick={() => a.removeSection(i)}><Trash2 size={13} /></button>
            </>
          ) : (
            <>
              <button title={tx("Yukarı")} onClick={() => a.move(i, -1)}><ArrowUp size={13} /></button>
              <button title={tx("Aşağı")} onClick={() => a.move(i, 1)}><ArrowDown size={13} /></button>
              <button title={tx("Çoğalt")} onClick={() => a.insert(i + 1, [dup(b)])}><Copy size={13} /></button>
              <button title={tx("Sil (Ctrl+Z ile geri alınır)")} onClick={() => a.edit((cur) => cur.filter((x) => x.id !== b.id), true)}><Trash2 size={13} /></button>
            </>
          )}
        </div>
      )}
      {b.type === "heading" && (
        <div className="doc-h">
          <span className="doc-num">{number}</span>
          <input className={`doc-h-in l${b.level}`} value={b.text ?? ""} disabled={!canEdit} placeholder={tx("Başlık")}
            onChange={(e) => update({ text: e.target.value })} />
          {canEdit && (
            <>
              <select value={b.level} onChange={(e) => update({ level: Number(e.target.value), ...(Number(e.target.value) > 1 ? { unit: undefined } : {}) })}>
                <option value={1}>{tx("Ana başlık")}</option><option value={2}>{tx("Alt başlık")}</option><option value={3}>{tx("3. düzey")}</option>
              </select>
              <label className="row small" style={{ gap: 3 }} title={tx("Numarasız başlık (EKLER gibi)")}>
                <input type="checkbox" checked={b.numbered !== false} onChange={(e) => update({ numbered: e.target.checked })} /> {tx("No")}
              </label>
            </>
          )}
          {b.unit && <span className="badge" title={tx("Birim bölümü: ürün tablosu etiketleri bu harfle başlar")}>{tx("Birim {0}", letter)}</span>}
        </div>
      )}
      {(b.type === "text" || b.type === "box") && (
        <RichText value={b.html ?? ""} readOnly={!canEdit} boxed={b.type === "box"} onChange={(html) => update({ html })} />
      )}
      {b.type === "table" && <TableBlock b={b} canEdit={canEdit} onChange={update} />}
      {b.type === "parts" && (
        <PartsBlock b={b} canEdit={canEdit} labels={labels} thumb={cellOf} onChange={update}
          onPickImage={(row) => a.pick({ kind: "row", block: b.id, row })} />
      )}
      {b.type === "figure" && (
        <div className="doc-fig">
          {src ? <img src={src} alt="" loading="lazy" style={{ width: `${b.width ?? 80}%` }} />
            : <div className="doc-ph">{tx("Foto konulacak: {0}", b.caption ?? "")}</div>}
          <div className="row doc-fig-cap">
            <b>{tx("Şekil {0}", figNo)}</b> –
            <input value={b.caption ?? ""} disabled={!canEdit} placeholder={tx("Şekil açıklaması")} onChange={(e) => update({ caption: e.target.value })} />
          </div>
          {canEdit && (
            <div className="row">
              <button className="btn small" onClick={() => a.pick({ kind: "figure", block: b.id })}><ImageIcon size={13} /> {b.image_id ? tx("Görseli değiştir") : tx("Görsel seç")}</button>
              {canBalloon && (
                <button className="btn small" onClick={() => a.balloons(b.id, b.image_id as number)}><CircleDot size={13} /> {tx("Balonla")}</button>
              )}
              <label className="row small" style={{ gap: 4 }}>{tx("Genişlik")}
                <input type="range" min={20} max={100} step={5} value={b.width ?? 80} onChange={(e) => update({ width: Number(e.target.value) })} /> %{b.width ?? 80}
              </label>
            </div>
          )}
        </div>
      )}
      {AUTO.includes(b.type) && (
        <div className="doc-auto"><Wand2 size={14} /> {tx(AUTO_TITLES[b.type])} <span className="muted">— {b.type === "page_break" ? "" : tx("Word dosyasında otomatik oluşturulur")}</span></div>
      )}
      {canEdit && <Inserter open={insertOpen} onOpen={() => a.toggleInsert(i + 1)} onPick={(t) => a.insert(i + 1, [blank(t)])} />}
    </div>
  );
});

function dup(b: Block): Block {
  const c: Block = JSON.parse(JSON.stringify(b));
  c.id = newId();
  if (c.type === "parts") c.rows = (c.rows as PartRow[]).map((r) => ({ ...r, id: newId() }));
  return c;
}

function Inserter({ open, onOpen, onPick }: { open: boolean; onOpen: () => void; onPick: (t: BlockType) => void }) {
  return (
    <div className={`doc-ins${open ? " open" : ""}`}>
      <button type="button" className="doc-ins-btn" title={tx("Buraya ekle")} onClick={onOpen}><Plus size={13} /></button>
      {open && (
        <div className="doc-ins-menu">
          {INSERT.map((x) => <button key={x.type} type="button" className="btn small" onClick={() => onPick(x.type)}><x.icon size={13} /> {tx(x.label)}</button>)}
          {AUTO.map((t) => <button key={t} type="button" className="btn small" onClick={() => onPick(t)}><Wand2 size={13} /> {tx(AUTO_TITLES[t])}</button>)}
        </div>
      )}
    </div>
  );
}

function TableBlock({ b, canEdit, onChange }: { b: Block; canEdit: boolean; onChange: (p: Partial<Block>) => void }) {
  const rows = (b.rows as string[][]) ?? [[""]];
  const ncol = Math.max(...rows.map((r) => r.length), 1);
  const hr = b.header_rows ?? 1;
  const set = (ri: number, ci: number, v: string) => onChange({ rows: rows.map((r, i) => (i !== ri ? r : r.map((c, j) => (j === ci ? v : c)))) });
  return (
    <div className="doc-table">
      <input className="doc-table-title" value={b.title ?? ""} disabled={!canEdit} placeholder={tx("Tablo başlığı (isteğe bağlı, üstte birleşik satır)")}
        onChange={(e) => onChange({ title: e.target.value })} />
      <div className="bx-scroll">
        <table className="doc-grid">
          <tbody>
            {rows.map((r, ri) => (
              <tr key={ri} className={ri < hr ? "head" : ""}>
                {Array.from({ length: ncol }, (_, ci) => (
                  <td key={ci}>
                    <textarea rows={1} value={r[ci] ?? ""} disabled={!canEdit} onChange={(e) => set(ri, ci, e.target.value)} />
                  </td>
                ))}
                {canEdit && (
                  <td className="doc-row-tools">
                    <button title={tx("Satırı sil")} disabled={rows.length < 2} onClick={() => onChange({ rows: rows.filter((_, i) => i !== ri) })}><Trash2 size={12} /></button>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {canEdit && (
        <div className="row">
          <button className="btn small" onClick={() => onChange({ rows: [...rows, Array(ncol).fill("")] })}><Plus size={12} /> {tx("Satır")}</button>
          <button className="btn small" disabled={ncol >= 20} onClick={() => onChange({ rows: rows.map((r) => [...r, ""]) })}><Plus size={12} /> {tx("Sütun")}</button>
          <button className="btn small" disabled={ncol < 2} onClick={() => onChange({ rows: rows.map((r) => r.slice(0, ncol - 1)) })}><Trash2 size={12} /> {tx("Son sütun")}</button>
          <label className="row small" style={{ gap: 4 }}>{tx("Başlık satırı")}
            <select value={hr} onChange={(e) => onChange({ header_rows: Number(e.target.value) })}>
              {[0, 1, 2].map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
          </label>
        </div>
      )}
    </div>
  );
}

function PartsBlock({ b, canEdit, labels, thumb, onChange, onPickImage }: {
  b: Block; canEdit: boolean; labels: Record<string, string>; thumb: (rowId: string) => string | null;
  onChange: (p: Partial<Block>) => void; onPickImage: (row: string) => void;
}) {
  const rows = (b.rows as PartRow[]) ?? [];
  const set = (id: string, patch: Partial<PartRow>) => onChange({ rows: rows.map((r) => (r.id === id ? { ...r, ...patch } : r)) });
  const move = (i: number, d: number) => {
    const j = i + d;
    if (j < 0 || j >= rows.length) return;
    const next = [...rows];
    [next[i], next[j]] = [next[j], next[i]];
    onChange({ rows: next });
  };
  return (
    <div className="doc-table">
      <input className="doc-table-title" value={b.title ?? ""} disabled={!canEdit} placeholder={tx("Tablo başlığı")} onChange={(e) => onChange({ title: e.target.value })} />
      <div className="bx-scroll">
        <table className="doc-grid doc-parts">
          <thead><tr>{PARTS_COLUMNS.map((c) => <th key={c}>{tx(c)}</th>)}{canEdit && <th />}</tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={r.id}>
                <td className="doc-label">{labels[r.id]}</td>
                <td><input value={r.part_no} disabled={!canEdit} placeholder="-" onChange={(e) => set(r.id, { part_no: e.target.value })} /></td>
                <td><textarea rows={1} value={r.name} disabled={!canEdit} onChange={(e) => set(r.id, { name: e.target.value })} /></td>
                <td><input value={r.qty} disabled={!canEdit} onChange={(e) => set(r.id, { qty: e.target.value })} style={{ width: 60 }} /></td>
                <td><input value={r.torque} disabled={!canEdit} placeholder="-" onChange={(e) => set(r.id, { torque: e.target.value })} style={{ width: 70 }} /></td>
                <td className="doc-cellimg">
                  <button type="button" disabled={!canEdit} onClick={() => onPickImage(r.id)} title={tx("Görsel seç")}>
                    {thumb(r.id) ? <img src={thumb(r.id) as string} alt="" loading="lazy" /> : <ImageIcon size={16} className="muted" />}
                  </button>
                </td>
                {canEdit && (
                  <td className="doc-row-tools">
                    <button title={tx("Yukarı")} onClick={() => move(i, -1)}><ArrowUp size={12} /></button>
                    <button title={tx("Aşağı")} onClick={() => move(i, 1)}><ArrowDown size={12} /></button>
                    <button title={tx("Satırı sil")} onClick={() => onChange({ rows: rows.filter((x) => x.id !== r.id) })}><Trash2 size={12} /></button>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {canEdit && (
        <button className="btn small" onClick={() => onChange({ rows: [...rows, { id: newId(), part_no: "", name: "", qty: "1", torque: "", image_id: null }] })}>
          <Plus size={12} /> {tx("Satır")}
        </button>
      )}
    </div>
  );
}

function UnitPicker({ docId, onClose, onAdd }: { docId: number; onClose: () => void; onAdd: (b: Block[]) => void }) {
  const toast = useToast();
  const units = useQuery({ queryKey: ["document", docId, "units"], queryFn: () => api.get<UnitInfo[]>(`/documents/${docId}/units`) });
  const [sel, setSel] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState("");
  async function add() {
    setBusy(true);
    try {
      const out: Block[] = [];
      const ordered = (units.data ?? []).map((u) => u.part_no).filter((p) => sel.includes(p));   // BOM order
      for (const pno of ordered) out.push(...(await api.post<{ blocks: Block[] }>(`/documents/${docId}/units`, { part_no: pno })).blocks);
      onAdd(out);
      toast(tx("{0} birim bölümü eklendi.", sel.length));
    } catch (e) {
      toast(errText(e), true);
    } finally {
      setBusy(false);
    }
  }
  const f = filter.trim().toLocaleLowerCase("tr");
  const list = (units.data ?? []).filter((u) => !f || `${u.part_no} ${u.name}`.toLocaleLowerCase("tr").includes(f));
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal" role="dialog" aria-label={tx("BOM'dan birim ekle")} onClick={(e) => e.stopPropagation()} style={{ width: 640 }}>
        <div className="row"><b>{tx("BOM'dan birim ekle")}</b><span style={{ flex: 1 }} /><button className="btn small" onClick={onClose}>✕</button></div>
        <p className="muted small">{tx("Seçilen her montaj için standart birim bölümü (alet listesi, ürün tablosu, yeri, emniyet, birleştirme, kontroller) EKLER'in önüne eklenir. Ürün tablosu montajın doğrudan alt parçalarından doldurulur; aynı bağlantı elemanları birleştirilir.")}</p>
        <input placeholder={tx("Ara")} value={filter} onChange={(e) => setFilter(e.target.value)} style={{ width: "100%" }} />
        {units.isPending && <div className="muted">{tx("Yükleniyor…")}</div>}
        {units.isError && <div className="bx-error">{errText(units.error)}</div>}
        <div className="doc-units">
          {list.map((u) => (
            <label key={u.part_no} className="row" style={{ paddingLeft: 6 + 14 * Math.max(u.depth - 1, 0) }}>
              <input type="checkbox" checked={sel.includes(u.part_no)}
                onChange={(e) => setSel((s) => (e.target.checked ? [...s, u.part_no] : s.filter((x) => x !== u.part_no)))} />
              <b>{u.part_no}</b> <span>{u.name}</span>
              <span className="muted small">{tx("{0} kalem", u.children)}</span>
              {u.in_document && <span className="badge">{tx("dokümanda var")}</span>}
            </label>
          ))}
        </div>
        <div className="row" style={{ justifyContent: "flex-end", marginTop: 8 }}>
          <span className="muted">{tx("{0} seçili", sel.length)}</span>
          <button className="btn primary" disabled={!sel.length || busy} onClick={add}>{busy ? tx("Ekleniyor…") : tx("Ekle")}</button>
        </div>
      </div>
    </div>
  );
}
