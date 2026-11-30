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
  const [model, setModel] = useState(config.model_source === "session" ? config.provider! : "qwen-image-2.0");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const managed = config.model_source === "adapter" || config.model_source === "environment";
  const editable = connected && !checking && !managed;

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
    if (config.model_source === "session" && config.provider) setModel(config.provider);
  }, [config.model_source, config.provider]);

  async function update(clear: boolean) {
    setBusy(true);
    setError("");
    try {
      const next = await api<Config>("/config/model", clear ? "DELETE" : "PUT",
        clear ? undefined : { api_key: key.trim(), model });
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
            <p>{config.model_source === "adapter"
              ? "工作室正在使用团队适配器。生成时，适配器会收到原图、文字指令和选定的机位参考。"
              : "模型和密钥由启动工作室时的环境变量提供。修改环境变量后，请重新启动工作室。"}
            </p>
          </>
        ) : (
          <>
            <div className="model-intro">
              <h3>阿里云百炼</h3>
              <p>使用北京地域的 API Key 编辑图像。点击生成时，工作室会把图片和指令发给千问。</p>
            </div>
            <div className="model-field">
              <label htmlFor="image-model">图像模型</label>
              <select id="image-model" value={model} disabled={busy} onChange={(e) => setModel(e.target.value)}>
                <option value="qwen-image-2.0">qwen-image-2.0</option>
                <option value="qwen-image-2.0-pro">qwen-image-2.0-pro</option>
              </select>
            </div>
            <div className="model-field">
              <div className="key-label">
                <label htmlFor="model-key">百炼 API Key</label>
                <a href="https://help.aliyun.com/zh/model-studio/get-api-key" target="_blank" rel="noreferrer">
                  获取密钥 <ExternalLink size={13} />
                </a>
              </div>
              <input id="model-key" type="password" autoComplete="off" spellCheck={false} maxLength={512}
                placeholder={config.model_source === "session" ? "输入密钥以更新配置" : "粘贴北京地域的密钥"}
                value={key} disabled={busy} onChange={(e) => setKey(e.target.value)}
                aria-describedby="key-lifetime" required />
              <p id="key-lifetime">密钥保存在本地服务内存中。刷新网页可继续使用，退出工作室服务后会清除。</p>
            </div>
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
