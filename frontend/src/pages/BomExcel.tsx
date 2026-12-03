// BOM → Excel: SolidWorks BOM files and/or project BOMs → one workbook with a fastener and a parts sheet per assembly.
// Backend: app/api/bomxl.py (preview + build), the file comes from GET /export/grid/{id}.
import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { FileSpreadsheet, FolderKanban, Trash2, Upload, X } from "lucide-react";
import { api, download, upload } from "../api/client";
import { useAuth } from "../api/auth";
import { tx } from "../api/i18n";
import { Page, PageHeader, useProject } from "../components/Layout";
import { errText, useToast } from "../components/Toast";

type Warn = { kind: string; name: string; detail: string };
type Preview = {
  file: string; root: string; short_root: string; parts: number; fastener_kinds: number; fastener_total: number;
  by_category: Record<string, { kinds: number; qty: number }>; by_temin: Record<string, number>; warnings: Warn[];
};
type PreviewOut = { boms: Preview[]; errors: { file: string; error: string }[]; file_name: string };
type ProjectBrief = { id: number; name: string; current_version_id?: number | null };

const EXTS = [".csv", ".txt", ".tsv", ".xlsx", ".xlsm"];
const CATS = ["Cıvata", "Pul", "Somun"];
const KIND_ORDER = ["no_temin", "no_washer", "maybe_fastener", "bad_row"];

function warnTitle(kind: string): string {
  return ({
    no_temin: tx("Temin şekli boş parçalar"),
    no_washer: tx("Pulu olmayan cıvata çapları"),
    maybe_fastener: tx("Bağlantı elemanı olabilir, hiçbir kalıba uymadı"),
    bad_row: tx("Okunamayan satırlar"),
  } as Record<string, string>)[kind] ?? kind;
}

const num = (n: number) => (Number.isInteger(n) ? String(n) : n.toFixed(2));

function form(files: File[], projectIds: number[], merge?: boolean): FormData {
  const fd = new FormData();
  files.forEach((f) => fd.append("files", f, f.name));
  fd.append("project_ids", projectIds.join(","));
  if (merge !== undefined) fd.append("merge", merge ? "true" : "false");
  return fd;
}

export default function BomExcel() {
  const toast = useToast();
  const { can } = useAuth();
  const { pid } = useProject();             // inside a project the project's approved BOM is added
  const inputRef = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [projectIds, setProjectIds] = useState<number[]>([]);
  const [merge, setMerge] = useState(() => localStorage.getItem("bomxl.merge") === "1");
  const [hover, setHover] = useState(false);
  const [pickProject, setPickProject] = useState("");

  useEffect(() => { if (pid) setProjectIds((ids) => (ids.includes(pid) ? ids : [...ids, pid])); }, [pid]);
  useEffect(() => { localStorage.setItem("bomxl.merge", merge ? "1" : "0"); }, [merge]);

  const projects = useQuery({
    queryKey: ["projects", "bomxl"], queryFn: () => api.get<ProjectBrief[]>("/projects"), enabled: can("projects"),
  });
  const withBom = (projects.data ?? []).filter((p) => p.current_version_id);
  const projectName = (id: number) => projects.data?.find((p) => p.id === id)?.name ?? `#${id}`;

  const preview = useMutation({
    mutationFn: () => upload<PreviewOut>("/bom-excel/preview", form(files, projectIds)),
    onError: (e) => toast(errText(e), true),
  });
  const { mutate: runPreview, reset: resetPreview } = preview;
  useEffect(() => {
    if (files.length || projectIds.length) runPreview();
    else resetPreview();
  }, [files, projectIds, runPreview, resetPreview]);

  const build = useMutation({
    mutationFn: async () => {
      const r = await upload<{ id: string; name: string }>("/bom-excel/build", form(files, projectIds, merge));
      await download(`/export/grid/${r.id}?name=${encodeURIComponent(r.name)}`, `${r.name}.xlsx`);
      return r.name;
    },
    onSuccess: (name) => toast(tx("{0}.xlsx oluşturuldu.", name)),
    onError: (e) => toast(errText(e), true),
  });

  function addFiles(list: FileList | File[] | null) {
    if (!list) return;
    const ok = Array.from(list).filter((f) => EXTS.some((x) => f.name.toLowerCase().endsWith(x)));
    const skipped = Array.from(list).length - ok.length;
    if (skipped) toast(tx("{0} dosya atlandı (yalnız .csv, .txt, .xlsx).", skipped), true);
    // the same file name again replaces the earlier one
    setFiles((cur) => [...cur.filter((c) => !ok.some((o) => o.name === c.name)), ...ok]);
  }

  const data = preview.data;
  const totals = useMemo(() => {
    const t = { parts: 0, fasteners: 0, warnings: 0 };
    data?.boms.forEach((b) => { t.parts += b.parts; t.fasteners += b.fastener_total; t.warnings += b.warnings.length; });
    return t;
  }, [data]);
  const sources = files.length + projectIds.length;
  const ready = !!data && data.boms.length > 0 && data.errors.length === 0 && !preview.isPending;

  return (
    <Page>
      <PageHeader icon={FileSpreadsheet} title={tx("BOM → Excel")}
        sub={tx("SolidWorks BOM'larından bağlantı elemanı ve parça listesi Excel'i oluşturur.")} />

      <div className={`card bx-drop${hover ? " hover" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setHover(true); }}
        onDragLeave={() => setHover(false)}
        onDrop={(e) => { e.preventDefault(); setHover(false); addFiles(e.dataTransfer.files); }}
        onClick={() => inputRef.current?.click()} role="button" tabIndex={0}
        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") inputRef.current?.click(); }}>
        <Upload size={28} />
        <div><b>{tx("BOM dosyalarını buraya sürükleyin")}</b></div>
        <div className="muted">{tx("ya da seçmek için tıklayın · .csv, .txt, .xlsx · birden fazla dosya olabilir")}</div>
        <input ref={inputRef} type="file" multiple accept={EXTS.join(",")} hidden
          onChange={(e) => { addFiles(e.target.files); e.target.value = ""; }} />
      </div>

      {can("projects") && (
        <div className="row bx-projects">
          <FolderKanban size={16} />
          <select value={pickProject} onChange={(e) => setPickProject(e.target.value)}>
            <option value="">{tx("Projenin onaylı BOM'unu ekle…")}</option>
            {withBom.filter((p) => !projectIds.includes(p.id)).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
          <button className="btn small" disabled={!pickProject}
            onClick={() => { setProjectIds((ids) => [...ids, Number(pickProject)]); setPickProject(""); }}>{tx("Ekle")}</button>
        </div>
      )}

      {sources > 0 && (
        <div className="card">
          <div className="row" style={{ justifyContent: "space-between", alignItems: "center" }}>
            <h3 style={{ margin: 0 }}>{tx("Önizleme")}</h3>
            <button className="btn small" onClick={() => { setFiles([]); setProjectIds([]); }}><X size={14} /> {tx("Temizle")}</button>
          </div>
          {preview.isPending && <div className="muted">{tx("Okunuyor…")}</div>}
          {data && data.errors.map((e) => (
            <div key={e.file} className="bx-error">{e.file}: {e.error}</div>
          ))}
          <div className="bx-scroll">
            <table className="simple bx-table">
              <thead>
                <tr>
                  <th>{tx("Kaynak")}</th><th>{tx("Kök montaj")}</th><th className="num">{tx("Parça kalemi")}</th>
                  <th className="num">{tx("Bağlantı el.")}</th>
                  {CATS.map((c) => <th key={c} className="num">{tx(c)}</th>)}
                  <th className="num">{tx("Uyarı")}</th><th />
                </tr>
              </thead>
              <tbody>
                {[...files.map((f) => ({ key: `f:${f.name}`, label: f.name, drop: () => setFiles((c) => c.filter((x) => x !== f)) })),
                  ...projectIds.map((id) => ({ key: `p:${id}`, label: `${tx("Proje")}: ${projectName(id)}`,
                    drop: () => setProjectIds((c) => c.filter((x) => x !== id)) }))].map((s, i) => {
                  const b = data && data.errors.length === 0 ? data.boms[i] : undefined;
                  return (
                    <tr key={s.key}>
                      <td>{s.label}</td>
                      <td>{b?.root ?? "—"}</td>
                      <td className="num">{b ? b.parts : "—"}</td>
                      <td className="num">{b ? `${b.fastener_kinds} / ${num(b.fastener_total)}` : "—"}</td>
                      {CATS.map((c) => <td key={c} className="num">{b?.by_category[c] ? `${b.by_category[c].kinds} / ${num(b.by_category[c].qty)}` : "—"}</td>)}
                      <td className={`num${b && b.warnings.length ? " bx-warn-count" : ""}`}>{b ? b.warnings.length : "—"}</td>
                      <td><button className="btn small" title={tx("Kaldır")} onClick={s.drop}><Trash2 size={14} /></button></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {data && data.boms.length > 0 && (
            <div className="muted" style={{ marginTop: 6 }}>
              {tx("Toplam: {0} parça kalemi, {1} adet bağlantı elemanı, {2} uyarı.", totals.parts, num(totals.fasteners), totals.warnings)}
            </div>
          )}
        </div>
      )}

      {data?.boms.some((b) => b.warnings.length) && (
        <div className="card">
          <h3 style={{ marginTop: 0 }}>{tx("Uyarılar")}</h3>
          {data.boms.filter((b) => b.warnings.length).map((b) => (
            <div key={b.root + b.file} className="bx-warn-bom">
              <div className="bx-warn-root">{b.root}</div>
              {KIND_ORDER.filter((k) => b.warnings.some((w) => w.kind === k)).map((k) => {
                const ws = b.warnings.filter((w) => w.kind === k);
                return (
                  <details key={k} className={`bx-warn bx-${k}`} open={ws.length <= 8}>
                    <summary>{warnTitle(k)} ({ws.length})</summary>
                    <ul>{ws.map((w, i) => <li key={i}>{w.name}{w.detail ? ` — ${w.detail}` : ""}</li>)}</ul>
                  </details>
                );
              })}
            </div>
          ))}
        </div>
      )}

      {sources > 0 && (
        <div className="row bx-actions">
          {(data?.boms.length ?? 0) > 1 && (
            <label className="row" style={{ gap: 6 }}>
              <input type="checkbox" checked={merge} onChange={(e) => setMerge(e.target.checked)} />
              {tx("Tüm BOM'lardaki bağlantı elemanlarını birleştir (ayrı “Toplam Bağlantı Elemanları” sayfası)")}
            </label>
          )}
          <span style={{ flex: 1 }} />
          {data?.file_name && <span className="muted">{data.file_name}</span>}
          <button className="btn primary" disabled={!ready || build.isPending} onClick={() => build.mutate()}>
            <FileSpreadsheet size={16} /> {build.isPending ? tx("Hazırlanıyor…") : tx("Excel Oluştur")}
          </button>
        </div>
      )}
    </Page>
  );
}
