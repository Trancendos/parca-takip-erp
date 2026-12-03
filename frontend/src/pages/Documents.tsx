// Dokümantasyon: the document list and "Yeni doküman" from a ready-made template (montaj dokümanı, bakım
// talimatı, test prosedürü ...). Inside a project the list shows that project's documents.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { BookOpen, Copy, FileDown, Plus, Trash2 } from "lucide-react";
import { api, download } from "../api/client";
import { useAuth } from "../api/auth";
import { tx } from "../api/i18n";
import { Page, PageHeader, useProject } from "../components/Layout";
import { errText, useToast } from "../components/Toast";

type Brief = { id: number; title: string; template: string; project_id: number | null; project_name: string;
  doc_no: string; revision: string; updated_at: string | null; updated_by: string };
type MetaInfo = { templates: { key: string; name: string; description: string; profile: string; cover: string }[] };
type ProjectBrief = { id: number; name: string };

export default function Documents() {
  const toast = useToast();
  const qc = useQueryClient();
  const nav = useNavigate();
  const { can } = useAuth();
  const { pid } = useProject();
  const canEdit = can("docs", "edit");
  const list = useQuery({ queryKey: ["documents", pid ?? 0], queryFn: () => api.get<Brief[]>(`/documents${pid ? `?project_id=${pid}` : ""}`) });
  const info = useQuery({ queryKey: ["documents", "meta"], queryFn: () => api.get<MetaInfo>("/documents/meta"), staleTime: Infinity });
  const projects = useQuery({ queryKey: ["projects", "docs"], queryFn: () => api.get<ProjectBrief[]>("/projects"), enabled: can("projects") });
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState("");
  const [template, setTemplate] = useState("montaj");
  const [project, setProject] = useState<string>("");
  const [filter, setFilter] = useState("");

  const create = useMutation({
    mutationFn: () => api.post<{ id: number }>("/documents", { title: title.trim(), template,
      project_id: pid ?? (project ? Number(project) : null) }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["documents"] }); nav(`/documents/${r.id}`); },
    onError: (e) => toast(errText(e), true),
  });
  const copy = useMutation({
    mutationFn: (id: number) => api.post<{ id: number }>(`/documents/${id}/copy`),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["documents"] }); toast(tx("Kopya oluşturuldu.")); },
    onError: (e) => toast(errText(e), true),
  });
  const del = useMutation({
    mutationFn: (id: number) => api.del(`/documents/${id}`),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["documents"] }); toast(tx("Doküman silindi.")); },
    onError: (e) => toast(errText(e), true),
  });

  const f = filter.trim().toLocaleLowerCase("tr");
  const rows = (list.data ?? []).filter((d) => !f || `${d.title} ${d.doc_no} ${d.project_name}`.toLocaleLowerCase("tr").includes(f));
  const tname = (k: string) => info.data?.templates.find((t) => t.key === k)?.name ?? k;

  return (
    <Page>
      <PageHeader icon={BookOpen} title={tx("Dokümantasyon")}
        sub={tx("Hazır formatlardan montaj dokümanı, bakım talimatı, test prosedürü yazın; balonlu görseller ekleyin ve Word (.docx) olarak indirin.")}>
        {canEdit && <button className="btn primary" onClick={() => setOpen(true)}><Plus size={16} /> {tx("Yeni doküman")}</button>}
      </PageHeader>
      <div className="row" style={{ marginBottom: 8 }}>
        <input placeholder={tx("Ara: başlık, doküman no, proje")} value={filter} onChange={(e) => setFilter(e.target.value)} style={{ minWidth: 260 }} />
      </div>
      <div className="card">
        {list.isPending && <div className="muted">{tx("Yükleniyor…")}</div>}
        {list.data && !rows.length && <div className="muted">{tx("Henüz doküman yok.")}</div>}
        {rows.length > 0 && (
          <div className="bx-scroll">
            <table className="simple">
              <thead><tr><th>{tx("Başlık")}</th><th>{tx("Doküman No")}</th><th>{tx("Rev.")}</th><th>{tx("Şablon")}</th>
                {!pid && <th>{tx("Proje")}</th>}<th>{tx("Son değişiklik")}</th><th /></tr></thead>
              <tbody>
                {rows.map((d) => (
                  <tr key={d.id}>
                    <td><Link to={`/documents/${d.id}`}><b>{d.title}</b></Link></td>
                    <td>{d.doc_no}</td><td>{d.revision}</td><td>{tx(tname(d.template))}</td>
                    {!pid && <td>{d.project_name || "—"}</td>}
                    <td className="muted">{d.updated_at ? new Date(d.updated_at).toLocaleString() : ""} {d.updated_by}</td>
                    <td className="row" style={{ gap: 4, flexWrap: "nowrap" }}>
                      <button className="btn small" title={tx("Word (.docx) indir")}
                        onClick={() => download(`/documents/${d.id}/docx`, `${d.doc_no || d.title}.docx`).catch((e) => toast(errText(e), true))}>
                        <FileDown size={14} /></button>
                      {canEdit && <button className="btn small" title={tx("Kopyala")} onClick={() => copy.mutate(d.id)}><Copy size={14} /></button>}
                      {canEdit && <button className="btn small" title={tx("Sil")}
                        onClick={() => confirm(tx("“{0}” ve görselleri silinsin mi? Geri alınamaz.", d.title)) && del.mutate(d.id)}><Trash2 size={14} /></button>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {open && (
        <div className="modal-back" onClick={() => setOpen(false)}>
          <div className="modal" role="dialog" aria-label={tx("Yeni doküman")} onClick={(e) => e.stopPropagation()} style={{ width: 720 }}>
            <h3 style={{ marginTop: 0 }}>{tx("Yeni doküman")}</h3>
            <div className="doc-templates">
              {(info.data?.templates ?? []).map((t) => (
                <button key={t.key} type="button" className={`doc-tpl${template === t.key ? " on" : ""}`} onClick={() => setTemplate(t.key)}>
                  <b>{tx(t.name)}</b>
                  <span className="muted small">{tx(t.description)}</span>
                  <span className="small">{tx(t.profile)} · {tx(t.cover)}</span>
                </button>
              ))}
            </div>
            <label className="doc-block">{tx("Başlık")}
              <input autoFocus value={title} maxLength={300} placeholder={tx("Örn. … SİSTEMİ MONTAJ DOKÜMANI")} onChange={(e) => setTitle(e.target.value)} />
            </label>
            {!pid && can("projects") && (
              <label className="doc-block">{tx("Proje (BOM'dan birim eklemek için)")}
                <select value={project} onChange={(e) => setProject(e.target.value)}>
                  <option value="">{tx("Proje yok")}</option>
                  {(projects.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
              </label>
            )}
            <div className="row" style={{ justifyContent: "flex-end", marginTop: 10 }}>
              <button className="btn" onClick={() => setOpen(false)}>{tx("Vazgeç")}</button>
              <button className="btn primary" disabled={!title.trim() || create.isPending} onClick={() => create.mutate()}>{tx("Oluştur")}</button>
            </div>
          </div>
        </div>
      )}
    </Page>
  );
}
