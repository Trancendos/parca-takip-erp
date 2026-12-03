// Pictures of a document: upload several at once (with the GorselAktar manifest.tsv if there is one), see them
// grouped by kind and part number, fix the part number/kind, and pick one for a figure, a table row or the cover.
import { useMemo, useRef, useState } from "react";
import { CircleDot, ImagePlus, Trash2, X } from "lucide-react";
import { api, upload } from "../../api/client";
import { tx } from "../../api/i18n";
import { errText, useToast } from "../Toast";
import { DocImage, KIND_ORDER } from "./model";

/** Picture URL; `w` asks for a smaller copy (longest side), `balloons` draws the balloons on it. */
export function imageUrl(docId: number, id: number, balloons = false, bust = "", w?: number): string {
  const q = [balloons ? `balloons=1&v=${bust}` : "", w ? `w=${w}` : ""].filter(Boolean).join("&");
  return `/api/documents/${docId}/images/${id}/file${q ? `?${q}` : ""}`;
}

export default function ImageLibrary({ docId, images, kinds, canEdit, onChange, onClose, onPick, onBalloons, pickTitle }: {
  docId: number; images: DocImage[]; kinds: Record<string, string>; canEdit: boolean;
  onChange: (images: DocImage[]) => void; onClose: () => void; onPick?: (id: number | null) => void;
  onBalloons?: (img: DocImage) => void; pickTitle?: string;
}) {
  const toast = useToast();
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const [filter, setFilter] = useState("");
  const [kind, setKind] = useState("");
  const [hover, setHover] = useState(false);

  async function send(list: FileList | File[] | null) {
    if (!list || !Array.from(list).length) return;
    const fd = new FormData();
    Array.from(list).forEach((f) => fd.append("files", f, f.name));
    setBusy(0);
    try {
      const added = await upload<DocImage[]>(`/documents/${docId}/images`, fd, (p) => setBusy(p));
      onChange([...images, ...added]);
      const named = added.filter((a) => a.part_no).length;
      toast(tx("{0} görsel yüklendi, {1} tanesi parça numarasıyla eşleşti.", added.length, named));
    } catch (e) {
      toast(errText(e), true);
    } finally {
      setBusy(null);
    }
  }

  async function patch(img: DocImage, body: Partial<DocImage>) {
    try {
      const out = await api.put<DocImage>(`/documents/${docId}/images/${img.id}`, body);
      onChange(images.map((i) => (i.id === img.id ? out : i)));
    } catch (e) {
      toast(errText(e), true);
    }
  }

  async function remove(img: DocImage) {
    if (!confirm(tx("“{0}” silinsin mi? Kullanıldığı şekiller boş kalır.", img.filename))) return;
    try {
      await api.del(`/documents/${docId}/images/${img.id}`);
      onChange(images.filter((i) => i.id !== img.id));
    } catch (e) {
      toast(errText(e), true);
    }
  }

  const shown = useMemo(() => {
    const f = filter.trim().toLocaleLowerCase("tr");
    return images
      .filter((i) => (!kind || i.kind === kind) && (!f || `${i.filename} ${i.part_no} ${i.caption}`.toLocaleLowerCase("tr").includes(f)))
      .sort((a, b) => KIND_ORDER.indexOf(a.kind) - KIND_ORDER.indexOf(b.kind) || a.part_no.localeCompare(b.part_no)
        || a.filename.localeCompare(b.filename));
  }, [images, filter, kind]);

  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal doc-lib" role="dialog" aria-label={tx("Görseller")} onClick={(e) => e.stopPropagation()}>
        <div className="row">
          <b>{pickTitle ?? tx("Görseller")}</b>
          <span className="muted">{tx("{0} görsel", images.length)}</span>
          <span style={{ flex: 1 }} />
          {onPick && <button className="btn small" onClick={() => onPick(null)}>{tx("Görseli kaldır")}</button>}
          <button className="btn small" onClick={onClose} title={tx("Kapat")}><X size={14} /></button>
        </div>
        {canEdit && (
          <div className={`doc-drop${hover ? " hover" : ""}`} role="button" tabIndex={0}
            onClick={() => input.current?.click()}
            onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && input.current?.click()}
            onDragOver={(e) => { e.preventDefault(); setHover(true); }} onDragLeave={() => setHover(false)}
            onDrop={(e) => { e.preventDefault(); setHover(false); send(e.dataTransfer.files); }}>
            <ImagePlus size={20} />
            <span>{busy !== null ? tx("Yükleniyor… %{0}", busy) : tx("Görselleri sürükleyin ya da tıklayın. Makro çıktısıysa manifest.tsv dosyasını da ekleyin; parça numarası ve türü oradan okunur.")}</span>
            <input ref={input} type="file" multiple hidden accept="image/png,image/jpeg,image/webp,image/bmp,image/gif,image/tiff,.tsv"
              onChange={(e) => { send(e.target.files); e.target.value = ""; }} />
          </div>
        )}
        <div className="row" style={{ margin: "8px 0" }}>
          <input placeholder={tx("Ara: dosya, parça no, açıklama")} value={filter} onChange={(e) => setFilter(e.target.value)} style={{ flex: 1, minWidth: 160 }} />
          <select value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">{tx("Tüm türler")}</option>
            {Object.entries(kinds).map(([k, v]) => <option key={k} value={k}>{tx(v)}</option>)}
          </select>
        </div>
        {!shown.length && <div className="muted">{tx("Görsel yok.")}</div>}
        <div className="doc-lib-grid">
          {shown.map((img) => (
            <div key={img.id} className={`doc-lib-item${onPick ? " pick" : ""}`}>
              <button type="button" className="doc-lib-thumb" onClick={() => onPick?.(img.id)} title={onPick ? tx("Bu görseli seç") : img.filename}>
                <img src={imageUrl(docId, img.id, false, "", 320)} alt={img.filename} loading="lazy" />
                {img.balloon_count > 0 && <span className="badge doc-lib-bal">{tx("{0} balon", img.balloon_count)}</span>}
              </button>
              <div className="doc-lib-name" title={img.filename}>{img.filename}</div>
              <input value={img.part_no} placeholder={tx("Parça no")} disabled={!canEdit}
                onChange={(e) => onChange(images.map((i) => (i.id === img.id ? { ...i, part_no: e.target.value } : i)))}
                onBlur={(e) => patch(img, { part_no: e.target.value })} />
              <div className="row" style={{ gap: 4 }}>
                <select value={img.kind} disabled={!canEdit} onChange={(e) => patch(img, { kind: e.target.value })} style={{ flex: 1 }}>
                  {Object.entries(kinds).map(([k, v]) => <option key={k} value={k}>{tx(v)}</option>)}
                </select>
                {canEdit && onBalloons && (
                  <button className="btn small" title={tx("Balonla")} onClick={() => onBalloons(img)}><CircleDot size={13} /></button>
                )}
                {canEdit && <button className="btn small" title={tx("Sil")} onClick={() => remove(img)}><Trash2 size={13} /></button>}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
