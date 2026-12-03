import { useEffect, useRef, useState } from "react";
import {
  ArrowDownToLine,
  Import,
  ScanLine,
  Save,
  Crosshair,
} from "lucide-react";
import {
  api,
  busy,
  errorText,
  img,
  localTime,
  pipelineDescriptions,
  pipelineLabels,
  pipelineOf,
  states,
  upload,
  type Asset,
  type Camera,
  type Config,
  type Points,
  type Review,
  type Role,
  type Shot,
} from "./api";
import { FilePick } from "./Workspace";

function Lens({
  id,
  title,
  zoom,
  marks,
  anchor,
  onPoint,
}: {
  id: string;
  title: string;
  zoom: number;
  marks: Points[Role];
  anchor: "near" | "far";
  onPoint: (v: [number, number]) => void;
}) {
  const outer = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState([1, 1]),
    [natural, setNatural] = useState([1, 1]);
  useEffect(() => {
    const el = outer.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) =>
      setSize([e.contentRect.width, e.contentRect.height]),
    );
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const scale = Math.min(size[0] / natural[0], size[1] / natural[1]),
    w = natural[0] * scale,
    h = natural[1] * scale;
  const focus = marks?.[anchor] ?? [0.5, 0.5],
    bound = (v: number) => Math.max(0, Math.min(1 - 1 / zoom, v - 0.5 / zoom));
  const x = bound(focus[0]),
    y = bound(focus[1]);
  return (
    <div className="lens">
      <h3>{title}</h3>
      <div className="lens-bg" ref={outer}>
        <div
          className="lens-frame"
          style={{ width: w, height: h }}
          onClick={(e) => {
            const r = e.currentTarget.getBoundingClientRect();
            onPoint([
              Math.min(
                1,
                Math.max(0, x + (e.clientX - r.left) / r.width / zoom),
              ),
              Math.min(
                1,
                Math.max(0, y + (e.clientY - r.top) / r.height / zoom),
              ),
            ]);
          }}
        >
          <img
            src={img(id)}
            alt={title}
            onLoad={(e) =>
              setNatural([
                e.currentTarget.naturalWidth,
                e.currentTarget.naturalHeight,
              ])
            }
            style={{
              transform:
                "translate(" +
                -x * w * zoom +
                "px," +
                -y * h * zoom +
                "px) scale(" +
                zoom +
                ")",
            }}
          />
          {(["near", "far"] as const).map((k) => {
            const pt = marks?.[k];
            return (
              pt && (
                <i
                  key={k}
                  className={"mark " + k}
                  style={{
                    left: (pt[0] - x) * zoom * 100 + "%",
                    top: (pt[1] - y) * zoom * 100 + "%",
                  }}
                >
                  {k === "near" ? "近" : "远"}
                </i>
              )
            );
          })}
        </div>
      </div>
    </div>
  );
}

type Props = {
  shots: Shot[];
  target: string;
  config: Config;
  refresh: () => Promise<Shot[]>;
  notify: (m: string) => void;
};
export function Evaluation({ shots, target, config, refresh, notify }: Props) {
  const finished = shots.filter(
    (s) => s.method === "guided" && s.state === "succeeded",
  );
  const [selected, select] = useState(target),
    [importing, setImport] = useState(false),
    [files, setFiles] = useState<Partial<Record<Role, Asset>>>({});
  const [preset, setPreset] = useState<Camera>("right"),
    [working, setWork] = useState(false);
  const [anchor, setAnchor] = useState<"near" | "far">("near"),
    [zoom, setZoom] = useState(1);
  const shot = finished.find((s) => s.id === selected) ?? finished[0],
    baseline = shots.find(
      (s) => s.parent === shot?.id && s.method === "direct",
    );
  const pipeline = shot ? pipelineOf(shot) : "guided";
  const preferredVerdict = pipeline === "whole_frame"
    ? "整图编辑更符合"
    : pipeline === "geometry"
      ? "蒙版补图更符合"
      : "引导更符合";
  const methodLabel = pipelineLabels[pipeline];
  const [points, setPoints] = useState<Points>({}),
    [note, setNote] = useState(""),
    [verdict, setVerdict] = useState("待判断");
  useEffect(() => {
    if (target) select(target);
  }, [target]);
  useEffect(() => {
    setPoints(shot?.review?.points ?? {});
    setVerdict(shot?.review?.verdict ?? "待判断");
    setNote(shot?.review?.note ?? "");
    setZoom(1);
  }, [shot?.id]);
  async function run(action: () => Promise<void>) {
    setWork(true);
    try {
      await action();
    } catch (e) {
      notify(errorText(e));
    } finally {
      setWork(false);
    }
  }
  function report(): Review {
    return { baseline: baseline!.id, points, verdict, note };
  }
  async function save(download: boolean) {
    await api("/shots/" + shot.id + "/review", "PUT", report());
    await refresh();
    if (download) {
      const record = {
        version: 2,
        guided: shot.id,
        source: shot.source_name,
        preset: shot.preset,
        customReference: shot.reference,
        methods: [shot, baseline!].map((s) => ({
          method: s.method,
          pipeline: pipelineOf(s),
          projected: s.projected ?? null,
          mask: s.mask ?? null,
          provider: s.provider,
          prompt: s.prompt,
          seconds: s.elapsed,
          result: s.result,
        })),
        ...report(),
      };
      const url = URL.createObjectURL(
        new Blob([JSON.stringify(record, null, 2)], {
          type: "application/json",
        }),
      );
      const a = document.createElement("a");
      a.href = url;
      a.download = "pov-review-" + shot.id.slice(0, 8) + ".json";
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
    notify(download ? "评估记录已保存并导出。" : "评估记录已保存。");
  }
  return (
    <div className="content">
      <div className="heading">
        <div>
          <h1>效果评估</h1>
          <p>用同一张原图和同一目标机位，对照直接提示和工作台生成的结果。</p>
        </div>
        <button
          className="secondary"
          aria-expanded={importing}
          onClick={() => setImport(!importing)}
        >
          <Import size={16} />
          导入已有实验
        </button>
      </div>
      {importing && (
        <div className="panel import">
          <h2>导入已有实验</h2>
          <p>
            仅用于团队已有两份真实输出时。正常生成的镜头可以直接从下方记录创建对照。
          </p>
          <div className="import-list">
            {(["source", "direct", "guided"] as const).map((r, i) => (
              <div key={r}>
                <FilePick
                  small
                  label={["实验原图", "直接提示输出", "机位引导输出"][i]}
                  disabled={working}
                  onFile={(f) =>
                    void run(async () => {
                      const a = await upload(f);
                      setFiles((v) => ({ ...v, [r]: a }));
                    })
                  }
                />
                <small>{files[r]?.name ?? "尚未选择"}</small>
              </div>
            ))}
          </div>
          <label>
            目标机位{" "}
            <select
              value={preset}
              onChange={(e) => setPreset(e.target.value as Camera)}
            >
              {config.presets.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>{" "}
          <button
            className="primary"
            disabled={working || Object.keys(files).length !== 3}
            onClick={() =>
              void run(async () => {
                const s = await api<Shot>("/comparisons/import", "POST", {
                  source: files.source!.id,
                  direct: files.direct!.id,
                  guided: files.guided!.id,
                  preset,
                });
                await refresh();
                select(s.id);
                setImport(false);
                setFiles({});
              })
            }
          >
            建立对照
          </button>
        </div>
      )}
      <div className="methods">
        <div>
          <strong>直接提示</strong>
          <span>
            用简短文字描述目标机位，保留用户补充。自定义机位图同样提供给模型。
          </span>
        </div>
        <div>
          <strong>{methodLabel}</strong>
          <span>{pipelineDescriptions[pipeline]}</span>
        </div>
      </div>
      {!shot ? (
        <div className="empty">
          <ScanLine />
          <h2>还没有可评估的镜头</h2>
          <p>在工作台完成一次生成，或导入已有实验。</p>
          <a className="secondary" href="#studio">
            返回工作台
          </a>
        </div>
      ) : (
        <>
          <div className="review-bar">
            <label>
              选择镜头{" "}
              <select value={shot.id} onChange={(e) => select(e.target.value)}>
                {finished.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.source_name} · {localTime(s.created)} ·{" "}
                    {s.id.slice(0, 4)}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {!baseline?.result ? (
            <div className="panel baseline">
              <h2>补齐直接提示对照</h2>
              <p>
                {"已有" + methodLabel + "结果。用同一原图和说明生成直接提示结果。"}
              </p>
              {baseline && (
                <p>
                  {states[baseline.state]} {baseline.error}
                </p>
              )}
              <button
                className="primary"
                disabled={working || !config.provider || busy(baseline)}
                onClick={() =>
                  void run(async () => {
                    await api("/shots/" + shot.id + "/baseline", "POST");
                    await refresh();
                  })
                }
              >
                生成直接提示对照
              </button>
            </div>
          ) : (
            <>
              <div className="tools">
                <Crosshair size={16} />
                <label>
                  标记{" "}
                  <select
                    value={anchor}
                    onChange={(e) =>
                      setAnchor(e.target.value as "near" | "far")
                    }
                  >
                    <option value="near">前景</option>
                    <option value="far">背景</option>
                  </select>
                </label>
                <label>
                  同步放大{" "}
                  <select
                    value={zoom}
                    onChange={(e) => setZoom(+e.target.value)}
                  >
                    {[1, 2, 4].map((n) => (
                      <option key={n} value={n}>
                        {n}×
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <div className="triplet">
                {(["source", "direct", "guided"] as const).map((role, i) => (
                  <Lens
                    key={role}
                    id={[shot.source, baseline.result!, shot.result!][i]}
                    title={["原图", "直接提示", methodLabel][i]}
                    zoom={zoom}
                    anchor={anchor}
                    marks={points[role]}
                    onPoint={(v) =>
                      setPoints((p) => ({
                        ...p,
                        [role]: { ...p[role], [anchor]: v },
                      }))
                    }
                  />
                ))}
              </div>
              <p className="hint">
                在三张图中分别点击同一前景或背景。放大时以各自的标记为中心。
              </p>
              <div className="panel assessment">
                <label>
                  观察结论{" "}
                  <select
                    value={verdict}
                    onChange={(e) => setVerdict(e.target.value)}
                  >
                    {[
                      "待判断",
                      "引导更符合",
                      "直接提示更符合",
                      "接近",
                      "无法判断",
                    ].map((v) => (
                      <option key={v} value={v}>
                        {v === "引导更符合" ? preferredVerdict : v}
                      </option>
                    ))}
                  </select>
                </label>
                <label htmlFor="assessment-note">判断依据</label>
                <textarea
                  id="assessment-note"
                  maxLength={1600}
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  placeholder="记录近景位移、背景保留或出现的问题。"
                />
                <div>
                  <button
                    disabled={working}
                    className="primary"
                    onClick={() => void run(() => save(false))}
                  >
                    <Save size={15} />
                    保存评估
                  </button>{" "}
                  <button
                    className="secondary"
                    disabled={working}
                    onClick={() => void run(() => save(true))}
                  >
                    <ArrowDownToLine size={15} />
                    导出 JSON
                  </button>
                </div>
              </div>
            </>
          )}
        </>
      )}
    </div>
  );
}
