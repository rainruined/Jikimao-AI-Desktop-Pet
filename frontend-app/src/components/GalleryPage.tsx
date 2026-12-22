import { useEffect, useState, type CSSProperties } from "react";
import { t } from "../i18n";
import { fetchGallery, RoleChanged } from "../services/api";
import { generatedImageUrl } from "../services/toolFeedback";
import type { GalleryImageItem } from "../types/pet";
import "./GalleryPage.css";

const limit = 60;
function safePictures(rows: unknown[], base: string) {
  return (rows.slice(0, limit) as GalleryImageItem[]).flatMap(img => {
    const url = generatedImageUrl(base, img?.url, img?.name);
    return url ? [{ name: img.name, url }] : [];
  });
}

export function GalleryPage({ base, roleId, refresh, onZoom }: { base: string; roleId?: string; refresh: number; onZoom: (url: string) => void }) {
  const [retry, setRetry] = useState(0);
  const [pictures, setPictures] = useState<{ name: string; url: string }[]>();
  const [issue, setIssue] = useState("");
  useEffect(() => {
    setPictures(undefined);
    setIssue("");
    if (roleId === "") return;
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 12000);
    let active = true;
    void fetchGallery(base, limit, roleId, controller.signal).then(rows => {
      if (active) setPictures(safePictures(rows, base));
    }).catch(error => {
      if (active) setIssue(error instanceof RoleChanged ? "当前角色已切换，请核对新角色的设置。" : "图库暂时无法读取。");
    }).finally(() => window.clearTimeout(timeout));
    return () => { active = false; window.clearTimeout(timeout); controller.abort(); };
  }, [base, roleId, refresh, retry]);

  if (issue) return <div className="gallery-empty" role="status" data-gallery-role={roleId}><p>{t(issue)}</p>
    <button type="button" className="ghost-btn" onClick={() => setRetry(n => n + 1)}>{t("重试")}</button></div>;
  if (!pictures) return <div className="gallery-wall" aria-hidden="true" data-gallery-role={roleId}>
    {[1, 1.5, .75, 1, 1.5].map((shape, i) => <i key={i} style={{ "--shape": shape } as CSSProperties}/>)}</div>;
  if (!pictures.length) return <div className="gallery-empty" role="status" data-gallery-role={roleId}><h2>{t("暂无图片")}</h2>
    <p>{t("聊天时可以让角色画图，画好的图片会保存在这里。")}</p></div>;
  return <div className="gallery-wall" data-gallery-role={roleId}>
    {pictures.map((img, i) => <button key={img.name} type="button" aria-label={t("放大第 {0} 张画", i + 1)} onClick={() => onZoom(img.url)}>
      <img src={img.url} alt="" onLoad={({ currentTarget: { naturalWidth, naturalHeight, parentElement } }) =>
        parentElement!.style.setProperty("--shape", (naturalWidth / naturalHeight || 1).toFixed(3))}/>
    </button>)}
  </div>;
}
