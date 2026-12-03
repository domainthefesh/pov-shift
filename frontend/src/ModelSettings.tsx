import { useEffect, useRef, useState, type FormEvent } from "react";
import { ExternalLink, X } from "lucide-react";
import { api, errorText, type Config } from "./api";

type Props = {
  config: Config;
  connected: boolean;
  checking: boolean;
  retry: () => void;
  close: () => void;
  applied: (config: Config) => void;
};

export function ModelSettings({ config, connected, checking, retry, close, applied }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [key, setKey] = useState("");
  const [vendorId, setVendorId] = useState(config.cloud_vendor ?? "qwen");
  const vendor = config.vendors[vendorId];
  const [model, setModel] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const managed = config.model_source === "adapter";
  const editable = connected && !checking && !managed && Boolean(vendor);

  useEffect(() => {
    const node = dialog.current!;
    const opener = document.activeElement;
    node.showModal();
    return () => {
      node.close();
      const target = opener instanceof HTMLButtonElement && opener.isConnected
        ? opener : document.querySelector<HTMLButtonElement>(".model-status");
      target?.focus({ preventScroll: true });
    };
  }, []);

  useEffect(() => {
    const id = config.cloud_vendor ?? "qwen";
    const models = config.vendors[id]?.models ?? [];
    setVendorId(id);
    setModel(config.provider && models.includes(config.provider) ? config.provider : models[0] ?? "");
    setKey("");
    setError("");
  }, [config]);

  function chooseVendor(id: string) {
    setVendorId(id);
    setModel(config.vendors[id].models[0]);
    setKey("");
    setError("");
  }

  async function update(clear: boolean) {
    setBusy(true);
    setError("");
    try {
      const next = await api<Config>("/config/model", clear ? "DELETE" : "PUT",
        clear ? undefined : { api_key: key.trim(), vendor: vendorId, model });
      applied(next);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (editable && !busy && key.trim()) void update(false);
  }

  return (
    <dialog ref={dialog} className="model-dialog" aria-labelledby="model-title"
      onCancel={(event) => { event.preventDefault(); if (!busy) close(); }}>
      <header className="model-head">
        <h2 id="model-title">模型设置</h2>
        <button type="button" aria-label="关闭模型设置" onClick={close} disabled={busy}><X size={19} /></button>
      </header>
      <form id="model-form" className="model-body" onSubmit={submit}>
        {checking ? <p role="status">正在读取本机配置…</p> : !connected ? (
          <p role="alert">无法连接本地工作室。请确认启动窗口仍在运行，然后重新连接。</p>
        ) : managed ? (
          <>
            <h3>{config.provider}</h3>
            <p>工作室正在使用团队适配器。左右肩整图编辑接收原图、投影底图和文字。第一人称与自定义机位接收原图、机位参考和文字。</p>
          </>
        ) : vendor && (
          <>
            <div className="model-field">
              <label htmlFor="image-vendor">服务商</label>
              <select id="image-vendor" value={vendorId} disabled={busy} onChange={(e) => chooseVendor(e.target.value)}>
                {Object.entries(config.vendors).map(([id, item]) => <option key={id} value={id}>{item.name}</option>)}
              </select>
            </div>
            <div className="model-field">
              <label htmlFor="image-model">图像模型</label>
              <select id="image-model" value={model} disabled={busy} onChange={(e) => setModel(e.target.value)}>
                {vendor.models.map((id) => <option key={id} value={id}>{id}</option>)}
              </select>
              {model === "wanx2.1-imageedit" && <p>万相 2.1 支持左右肩蒙版补图。万相 2.7 支持整图编辑与图文机位参考。</p>}
            </div>
            <div className="model-field">
              <div className="key-label">
                <label htmlFor="model-key">{vendor.key_label}</label>
                <a href={vendor.keys_url} target="_blank" rel="noreferrer">
                  获取密钥 <ExternalLink size={13} />
                </a>
              </div>
              <input id="model-key" type="password" autoComplete="off" spellCheck={false} maxLength={512}
                placeholder="粘贴所选服务商的密钥"
                value={key} disabled={busy} onChange={(e) => setKey(e.target.value)}
                aria-describedby="key-lifetime" required />
              <p id="key-lifetime">点击生成时，图片和文字将发往{vendor.name}。本次填写的密钥保存在本地服务内存中，退出服务后清除。</p>
            </div>
            {config.model_source === "environment" && <p>当前由环境变量启用 {config.provider}。应用配置后，本次运行将使用所选模型。</p>}
            {config.model_source === "session" && (
              <div className="session-info">
                <p>当前已启用 <strong>{config.provider}</strong></p>
                <button type="button" className="configure-link" disabled={busy} onClick={() => void update(true)}>清除本次密钥</button>
              </div>
            )}
          </>
        )}
      </form>
      <footer className="model-foot">
        {error && <p className="model-error" role="alert">{error}</p>}
        {editable ? <button type="submit" form="model-form" className="primary" disabled={busy || !key.trim()}>
          {busy ? "正在应用…" : "应用配置"}
        </button> : !checking && !connected ? (
          <button type="button" className="primary" onClick={retry}>重新连接</button>
        ) : <button type="button" className="secondary" onClick={close}>关闭</button>}
      </footer>
    </dialog>
  );
}
