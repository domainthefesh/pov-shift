import { useCallback, useEffect, useState } from "react";
import {
  Aperture,
  PanelsTopLeft,
  History as HistoryIcon,
  ScanLine,
  ChevronRight,
  Radio,
  X,
  CircleDot,
} from "lucide-react";
import {
  api,
  busy,
  errorText,
  img,
  localTime,
  pipelineLabels,
  pipelineOf,
  states,
  type Config,
  type Shot,
} from "./api";
import { Workspace } from "./Workspace";
import { Evaluation } from "./Evaluation";
import { ModelSettings } from "./ModelSettings";

type Page = "studio" | "history" | "review";
const pages = { studio: "镜头工作台", history: "镜头记录", review: "效果评估" };
function currentPage(): Page {
  const p = location.hash.slice(1);
  return p === "history" || p === "review" ? p : "studio";
}

export default function App() {
  const [page, setPage] = useState<Page>(currentPage);
  const [config, setConfig] = useState<Config>({
    presets: [],
    provider: null,
    model_source: null,
    cloud_vendor: null,
    vendors: {},
    max_mb: 16,
    depth_ready: false,
    legacy_mask: false,
  });
  const [shots, setShots] = useState<Shot[]>([]),
    [ready, setReady] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [checking, setChecking] = useState(true);
  const [notice, setNotice] = useState(""),
    [connection, setConnection] = useState(false);
  const [open, setOpen] = useState<{ shot: Shot | null; version: number }>({
    shot: null,
    version: 0,
  });
  const [reviewId, setReviewId] = useState("");
  const refresh = useCallback(async () => {
    const rows = await api<Shot[]>("/shots");
    setShots(rows);
    return rows;
  }, []);
  const sync = useCallback(async () => {
    setChecking(true);
    try {
      const [cfg] = await Promise.all([api<Config>("/config"), refresh()]);
      setConfig(cfg);
      setConnection(true);
      setReady(true);
    } catch (e) {
      setNotice(errorText(e));
      setConnection(false);
    } finally {
      setChecking(false);
    }
  }, [refresh]);
  useEffect(() => {
    void sync();
    const change = () => setPage(currentPage());
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, [sync]);
  function showSettings() {
    setSettingsOpen(true);
    if (!checking) void sync();
  }
  const running = shots.some(busy);
  useEffect(() => {
    if (!running) return;
    let off = false;
    let timer: number;
    const tick = async () => {
      try {
        const rows = await api<Shot[]>("/shots");
        if (!off) setShots(rows);
      } catch (e) {
        if (!off) setNotice(errorText(e));
      }
      if (!off) timer = window.setTimeout(tick, 850);
    };
    timer = window.setTimeout(tick, 500);
    return () => {
      off = true;
      clearTimeout(timer);
    };
  }, [running]);
  useEffect(() => {
    if (!notice) return;
    const t = setTimeout(() => setNotice(""), 7000);
    return () => clearTimeout(t);
  }, [notice]);
  const go = (next: Page) => {
    location.hash = next;
    setPage(next);
  };
  const resume = (shot: Shot) => {
    setOpen((o) => ({ shot, version: o.version + 1 }));
    go("studio");
  };
  const review = (id: string) => {
    setReviewId(id);
    go("review");
  };
  return (
    <div className="shell">
      <aside className="sidebar">
        <a className="brand" href="#studio" aria-label="POV Shift 首页">
          <span className="logomark">
            <Aperture size={29} />
          </span>
          <b>
            POV<span>Shift</span>
          </b>
        </a>
        <nav aria-label="主导航">
          {(
            [
              ["studio", PanelsTopLeft],
              ["history", HistoryIcon],
              ["review", ScanLine],
            ] as const
          ).map(([key, Icon]) => (
            <a
              key={key}
              href={"#" + key}
              className={page === key ? "nav current" : "nav"}
              aria-current={page === key ? "page" : undefined}
            >
              <Icon size={18} />
              <span>{pages[key]}</span>
            </a>
          ))}
        </nav>
        <div className="sidefoot">
          <CircleDot size={15} />
          <span>本地工作空间</span>
        </div>
      </aside>
      <main>
        <header className="top">
          <span>POV Shift</span>
          <ChevronRight size={14} />
          <strong>{pages[page]}</strong>
          <button
            className="model-status"
            onClick={showSettings}
            aria-haspopup="dialog"
            title="打开模型设置"
          >
            <Radio size={15} />
            {!connection
              ? "连接服务"
              : config.provider
                ? "模型已配置"
                : "模型待配置"}
          </button>
        </header>
        <section hidden={page !== "studio"}>
          <Workspace
            config={config}
            shots={shots}
            ready={ready}
            open={open}
            refresh={refresh}
            notify={setNotice}
            onReview={review}
            onConfigure={showSettings}
          />
        </section>
        {page === "history" && (
          <div className="content">
            <div className="heading">
              <div>
                <h1>镜头记录</h1>
                <p>查看已保存的方案和生成结果，继续上一次编辑。</p>
              </div>
              <button
                className="primary"
                onClick={() => {
                  setOpen((o) => ({ shot: null, version: o.version + 1 }));
                  go("studio");
                }}
              >
                新建镜头
              </button>
            </div>
            {shots.filter((s) => s.method === "guided").length === 0 ? (
              <div className="empty">
                <HistoryIcon />
                <h2>还没有镜头记录</h2>
                <p>在工作台保存方案或生成视角后，镜头会出现在这里。</p>
                <button onClick={() => go("studio")}>前往工作台</button>
              </div>
            ) : (
              <div className="library">
                {shots
                  .filter((s) => s.method === "guided")
                  .map((s) => (
                    <button
                      key={s.id}
                      className="shot-card"
                      onClick={() => resume(s)}
                    >
                      <img
                        src={img(s.result || s.source)}
                        alt={s.source_name}
                        loading="lazy"
                      />
                      <div>
                        <small>
                          {states[s.state]} · {localTime(s.created)}
                        </small>
                        <strong>{s.source_name}</strong>
                        <span>
                          {s.reference
                            ? "自定义机位"
                            : config.presets.find((p) => p.id === s.preset)
                                ?.name}
                          {" · " + pipelineLabels[pipelineOf(s)]}
                        </span>
                      </div>
                    </button>
                  ))}
              </div>
            )}
          </div>
        )}
        <section hidden={page !== "review"}>
          <Evaluation
            shots={shots}
            target={reviewId}
            config={config}
            refresh={refresh}
            notify={setNotice}
          />
        </section>
      </main>
      {settingsOpen && (
        <ModelSettings
          config={config}
          connected={connection}
          checking={checking}
          retry={sync}
          close={() => setSettingsOpen(false)}
          applied={(next) => {
            setConfig(next);
            setSettingsOpen(false);
            setNotice(next.provider ? "当前使用 " + next.provider : "已清除本次密钥");
          }}
        />
      )}
      {notice && (
        <div className="toast" role="status">
          <span>{notice}</span>
          <button aria-label="关闭通知" onClick={() => setNotice("")}>
            <X size={15} />
          </button>
        </div>
      )}
    </div>
  );
}
