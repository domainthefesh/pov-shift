import { useEffect, useRef, useState } from "react";
import {
  ImagePlus,
  Upload,
  Frame,
  SlidersHorizontal,
  ChevronsLeftRight,
  ChevronDown,
  ChevronRight,
  Download,
  Save,
  Focus,
  ArrowUpRight,
  LoaderCircle,
  Repeat2,
  Maximize2,
  FileImage,
  X,
} from "lucide-react";
import {
  api,
  busy,
  img,
  errorText,
  pipelineDescriptions,
  pipelineLabels,
  pipelineOf,
  projectionPreview,
  states,
  upload,
  type Asset,
  type Camera,
  type Config,
  type Pipeline,
  type Shot,
} from "./api";

type Display = "source" | "result" | "compare" | "projected" | "mask" | "shoulder" | "camera-preview";

const resultTabs = [
  { view: "source", label: "原图" },
  { view: "result", label: "结果" },
  { view: "compare", label: "对照" },
] as const;

type Props = {
  config: Config;
  shots: Shot[];
  ready: boolean;
  open: { shot: Shot | null; version: number };
  refresh: () => Promise<Shot[]>;
  notify: (msg: string) => void;
  onReview: (id: string) => void;
  onConfigure: () => void;
};
export function FilePick({
  label,
  onFile,
  small = false,
  disabled = false,
}: {
  label: string;
  onFile: (f: File) => void;
  small?: boolean;
  disabled?: boolean;
}) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <>
      <input
        aria-label={label}
        ref={input}
        className="file-input"
        type="file"
        accept="image/jpeg,image/png,image/webp"
        disabled={disabled}
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) onFile(f);
          e.target.value = "";
        }}
      />
      <button
        type="button"
        className={small ? "subtle" : "pick"}
        disabled={disabled}
        onClick={() => input.current?.click()}
      >
        <Upload size={15} />
        {label}
      </button>
    </>
  );
}
export function Workspace({
  config,
  shots,
  ready,
  open,
  refresh,
  notify,
  onReview,
  onConfigure,
}: Props) {
  const [source, setSource] = useState<{ id: string; name: string } | null>(
    null,
  );
  const [reference, setRef] = useState<{ id: string; name: string } | null>(
      null,
    ),
    [custom, setCustom] = useState(false);
  const [preset, setPreset] = useState<Camera>("right"),
    [note, setNote] = useState(""),
    [id, setId] = useState("");
  const [view, setView] = useState<Display>("source"),
    [split, setSplit] = useState(50);
  const [working, setWorking] = useState(false),
    [drag, setDrag] = useState(false),
    [plan, setPlan] = useState<{ prompt: string; pipeline: Pipeline } | null>(null),
    [planError, setPlanError] = useState(false),
    [details, setDetails] = useState(false);
  const [large, setLarge] = useState(false);
  const [geometricPreview, setGeometricPreview] = useState<string | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const active = shots.find((s) => s.id === id);
  const locked = working || previewing || busy(active);
  const usesReferenceGuide = custom || preset === "first";
  const maskedFill = config.legacy_mask && !usesReferenceGuide;
  const formPipeline = usesReferenceGuide ? "guided" : maskedFill ? "geometry" : "whole_frame";
  const reusable = active && pipelineOf(active) === formPipeline &&
    ["draft", "failed", "cancelled"].includes(active.state);
  const currentPipeline = active ? pipelineOf(active) : (plan?.pipeline ?? formPipeline);
  const unsupported = config.legacy_mask && usesReferenceGuide;
  const needsDepth = !usesReferenceGuide && !config.depth_ready;
  const projected = active?.projected;
  const mask = active?.mask;
  const shoulder =
    active?.state === "succeeded" && active.observer && active.result
      ? "/api/shots/" + encodeURIComponent(active.id) + "/shoulder.png"
      : null;
  const shoulderPreview = view === "shoulder" ? shoulder : null;
  const hydrate = (s: Shot | null) => {
    setSource(s ? { id: s.source, name: s.source_name } : null);
    setRef(s?.reference ? { id: s.reference, name: "已保存的机位图" } : null);
    setCustom(!!s?.reference);
    setPreset(s?.preset ?? "right");
    setNote(s?.note ?? "");
    setId(s?.id ?? "");
    setView(s?.result ? "result" : "source");
    setGeometricPreview(null);
    setDetails(false);
    setLarge(false);
  };
  useEffect(() => {
    if (open.version) hydrate(open.shot);
  }, [open.version]);
  const restored = useRef(false);
  useEffect(() => {
    if (!ready || restored.current) return;
    restored.current = true;
    const saved = localStorage.getItem("pov.active");
    const s = shots.find((x) => x.id === saved);
    if (s && !open.version) hydrate(s);
  }, [ready, shots, open.version]);
  useEffect(() => {
    if (ready && restored.current && id) localStorage.setItem("pov.active", id);
  }, [ready, id]);
  useEffect(() => {
    if (active?.state === "succeeded") setView("result");
  }, [active?.id, active?.state]);
  useEffect(() => {
    let dead = false;
    setPlan(null);
    setPlanError(false);
    if (custom && !reference) return;
    const t = setTimeout(() => {
      api<{ prompt: string; pipeline: Pipeline }>("/plan", "POST", {
        preset,
        note,
        reference: custom ? reference?.id : null,
        masked_fill: maskedFill,
      })
        .then((x) => {
          if (!dead) setPlan(x);
        })
        .catch(() => {
          if (!dead) setPlanError(true);
        });
    }, 150);
    return () => {
      dead = true;
      clearTimeout(t);
    };
  }, [preset, note, custom, reference?.id, maskedFill]);
  useEffect(() => {
    if (!large) return;
    const fn = (e: KeyboardEvent) => {
      if (e.key === "Escape") setLarge(false);
    };
    window.addEventListener("keydown", fn);
    return () => window.removeEventListener("keydown", fn);
  }, [large]);
  useEffect(() => () => {
    if (geometricPreview) URL.revokeObjectURL(geometricPreview);
  }, [geometricPreview]);
  const dirty = () => {
    setGeometricPreview(null);
    setId("");
    localStorage.removeItem("pov.active");
    setView("source");
  };
  async function loadFile(file: File, role: "source" | "ref") {
    if (locked) return;
    setWorking(true);
    try {
      const a: Asset = await upload(file);
      dirty();
      if (role === "source") setSource(a);
      else setRef(a);
    } catch (e) {
      notify(errorText(e));
    } finally {
      setWorking(false);
    }
  }
  const canSave = source && (!custom || reference) && !locked;
  async function previewCamera() {
    if (!source || locked || needsDepth || custom || preset === "first") return;
    setPreviewing(true);
    try {
      const preview = await projectionPreview(source.id, preset);
      setGeometricPreview(preview);
      setView("camera-preview");
    } catch (e) {
      notify(errorText(e));
    } finally {
      setPreviewing(false);
    }
  }

  async function submit(generate: boolean) {
    if (!canSave || !source || (generate && (!config.provider || unsupported || needsDepth))) return;
    setWorking(true);
    try {
      let shot = active;
      if (!shot || (generate && !reusable) || pipelineOf(shot) !== formPipeline) {
        shot = await api<Shot>("/shots", "POST", {
          source: source.id,
          reference: custom ? reference?.id : null,
          preset,
          note,
          masked_fill: maskedFill,
        });
        setId(shot.id);
      }
      if (generate) {
        await api("/shots/" + shot.id + "/generate", "POST");
        setView("result");
      } else notify("镜头方案已保存，可在镜头记录中打开。");
    } catch (e) {
      notify(errorText(e));
    } finally {
      try {
        await refresh();
      } catch (e) {
        notify(errorText(e));
      }
      setWorking(false);
    }
  }
  const presetTitle = custom
    ? "自定义机位"
    : (config.presets.find((p) => p.id === preset)?.name ?? "右肩后方");
  const fullScreen = (mode: boolean) => {
    setLarge(mode);
  };
  function display() {
    if (!source) return null;
    if (view === "camera-preview" && geometricPreview)
      return <img className="scene" src={geometricPreview} alt="带肩几何机位预览" />;
    if (shoulderPreview)
      return (
        <img
          className="scene"
          src={shoulderPreview}
          alt="含虚拟肩膀的生成结果"
          onError={() => {
            setView("result");
            notify("暂时无法加载虚拟肩膀，请再试一次。");
          }}
        />
      );
    if (view === "compare" && active?.result)
      return (
        <div className="wipe">
          <img src={img(active.result)} alt="生成结果" />
          <div style={{ clipPath: "inset(0 " + (100 - split) + "% 0 0)" }}>
            <img src={img(source.id)} alt="原图对照" />
          </div>
          <i style={{ left: split + "%" }} />
          <input
            aria-label="原图结果对照分界"
            type="range"
            min="0"
            max="100"
            value={split}
            onChange={(e) => setSplit(+e.target.value)}
          />
        </div>
      );
    if (view === "result" && !active?.result)
      return (
        <div className="center">
          <LoaderCircle className={busy(active) ? "spin" : ""} />
          <strong>
            {busy(active)
              ? currentPipeline === "whole_frame"
                ? "正在重投影并统一编辑画面"
                : currentPipeline === "geometry"
                  ? "正在重投影和补图"
                  : "模型正在生成视角"
              : active?.state === "failed"
                ? "生成失败"
                : "等待结果"}
          </strong>
          {active?.error && <span>{active.error}</span>}
        </div>
      );
    const image =
      view === "projected" && projected
        ? { id: projected, alt: "几何重投影底图" }
        : view === "mask" && mask
          ? { id: mask, alt: "投影缺区蒙版" }
          : view === "result" && active?.result
            ? { id: active.result, alt: "生成的新视角" }
            : { id: source.id, alt: "输入的原始场景" };
    return <img className="scene" src={img(image.id)} alt={image.alt} />;
  }
  return (
    <div className="content">
      <div className="heading">
        <div>
          <h1>镜头工作台</h1>
          <p>从一张场景图出发，选择机位，生成同一场景的新视角。</p>
        </div>
      </div>
      <div className="work-grid">
        <div className="monitor-col">
          <div className="panel monitor">
            <div className="panel-head">
              <h2>
                <Frame size={18} />
                画面监看
              </h2>
              <div className="seg">
                {resultTabs.map(({ view: tab, label }) => (
                  <button
                    key={tab}
                    aria-pressed={view === tab}
                    disabled={tab !== "source" && !active?.result}
                    onClick={() => setView(tab)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
            <div
              className={"screen " + (drag ? "drag" : "")}
              onDragOver={(e) => {
                e.preventDefault();
                setDrag(true);
              }}
              onDragLeave={() => setDrag(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDrag(false);
                if (e.dataTransfer.files[0])
                  void loadFile(e.dataTransfer.files[0], "source");
              }}
            >
              {source ? (
                display()
              ) : (
                <>
                  <div className="gate">
                    <i />
                    <i />
                    <i />
                    <i />
                  </div>
                  <div className="center">
                    <span className="image-icon">
                      <ImagePlus size={29} strokeWidth={1.35} />
                    </span>
                    <strong>将场景原图拖到这里</strong>
                    <span>JPG、PNG、WebP · 最大 16 MB</span>
                    <FilePick
                      label="选择原图"
                      disabled={locked}
                      onFile={(f) => void loadFile(f, "source")}
                    />
                  </div>
                </>
              )}
            </div>
            {(projected || mask || shoulder || geometricPreview) && (
              <div className="stage-tools">
                <div className="seg" role="group" aria-label="成片和处理过程预览">
                  {geometricPreview && (
                    <button type="button" aria-pressed={view === "camera-preview"} onClick={() => setView("camera-preview")}>
                      机位预览
                    </button>
                  )}
                  {projected && (
                    <button
                      type="button"
                      aria-pressed={view === "projected"}
                      onClick={() => setView("projected")}
                    >
                      几何底图
                    </button>
                  )}
                  {mask && (
                    <button
                      type="button"
                      aria-pressed={view === "mask"}
                      onClick={() => setView("mask")}
                    >
                      {currentPipeline === "whole_frame" ? "投影缺区" : "待补蒙版"}
                    </button>
                  )}
                  {shoulder && (
                    <button
                      type="button"
                      aria-pressed={view === "shoulder"}
                      onClick={() => setView(view === "shoulder" ? "result" : "shoulder")}
                    >
                      虚拟肩膀
                    </button>
                  )}
                </div>
                {view === "camera-preview" && geometricPreview && (
                  <span className="hint">本地投影已显示目标机位和肩部。黑色区域由图像模型在生成成片时补全。</span>
                )}
                {shoulderPreview && (
                  <span className="hint">
                    {active?.preset === "right"
                      ? "右肩机位，观察者的肩部从画面左下入镜。"
                      : "左肩机位，观察者的肩部从画面右下入镜。"}
                  </span>
                )}
                {view === "mask" && (
                  <span className="hint">
                    {currentPipeline === "whole_frame"
                      ? "白色标出投影缺区，最终画面由模型统一编辑。"
                      : "白色区域交给模型补图，黑色区域保留底图。"}
                  </span>
                )}
              </div>
            )}
            <div className="monitor-foot">
              <span>
                <FileImage size={14} />
                {source ? source.name : "等待导入原图"}
              </span>
              {source && (
                <div>
                  <FilePick
                    small
                    label="更换原图"
                    disabled={locked}
                    onFile={(f) => void loadFile(f, "source")}
                  />
                  <button
                    className="iconbtn"
                    aria-label="放大画面"
                    onClick={() => fullScreen(true)}
                  >
                    <Maximize2 size={16} />
                  </button>
                </div>
              )}
            </div>
          </div>
          <div className="panel prompt">
            <button
              className="disclosure"
              aria-expanded={details}
              onClick={() => setDetails(!details)}
            >
              <span>
                <Focus size={18} />
                本次模型指令
              </span>
              {details ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
            </button>
            {details && (
              <div className="prompt-body">
                <p>
                  {custom && !reference
                    ? "选择自定义机位图后，将在这里显示对应的模型指令。"
                    : (active?.prompt ?? plan?.prompt ?? (planError ? "暂时无法读取模型指令。" : ""))}
                </p>
                {currentPipeline === "whole_frame" ? (
                  <small>模型输入 · 几何底图 + 场景原图 + 文字指令</small>
                ) : currentPipeline === "geometry" ? (
                  <small>补图输入 · 几何底图 + 待补蒙版 + 文字指令</small>
                ) : (
                  <small>
                    模型输入 · 场景原图 +{" "}
                    {custom ? "自定义机位图" : "内置机位示意图"} + 文字指令
                  </small>
                )}
              </div>
            )}
          </div>
          {active && (
            <div className="run-info">
              <span>
                {states[active.state]} · {pipelineLabels[currentPipeline]}
                {active.elapsed != null ? " · " + active.elapsed + " 秒" : ""}
              </span>
              {active.error && <span role="alert">{active.error}</span>}
              {busy(active) && (
                <button
                  onClick={async () => {
                    try {
                      await api("/shots/" + id + "/cancel", "POST");
                      await refresh();
                    } catch (e) {
                      notify(errorText(e));
                    }
                  }}
                >
                  取消任务
                </button>
              )}
              {active.result && (
                <>
                  <a href={(shoulderPreview ?? img(active.result)) + "?download=true"}>
                    <Download size={14} />
                    {shoulderPreview ? "下载加肩版 PNG" : "下载 PNG"}
                  </a>
                  <button onClick={() => onReview(id)}>
                    进入评估 <ArrowUpRight size={14} />
                  </button>
                </>
              )}
            </div>
          )}
        </div>
        <aside className="panel settings">
          <div className="panel-head">
            <h2>
              <SlidersHorizontal size={17} />
              镜头设置
            </h2>
          </div>
          <div className="settings-body">
            <label className="field">机位来源</label>
            <div className="choice-tabs">
              {["内置机位", "自定义机位图"].map((s, i) => (
                <button
                  key={s}
                  disabled={locked}
                  aria-pressed={custom === !!i}
                  onClick={() => {
                    if (custom !== !!i) {
                      dirty();
                      setCustom(!!i);
                    }
                  }}
                >
                  {s}
                </button>
              ))}
            </div>
            {custom ? (
              <div className="custom-ref">
                {reference ? (
                  <img src={img(reference.id)} alt="自定义机位参考图" />
                ) : (
                  <Focus size={23} />
                )}
                <small>
                  {reference
                    ? reference.name
                    : "上传分镜草图或摄影机位置示意图。"}
                </small>
                <FilePick
                  small
                  label={reference ? "更换机位图" : "选择机位图"}
                  onFile={(f) => void loadFile(f, "ref")}
                  disabled={locked}
                />
              </div>
            ) : (
              <>
                <div className="options">
                  {config.presets.map((p, i) => (
                    <button
                      key={p.id}
                      aria-pressed={preset === p.id}
                      disabled={locked}
                      onClick={() => {
                        if (preset !== p.id) {
                          dirty();
                          setPreset(p.id);
                        }
                      }}
                    >
                      <span>
                        {
                          [
                            <ChevronsLeftRight size={17} />,
                            <Repeat2 size={17} />,
                            <Focus size={17} />,
                          ][i]
                        }
                      </span>
                      {p.name}
                    </button>
                  ))}
                </div>
                <figure className="diagram">
                  <img
                    src={"/api/presets/" + preset + "/guide.png"}
                    alt={presetTitle + "内置机位俯视示意"}
                  />
                  <figcaption>
                    {config.presets.find((p) => p.id === preset)?.description}
                    <span className="legend">
                      <b>OLD</b> 原机位　<b>NEW</b> 新机位　<b>×</b> 注视点
                    </span>
                  </figcaption>
                </figure>
              </>
            )}
            <p className="pipeline-summary">
              <strong>{pipelineLabels[formPipeline]}</strong>
              <span>{pipelineDescriptions[formPipeline]}</span>
              {maskedFill && <span>万相 2.1 使用蒙版补图。切换到万相 2.7 可统一编辑画面。</span>}
              {needsDepth && <span>本地深度模型待安装。安装后重启工作台即可使用左右肩机位。</span>}
            </p>
            <label className="field" htmlFor="direction">
              补充说明 <small>选填</small>
            </label>
            <textarea
              id="direction"
              maxLength={800}
              value={note}
              disabled={locked}
              onChange={(e) => {
                dirty();
                setNote(e.target.value);
              }}
              placeholder={preset === "first" && !custom
                ? "例如：从穿蓝衣的人的眼位看向窗户。"
                : "例如：保留画面左边的门，镜头仍朝向窗户。"}
            />
            {!usesReferenceGuide && (
              <button type="button" className="save" disabled={!canSave || needsDepth} onClick={() => void previewCamera()}>
                <Frame size={15} />
                {previewing ? "正在计算机位" : "预览带肩机位"}
              </button>
            )}
            <button
              className="primary generate"
              disabled={!canSave || !config.provider || unsupported || needsDepth}
              aria-describedby={unsupported ? "pipeline-compatibility" : undefined}
              onClick={() => void submit(true)}
            >
              {locked ? (
                <LoaderCircle className="spin" size={17} />
              ) : (
                <ApertureIcon />
              )}{" "}
              {busy(active) ? "正在生成" : "生成新视角"}
            </button>
            <button
              className="save"
              disabled={!canSave}
              onClick={() => void submit(false)}
            >
              <Save size={15} />
              保存镜头方案
            </button>
            {unsupported && (
              <small className="hint" id="pipeline-compatibility">
                此镜头需要支持多图参考的模型，请
                <button
                  type="button"
                  className="configure-link"
                  aria-haspopup="dialog"
                  onClick={onConfigure}
                >
                  更换模型
                </button>。
              </small>
            )}
            {!config.provider && (
              <small className="hint">
                <button type="button" className="configure-link" aria-haspopup="dialog" onClick={onConfigure}>配置模型</button>
                后即可生成，也可以先保存方案。
              </small>
            )}
          </div>
        </aside>
      </div>
      {large && (
        <div className="modal" role="dialog" aria-label="放大画面">
          <button
            className="modal-close"
            aria-label="关闭放大画面"
            onClick={() => fullScreen(false)}
          >
            <X />
          </button>
          {display()}
        </div>
      )}
    </div>
  );
}
function ApertureIcon() {
  return <Focus size={17} />;
}
