import { t } from "../i18n";
import React, { useEffect, useState } from "react";
import { Save } from "lucide-react";
import { resolveBackendUrl } from "../services/config";

type Identity = { display_name: string; address_as: string };

export function OwnerSettings({ base }: { base: string }) {
  const url = resolveBackendUrl(base, "/api/jkm/owner-identity");
  const [value, setValue] = useState<Identity>();
  const [storedValue, setStoredValue] = useState<Identity>();
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    void fetch(url, { cache: "no-store", signal: controller.signal }).then(async (r) => {
      if (!r.ok) throw new Error();
      const identity = await r.json();
      if (!controller.signal.aborted) { setValue(identity); setStoredValue(identity); }
    }).catch(() => {
      if (!controller.signal.aborted) setNotice("读取失败，请检查本地服务。");
    });
    return () => controller.abort();
  }, [url]);

  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (busy || !value) return;
    setBusy(true);
    setNotice("");
    try {
      const response = await fetch(url, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(value),
      });
      if (!response.ok) throw new Error();
      const stored: Identity = await response.json();
      setValue(stored);
      setStoredValue(stored);
      setNotice(stored.display_name || stored.address_as ? "下一轮对话起生效。" : "已清空共享信息。角色专属称呼和聊天记录仍保留。");
    } catch {
      setNotice("未保存，请检查输入和本地服务。");
    } finally {
      setBusy(false);
    }
  }

  const changed = value?.address_as !== storedValue?.address_as || value?.display_name !== storedValue?.display_name;
  return (
    <section className="panel-card bg-settings" aria-label={t("角色怎样称呼我")} data-writing={busy} data-unsaved={changed}>
      {value && <form onSubmit={save}>
        <fieldset disabled={busy}>
          <p>{t("所有角色共用这里的名字和称呼。想让某个角色用专属称呼，可以在「角色工坊 → 角色设定」里单独填写。专属称呼优先。")}</p>
          <label className="field-row">{t("名字或网名")}
            <input autoComplete="off" maxLength={32} value={value.display_name}
              onChange={(e) => setValue({ ...value, display_name: e.target.value })} />
          </label>
          <label className="field-row">{t("全局称呼")}
            <input autoComplete="off" maxLength={24} value={value.address_as}
              onChange={(e) => setValue({ ...value, address_as: e.target.value })} />
          </label>
          <footer className="form-commit">
            {notice && <p role="status">{t(notice)}</p>}
            <button className="primary-btn" type="submit" disabled={!changed}><Save size={15} />{t("保存称呼")}</button>
          </footer>
        </fieldset>
      </form>}
      {!value && notice && <p role="status">{t(notice)}</p>}
    </section>
  );
}
