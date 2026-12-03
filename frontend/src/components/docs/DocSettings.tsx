// Document settings: cover values and signers, page format, cover design, numbering, header/footer, revisions.
import { useState } from "react";
import { Plus, Trash2, X } from "lucide-react";
import { tx } from "../../api/i18n";
import { imageUrl } from "./ImageLibrary";
import { Meta, Revision } from "./model";

type MetaInfo = { profiles: string[]; covers: { name: string; description: string }[] };

const FIELDS: [keyof Meta, string][] = [
  ["title", "Başlık"], ["subtitle", "Alt başlık"], ["project", "Proje"], ["customer", "Müşteri"],
  ["company", "Firma"], ["doc_no", "Doküman No"], ["revision", "Revizyon"], ["date", "Tarih"],
];
const SIGNERS: [string, string][] = [["prepared", "Hazırlayan"], ["checked", "Kontrol Eden"], ["approved", "Onaylayan"]];

export default function DocSettings({ meta, info, docId, canEdit, onChange, onClose, onPickImage }: {
  meta: Meta; info: MetaInfo; docId: number; canEdit: boolean; onChange: (m: Meta) => void; onClose: () => void;
  onPickImage: (field: "logo_image_id" | "cover_image_id") => void;
}) {
  const [tab, setTab] = useState<"cover" | "format" | "rev">("cover");
  const set = (k: string, v: unknown) => onChange({ ...meta, [k]: v });
  const str = (k: string) => String(meta[k] ?? "");
  const revs: Revision[] = meta.revisions ?? [];
  const setRev = (i: number, k: keyof Revision, v: string) => set("revisions", revs.map((r, j) => (j === i ? { ...r, [k]: v } : r)));

  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal doc-settings" role="dialog" aria-label={tx("Doküman ayarları")} onClick={(e) => e.stopPropagation()}>
        <div className="row"><b>{tx("Doküman ayarları")}</b><span style={{ flex: 1 }} />
          <button className="btn small" onClick={onClose} title={tx("Kapat")}><X size={14} /></button></div>
        <div className="tabs">
          <button className={tab === "cover" ? "active" : ""} onClick={() => setTab("cover")}>{tx("Kapak ve onay")}</button>
          <button className={tab === "format" ? "active" : ""} onClick={() => setTab("format")}>{tx("Biçim")}</button>
          <button className={tab === "rev" ? "active" : ""} onClick={() => setTab("rev")}>{tx("Revizyonlar")}</button>
        </div>
        <fieldset disabled={!canEdit} className="doc-fs">
          {tab === "cover" && (
            <>
              <div className="doc-grid2">
                {FIELDS.map(([k, label]) => (
                  <label key={k}>{tx(label)}<input value={str(k as string)} onChange={(e) => set(k as string, e.target.value)} /></label>
                ))}
              </div>
              <table className="simple doc-sign">
                <thead><tr><th /><th>{tx("Ad Soyad")}</th><th>{tx("Unvan")}</th><th>{tx("Tarih")}</th></tr></thead>
                <tbody>
                  {SIGNERS.map(([k, label]) => (
                    <tr key={k}>
                      <th>{tx(label)}</th>
                      <td><input value={str(`${k}_by`)} onChange={(e) => set(`${k}_by`, e.target.value)} /></td>
                      <td><input value={str(`${k}_title`)} onChange={(e) => set(`${k}_title`, e.target.value)} /></td>
                      <td><input value={str(`${k}_date`)} onChange={(e) => set(`${k}_date`, e.target.value)} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <label className="doc-block">{tx("Kapak notu")}<input value={str("notes")} onChange={(e) => set("notes", e.target.value)} /></label>
              <div className="row" style={{ marginTop: 8 }}>
                {(["logo_image_id", "cover_image_id"] as const).map((k) => (
                  <div key={k} className="doc-pickimg">
                    <span className="muted">{k === "logo_image_id" ? tx("Logo") : tx("Kapak görseli")}</span>
                    {meta[k] ? <img src={imageUrl(docId, meta[k] as number, false, "", 320)} alt="" /> : <span className="muted">—</span>}
                    <button type="button" className="btn small" onClick={() => onPickImage(k)}>{tx("Seç")}</button>
                  </div>
                ))}
              </div>
            </>
          )}
          {tab === "format" && (
            <div className="doc-grid2">
              <label>{tx("Sayfa biçimi")}
                <select value={str("profile")} onChange={(e) => set("profile", e.target.value)}>
                  {info.profiles.map((p) => <option key={p} value={p}>{tx(p)}</option>)}
                </select>
              </label>
              <label>{tx("Kapak tasarımı")}
                <select value={str("cover")} onChange={(e) => set("cover", e.target.value)}>
                  <option value="">{tx("Kapak yok")}</option>
                  {info.covers.map((c) => <option key={c.name} value={c.name}>{tx(c.name)}</option>)}
                </select>
                <span className="muted small">{tx(info.covers.find((c) => c.name === meta.cover)?.description ?? "")}</span>
              </label>
              <label>{tx("Vurgu rengi (kapak)")}
                <input type="color" value={str("accent") || "#1f3864"} onChange={(e) => set("accent", e.target.value)} />
              </label>
              <label>{tx("Bölüm numarası başlangıcı")}
                <select value={String(meta.number_start ?? 1)} onChange={(e) => set("number_start", Number(e.target.value))}>
                  <option value="0">0 ({tx("0. GENEL, 1. birim …")})</option>
                  <option value="1">1</option>
                </select>
              </label>
              <label className="row" style={{ gap: 6 }}>
                <input type="checkbox" checked={!!meta.chapter_new_page} onChange={(e) => set("chapter_new_page", e.target.checked)} />
                {tx("Her ana bölüm yeni sayfada başlasın")}
              </label>
              <span />
              <label>{tx("Üst bilgi (boşsa biçimdeki kullanılır)")}
                <input value={str("header_text")} placeholder="{title}||Doküman No: {doc_no}   Rev.: {rev}" onChange={(e) => set("header_text", e.target.value)} />
              </label>
              <label>{tx("Alt bilgi (boşsa biçimdeki kullanılır)")}
                <input value={str("footer_text")} placeholder="|Sayfa {page} / {pages}|" onChange={(e) => set("footer_text", e.target.value)} />
              </label>
              <p className="muted small" style={{ gridColumn: "1 / -1" }}>
                {tx("“|” sol | orta | sağ bölümleri ayırır. Kullanılabilen alanlar: {title} {doc_no} {rev} {date} {project} {company} {page} {pages}")}
              </p>
            </div>
          )}
          {tab === "rev" && (
            <>
              <table className="simple doc-revs">
                <thead><tr><th>{tx("Rev.")}</th><th>{tx("Tarih")}</th><th>{tx("Açıklama")}</th><th>{tx("Hazırlayan")}</th><th /></tr></thead>
                <tbody>
                  {revs.map((r, i) => (
                    <tr key={i}>
                      <td><input value={r.rev} onChange={(e) => setRev(i, "rev", e.target.value)} style={{ width: 50 }} /></td>
                      <td><input value={r.date} onChange={(e) => setRev(i, "date", e.target.value)} style={{ width: 100 }} /></td>
                      <td><input value={r.desc} onChange={(e) => setRev(i, "desc", e.target.value)} /></td>
                      <td><input value={r.by} onChange={(e) => setRev(i, "by", e.target.value)} /></td>
                      <td><button className="btn small" title={tx("Sil")} onClick={() => set("revisions", revs.filter((_, j) => j !== i))}><Trash2 size={13} /></button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <button className="btn small" onClick={() => {
                const next = String((parseInt(revs[revs.length - 1]?.rev ?? "-1", 10) || 0) + (revs.length ? 1 : 0)).padStart(2, "0");
                onChange({ ...meta, revision: next, revisions: [...revs, { rev: next, date: new Date().toISOString().slice(0, 10), desc: "", by: "" }] });
              }}><Plus size={13} /> {tx("Yeni revizyon")}</button>
            </>
          )}
        </fieldset>
      </div>
    </div>
  );
}
