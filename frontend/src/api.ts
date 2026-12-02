export type Camera = "right" | "left" | "first";
export type Pipeline = "geometry" | "guided" | "direct";
export type Asset = {
  id: string;
  name: string;
  width: number;
  height: number;
  url: string;
};
export type Preset = { id: Camera; name: string; description: string };
export type Vendor = {
  name: string;
  models: string[];
  keys_url: string;
  key_label: string;
};
export type Config = {
  vendors: Record<string, Vendor>;
  cloud_vendor: string | null;
  presets: Preset[];
  provider: string | null;
  model_source: "adapter" | "environment" | "session" | null;
  max_mb: number;
};
export type State =
  | "draft"
  | "queued"
  | "running"
  | "succeeded"
  | "failed"
  | "cancelled";
export type Role = "source" | "direct" | "guided";
export type Points = Partial<
  Record<Role, Partial<Record<"near" | "far", [number, number]>>>
>;
export type Review = {
  baseline: string;
  verdict: string;
  note: string;
  points: Points;
};
export type Shot = {
  id: string;
  source: string;
  reference: string | null;
  preset: Camera;
  note: string;
  prompt: string;
  method: "direct" | "guided";
  pipeline?: Pipeline;
  projected?: string | null;
  mask?: string | null;
  parent: string | null;
  state: State;
  result: string | null;
  error: string | null;
  provider: string | null;
  elapsed: number | null;
  created: string;
  source_name: string;
  review: Review | null;
};
export const pipelineOf = (shot: Shot): Pipeline => shot.pipeline ?? shot.method;

export const pipelineLabels: Record<Pipeline, string> = {
  geometry: "几何重投影 + 补图",
  guided: "机位引导",
  direct: "直接提示",
};

export const states: Record<State, string> = {
  draft: "已存方案",
  queued: "排队中",
  running: "生成中",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
};
export const img = (id: string) => "/api/assets/" + encodeURIComponent(id);
export const busy = (s?: Shot | null) =>
  s?.state === "running" || s?.state === "queued";
export async function api<T>(
  url: string,
  method = "GET",
  body?: unknown,
): Promise<T> {
  const options: RequestInit = { method };
  if (body instanceof FormData) options.body = body;
  else if (body !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  const r = await fetch("/api" + url, options);
  if (!r.ok) {
    const d = await r.json().catch(() => ({}));
    throw new Error(
      typeof d.detail === "string"
        ? d.detail
        : "请求失败，请检查输入或稍后重试。",
    );
  }
  return r.json() as Promise<T>;
}
export async function upload(file: File) {
  if (file.size > 16 * 1024 * 1024) throw new Error("图片超过 16 MB。");
  const f = new FormData();
  f.append("file", file);
  return api<Asset>("/assets", "POST", f);
}
export function errorText(e: unknown) {
  return e instanceof Error ? e.message : "操作失败，请重试。";
}
export function localTime(iso: string) {
  return new Date(iso).toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}
