import { useCallback, useEffect, useRef, useState } from "react";

type OpsService = {
  id: string;
  name: string;
  url: string;
  online: boolean;
  status: string;
  health: Record<string, unknown>;
  jobs: Record<string, unknown>[];
  jobsNote: string;
};
type LocalJob = {
  id: string;
  kind: string;
  backend: string;
  status: string;
  prompt: string;
  progress: { step: number | null; total: number | null };
  createdAt: string;
  finishedAt: string;
  elapsedSec: number | null;
  error: string;
  outputPath: string;
};
type RenderItem = {
  id: string;
  title: string;
  stage: string;
  state: string;
  error: string;
  blockedBy: string;
  video: string;
};
type OpsAlert = {
  id: string;
  level: "critical" | "warning" | "info";
  title: string;
  detail: string;
  source: string;
  at: string;
  action: string;
};
type PendingApproval = {
  id: string;
  title: string;
  action: string;
  risk: string;
  status: string;
  createdAt: string;
};
type OpsRun = {
  traceId: string;
  status: string;
  stage: string;
  stageIndex: number | null;
  startedAt: string;
  updatedAt: string;
  closedAt: string;
  resumeTries: number;
};
type NodeService = {
  id: number;
  name: string;
  port: number | null;
  proto: string;
  criticality: string;
  status: string;
  latencyMs: number | null;
  detail: string;
  checkedAt: string;
};
type NodeTrendPoint = { ts: string; total: number; ok: number; failed: number };
type MonitorNode = {
  id: string;
  name: string;
  host: string;
  role: string;
  note: string;
  sshAlias: string;
  status: string;
  total: number;
  ok: number;
  failed: number;
  lastCheck: string;
  avgLatencyMs: number | null;
  uptime24h: number | null;
  services: NodeService[];
  trend: NodeTrendPoint[];
};
type NodeMonitor = {
  available: boolean;
  dbPath: string;
  cadenceMinutes: number;
  cadenceLabel?: string;
  nextCheck: string;
  lastCheck: string;
  ageMinutes?: number | null;
  stale?: boolean;
  error?: string;
  summary: { nodes: number; services: number; ok: number; failed: number; criticalFailed: number };
  nodes: MonitorNode[];
  history: NodeTrendPoint[];
};
type LlmModel = {
  id: string;
  name: string;
  url: string;
  protocol: string;
  alias: string;
  priority: number;
  status: "enabled" | "disabled" | "exhausted" | string;
  totalTokens: number;
  usedTokens: number;
  availableTokens: number; // -1 表示不限额
  note: string;
  updatedAt: string;
  updatedBy: string;
};
type LlmView = {
  available: boolean;
  error?: string;
  models: LlmModel[];
  enabled?: number;
  exhausted?: number;
  disabled?: number;
};
type OmCli = {
  available: boolean;
  npxPath: string;
  composerDir: string;
  entry: string;
  checks: Record<string, boolean>;
  reason: string;
};
type OmStageState = { name: string; status: string };
type OmProject = {
  id: string;
  name: string;
  pipelineType: string;
  live: boolean;
  awaitingHuman: boolean;
  activeStage: string;
  poster: string;
  lastActivity: string;
  completedCount?: number;
  renderCount?: number;
  sceneCount?: number;
  stageStates: OmStageState[];
};
type OmBoardStage = {
  name: string;
  status: string;
  error?: string | null;
  timestamp?: string | null;
};
type OmRender = { path: string; size?: number; mtime?: number };
type OmBoardState = {
  title?: string;
  stages?: OmBoardStage[];
  media?: { renders?: OmRender[]; snapshots?: OmRender[] };
  storyboard?: { scenes?: unknown[] };
};
type OmBacklot = {
  url: string;
  boardUrl: string;
  online: boolean;
  app: string;
  projectsNote: string;
  projects: OmProject[];
};
type OmView = {
  root: string;
  channel: string;
  cli: OmCli;
  backlot: OmBacklot;
  checkedAt: string;
};
type ComfyNode = {
  id: string;
  name: string;
  url: string;
  online: boolean;
  version?: string;
  ramTotal?: number;
  ramFree?: number;
  device?: {
    name: string;
    type: string;
    vramTotal?: number;
    vramFree?: number;
    torchVersion: string;
  };
  queue?: { running: number; pending: number };
  running?: {
    id: string;
    nodes: number;
    types: string[];
    model: string;
    steps?: number;
    size: string;
    prompt: string;
    elapsed: number;
    progress?: {
      pct: number;
      value: number;
      max: number;
      node: string;
      preview: boolean;
    };
  }[];
  pending?: {
    id: string;
    nodes: number;
    model: string;
    prompt: string;
  }[];
  recent?: {
    id: string;
    status: string;
    outputs: number;
    files?: { filename: string; subfolder: string; type: string; kind: string }[];
  }[];
  error?: string;
};
type ComfyView = { available: boolean; nodes: ComfyNode[]; checkedAt: string };

type OpsData = {
  ok: boolean;
  generatedAt?: string;
  error?: string;
  /** 子探针降级明细：有值时说明某几个分区没取到数，页面其余部分照常可用 */
  degraded?: { section: string; error: string }[];
  service?: {
    ok: boolean; version: string; engine: string; scene: string;
    serverTime: string; serverStartedAt: string; uptimeSec: number;
    activeTrace: string; hermes: Record<string, number | string>;
  };
  stats?: Record<string, number>;
  pipeline?: {
    stageCounts: Record<string, number>;
    blockedBy: Record<string, number>;
    blocked: { id: string; title: string; stage: string; blockedBy: string }[];
    recent: { id: string; title: string; stage: string; blockedBy: string }[];
  };
  video?: {
    services: OpsService[];
    localJobsFile: string;
    localJobsAvailable: boolean;
    localJobs: LocalJob[];
    pipelineRender: RenderItem[];
    pendingRender: { id: string; title: string; stage: string; blockedBy: string }[];
  };
  openmontage?: OmView;
  comfy?: ComfyView;
  alerts?: OpsAlert[];
  runs?: OpsRun[];
  actions?: {
    pendingApprovals: PendingApproval[];
    supported: { action: string; label: string; detail: string }[];
    manualOnly: string;
  };
  nodes?: NodeMonitor;
  llm?: LlmView;
  notes?: string[];
};

const REFRESH_KINDS = new Set([
  "pipeline", "cost-alert", "render-gate", "tech-gate", "rework",
  "engine-meta", "sample-review", "approval", "report", "scene",
  "metrics", "config-reload", "agent",
]);

async function getOps(): Promise<OpsData> {
  const res = await fetch("/api/ops", { credentials: "include", cache: "no-store" });
  if (res.status === 401) {
    window.location.assign("/app/login");
    throw new Error("登录已过期");
  }
  if (!res.ok) {
    // 服务端 500 时会把真实原因和 traceId 放进 body，别丢掉——否则只剩一个状态码没法排查
    let detail = "";
    let tid = "";
    try {
      const body = (await res.json()) as { error?: string; traceId?: string };
      detail = body?.error ? String(body.error) : "";
      tid = body?.traceId ? String(body.traceId) : "";
    } catch {
      /* 非 JSON（例如代理返回的 HTML 错误页），保持空 */
    }
    const tail = [detail, tid && `traceId=${tid}`].filter(Boolean).join(" · ");
    throw new Error(
      `运维数据读取失败（HTTP ${res.status}）${tail ? `：${tail}` : ""}`,
    );
  }
  return (await res.json()) as OpsData;
}

function shortTime(at?: string) {
  if (!at) return "—";
  const m = at.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/);
  return m ? `${m[2]}-${m[3]} ${m[4]}:${m[5]}` : at.slice(0, 16);
}

function duration(sec?: number) {
  const s = Math.max(0, Math.floor(sec || 0));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d) return `${d} 天 ${h} 小时`;
  if (h) return `${h} 小时 ${m} 分`;
  return `${m} 分钟`;
}

const STATUS_CN: Record<string, string> = {
  succeeded: "成功", failed: "失败", running: "执行中", queued: "排队中",
  interrupted: "已中断", unknown: "未知", ok: "通过", pending: "待出片",
  timeout: "审批超时", completed: "已完成", aborted: "已熔断",
  enabled: "启用", disabled: "已停用", exhausted: "额度耗尽",
};

const LLM_STATUS_CN: Record<string, string> = {
  enabled: "启用", disabled: "已停用", exhausted: "额度耗尽",
};

function fmtElapsed(sec?: number) {
  if (sec == null || sec < 0 || !Number.isFinite(sec)) return "—";
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return m > 0 ? `${m}m${String(s).padStart(2, "0")}s` : `${s}s`;
}

function fmtBytes(n?: number | null) {
  if (n == null || !Number.isFinite(n) || n <= 0) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = n;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v >= 100 ? Math.round(v) : v.toFixed(1)} ${units[i]}`;
}

function fmtTokens(n?: number | null) {
  const v = Math.max(0, Math.floor(n || 0));
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(v % 1_000_000 ? 1 : 0)}M`;
  if (v >= 1000) return `${(v / 1000).toFixed(v % 1000 ? 1 : 0)}k`;
  return String(v);
}

const LEVEL_CN: Record<string, string> = { critical: "严重", warning: "告警", info: "提示" };

export function OpsPage() {
  const [data, setData] = useState<OpsData | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [feedback, setFeedback] = useState<{ ok: boolean; text: string } | null>(null);
  const [omOpenId, setOmOpenId] = useState("");
  const [omDetail, setOmDetail] = useState<OmBoardState | null>(null);
  const [omDetailErr, setOmDetailErr] = useState("");
  const [omDetailLoading, setOmDetailLoading] = useState(false);
  const [previewTick, setPreviewTick] = useState(0);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const toggleOmProject = useCallback((id: string) => {
    if (omOpenId === id) {
      setOmOpenId("");
      setOmDetail(null);
      return;
    }
    setOmOpenId(id);
    setOmDetail(null);
    setOmDetailErr("");
    setOmDetailLoading(true);
    fetch(`/api/om/project/${encodeURIComponent(id)}/state`, { credentials: "include" })
      .then((r) => r.json())
      .then((d) => {
        if (d?.ok === false) throw new Error(String(d.error || "加载失败"));
        setOmDetail(d as OmBoardState);
      })
      .catch((e) => setOmDetailErr(String((e as Error).message)))
      .finally(() => setOmDetailLoading(false));
  }, [omOpenId]);

  const load = useCallback(async () => {
    try {
      const next = await getOps();
      if (!next.ok) throw new Error(next.error || "运维数据不可用");
      setData(next);
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  // 实时预览帧高频刷新（ComfyUI WS 缓存的阶段性中间画面，每 1.2s 拉一次）
  useEffect(() => {
    const t = window.setInterval(() => setPreviewTick((v) => v + 1), 1200);
    return () => window.clearInterval(t);
  }, []);

  useEffect(() => {
    void load();
    const poll = window.setInterval(() => void load(), 15000);
    const es = new EventSource("/api/events");
    es.onmessage = (ev) => {
      try {
        const envelope = JSON.parse(ev.data) as { kind?: string };
        if (!envelope.kind || !REFRESH_KINDS.has(envelope.kind)) return;
        if (timer.current) clearTimeout(timer.current);
        timer.current = setTimeout(() => void load(), 700);
      } catch {
        /* 心跳与非 JSON 帧忽略 */
      }
    };
    return () => {
      window.clearInterval(poll);
      es.close();
      if (timer.current) clearTimeout(timer.current);
    };
  }, [load]);

  const recover = async (action: string, id?: string, confirmText?: string) => {
    if (confirmText && !window.confirm(confirmText)) return;
    setBusy(`${action}:${id || ""}`);
    setFeedback(null);
    try {
      const res = await fetch("/api/ops/recover", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, id }),
      });
      const body = (await res.json()) as { ok?: boolean; error?: string; result?: Record<string, unknown> };
      if (!res.ok || !body.ok) throw new Error(body.error || `HTTP ${res.status}`);
      const result = body.result || {};
      let label = "操作完成";
      if (action === "patrol") {
        label = `巡检结果：${String(result.action || "完成")}` +
          (result.traceId ? `（trace ${String(result.traceId)}）` : "");
      } else if (action === "reload") {
        label = `配置热加载：${result.agents ?? "?"} 人 / ${result.projects ?? "?"} 项目`;
      } else if (action === "approve" || action === "reject") {
        label = `审批 ${id} 已${action === "approve" ? "批准" : "驳回"}`;
      } else if (action === "resume") {
        label = `${String(result.traceId || id)} 已从阶段「${String(result.from || "断点")}」续跑`;
      }
      setFeedback({ ok: true, text: `已执行 · ${label}` });
      await load();
    } catch (e) {
      setFeedback({ ok: false, text: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy("");
    }
  };

  const llmSwitch = async (m: LlmModel, nextStatus: "enabled" | "disabled", confirmText?: string) => {
    if (confirmText && !window.confirm(confirmText)) return;
    setBusy(`llm:${m.id}`);
    setFeedback(null);
    try {
      const res = await fetch("/api/ops/llm", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "set_status", id: m.id, status: nextStatus }),
      });
      const body = (await res.json()) as { ok?: boolean; error?: string; reason?: string };
      if (!res.ok || !body.ok) throw new Error(body.reason || body.error || `HTTP ${res.status}`);
      setFeedback({ ok: true, text: `${m.name} 已${nextStatus === "enabled" ? "启用" : "停用"}` });
      await load();
    } catch (e) {
      setFeedback({ ok: false, text: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy("");
    }
  };

  const llmQuota = async (m: LlmModel) => {
    const current = m.totalTokens > 0 ? String(m.totalTokens) : "0";
    const input = window.prompt(
      `调整 ${m.name} 的总 token 额度（已用 ${fmtTokens(m.usedTokens)}；0 表示不限额）：`,
      current,
    );
    if (input === null) return;
    const n = Number(input.replace(/[,_\s]/g, ""));
    if (!Number.isFinite(n) || n < 0 || !Number.isInteger(n)) {
      setFeedback({ ok: false, text: "额度必须是 ≥0 的整数（0 表示不限额）" });
      return;
    }
    setBusy(`llm:${m.id}`);
    setFeedback(null);
    try {
      const res = await fetch("/api/ops/llm", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "update", id: m.id, totalTokens: n }),
      });
      const body = (await res.json()) as { ok?: boolean; error?: string; reason?: string };
      if (!res.ok || !body.ok) throw new Error(body.reason || body.error || `HTTP ${res.status}`);
      setFeedback({ ok: true, text: `${m.name} 总额度已调整为 ${n === 0 ? "不限" : fmtTokens(n)}` });
      await load();
    } catch (e) {
      setFeedback({ ok: false, text: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy("");
    }
  };

  const service = data?.service;
  const stats = data?.stats || {};
  const llm = data?.llm;
  const llmModels = llm?.models || [];
  const alerts = data?.alerts || [];
  const services = data?.video?.services || [];
  const om = data?.openmontage;
  const omChecks = om?.cli?.checks || {};
  const omProjects = om?.backlot?.projects || [];
  const omBoardUrl = om?.backlot?.boardUrl || "";
  const comfy = data?.comfy;
  const comfyNodes = comfy?.nodes || [];

  // 内外网判断：内网访问直连 Backlot（更快）；域名（外网）访问 31.206 不可达，
  // 媒体与海报改走 workbench 同源代理路径（域名即 workbench），后端转发
  const lanAccess =
    /^(192\.168|10\.|172\.(1[6-9]|2\d|3[01])\.|localhost$)/.test(window.location.hostname);
  const omMediaHref = (pid: string, fpath: string) => {
    const encoded = fpath.split("/").map(encodeURIComponent).join("/");
    return lanAccess
      ? `${omBoardUrl}/media/${encodeURIComponent(pid)}/${encoded}`
      : `/api/om/media/${encodeURIComponent(pid)}/${encoded}`;
  };
  const omPosterSrc = (p: OmProject) => {
    if (!p.poster) return "";
    const fp = p.poster.split("/").map(encodeURIComponent).join("/");
    return lanAccess
      ? `${omBoardUrl}/thumb/${encodeURIComponent(p.id)}/${fp}?w=320`
      : `/api/om/thumb/${encodeURIComponent(p.id)}/${fp}?w=320`;
  };
  const comfyViewUrl = (port: string, f: { filename: string; subfolder: string; type: string }) =>
    `/api/comfy/view/${port}?filename=${encodeURIComponent(f.filename)}` +
    `&subfolder=${encodeURIComponent(f.subfolder)}&type=${encodeURIComponent(f.type)}`;
  const jobs = data?.video?.localJobs || [];
  const renders = data?.video?.pipelineRender || [];
  const pendingRender = data?.video?.pendingRender || [];
  const approvals = data?.actions?.pendingApprovals || [];
  const breakRuns = (data?.runs || []).filter((r) => r.status === "interrupted" || r.status === "timeout");
  const nodes = data?.nodes;
  const history = nodes?.history || [];
  const stageCounts = Object.entries(data?.pipeline?.stageCounts || {}).sort((a, b) => b[1] - a[1]);
  const maxStage = Math.max(1, ...stageCounts.map(([, n]) => n));

  return (
    <div className="ops-page">
      <div className="page-head">
        <div>
          <h1>运维监控</h1>
          <p className="ins-sub">
            CTO 视角 · 系统运行、任务执行、视频生成链路与异常处置；发现问题可直接在右侧恢复
          </p>
        </div>
        <div className="ins-head-actions">
          <span className="ins-updated">
            {data?.generatedAt ? `快照 ${shortTime(data.generatedAt)}` : loading ? "正在读取运行状态…" : ""}
          </span>
          <button type="button" className="btn btn-ghost" onClick={() => void load()} disabled={loading}>
            立即刷新
          </button>
        </div>
      </div>

      {error && <div className="error-banner">{error}</div>}
      {!!data?.degraded?.length && (
        <div className="ops-feedback bad" role="status">
          {`部分数据源降级（页面其余功能正常）：${data.degraded
            .map((d) => `${d.section}—${d.error}`)
            .join("；")}`}
        </div>
      )}
      {feedback && (
        <div className={feedback.ok ? "ops-feedback ok" : "ops-feedback bad"}>{feedback.text}</div>
      )}

      <section className="ops-status" aria-label="系统运行状态">
        <div className="ops-status-item">
          <span>主服务</span>
          <b className={service?.ok ? "ok-text" : "ops-bad"}>{service?.ok ? "运行中" : "异常"}</b>
          <small>启动于 {shortTime(service?.serverStartedAt)}</small>
        </div>
        <div className="ops-status-item">
          <span>连续运行</span>
          <b>{duration(service?.uptimeSec)}</b>
          <small>场景 {service?.scene || "—"}</small>
        </div>
        <div className="ops-status-item">
          <span>引擎 / 模型</span>
          <b className="ops-model">{service?.engine || "—"}</b>
          <small>{String(service?.hermes?.model || "—")}</small>
        </div>
        <div className="ops-status-item">
          <span>Hermes 调用</span>
          <b>{stats.hermesCalls ?? "-"}</b>
          <small>失败 {stats.hermesFailures ?? "-"} · 均时延 {stats.hermesAvgLatencyMs ?? "-"} ms</small>
        </div>
        <div className="ops-status-item">
          <span>流水线 / 阻塞</span>
          <b>{stats.pipelineTotal ?? "-"} / <em className="ops-bad">{stats.blockedTotal ?? "-"}</em></b>
          <small>
            活跃 trace {service?.activeTrace || "无"} · 断点{" "}
            <em className={breakRuns.length ? "ops-bad" : undefined}>{stats.runsInterrupted ?? 0}</em>
          </small>
        </div>
        <div className="ops-status-item">
          <span>视频任务</span>
          <b>{stats.mediaJobs ?? "-"}</b>
          <small>失败 {stats.mediaJobsFailed ?? "-"} · 滞留 {stats.mediaJobsStuck ?? "-"}</small>
        </div>
      </section>

      <section className="ops-card" aria-label="大模型开关">
        <h2>
          大模型开关 <small className="muted">（CTO 运维控制 · 过程库 llm_models · 调用前检查）</small>
        </h2>
        {!llm?.available ? (
          <p className="muted">{llm?.error || "大模型注册表暂不可用。"}</p>
        ) : (
          <>
            <div className="node-summary">
              <div><b>{llmModels.length}</b><small>登记模型</small></div>
              <div><b className={llm.enabled ? "ok-text" : "ops-bad"}>{llm.enabled ?? 0}</b><small>启用中</small></div>
              <div><b className={llm.exhausted ? "ops-bad" : ""}>{llm.exhausted ?? 0}</b><small>额度耗尽</small></div>
              <div><b className={llm.disabled ? "ops-bad" : ""}>{llm.disabled ?? 0}</b><small>已停用</small></div>
            </div>
            <div className="table-wrap">
              <table className="table ops-table">
                <thead>
                  <tr>
                    <th>模型</th><th>协议</th><th>URL</th>
                    <th>可用 / 总 token</th><th>状态</th><th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {llmModels.map((m) => {
                    const limited = m.totalTokens > 0;
                    const pct = limited ? Math.min(100, (m.usedTokens / m.totalTokens) * 100) : 0;
                    return (
                      <tr key={m.id}>
                        <td>
                          <b>{m.name}</b>
                          {m.alias && <small className="muted"> · 别名 {m.alias}</small>}
                          {m.note && <small className="muted"> · {m.note}</small>}
                        </td>
                        <td className="mono">{m.protocol || "—"}</td>
                        <td className="mono ops-error">{m.url || "—"}</td>
                        <td>
                          {limited ? (
                            <>
                              <span className={m.availableTokens <= 0 ? "ops-bad" : undefined}>
                                {fmtTokens(m.availableTokens)}
                              </span>
                              {" / "}{fmtTokens(m.totalTokens)}
                              <span className="llm-quota-bar" title={`已用 ${m.usedTokens} / ${m.totalTokens}`}>
                                <i style={{ width: `${pct}%` }} />
                              </span>
                              <small className="muted">已用 {fmtTokens(m.usedTokens)}</small>
                            </>
                          ) : (
                            <>
                              不限额
                              <small className="muted"> · 已用 {fmtTokens(m.usedTokens)}</small>
                            </>
                          )}
                        </td>
                        <td>
                          <span
                            className={`ops-pill ${m.status === "enabled" ? "ok" : m.status === "exhausted" ? "bad" : "warn"}`}
                          >
                            {LLM_STATUS_CN[m.status] || m.status}
                          </span>
                          <small className="muted"> {shortTime(m.updatedAt)} · {m.updatedBy || "—"}</small>
                        </td>
                        <td className="nowrap">
                          {m.status === "enabled" ? (
                            <button
                              type="button"
                              className="btn btn-ghost ops-mini-btn"
                              disabled={!!busy}
                              onClick={() => void llmSwitch(
                                m, "disabled",
                                `确认停用模型 ${m.name}？停用后 Hermes 所有调用将被拦截并降级为规则模式。`,
                              )}
                            >
                              {busy === `llm:${m.id}` ? "处理中…" : "停用"}
                            </button>
                          ) : (
                            <button
                              type="button"
                              className="btn btn-ghost ops-mini-btn"
                              disabled={!!busy}
                              onClick={() => void llmSwitch(
                                m, "enabled",
                                m.status === "exhausted"
                                  ? `${m.name} 额度仍为耗尽状态，启用后调用仍会被拦截。建议先调整总额度再启用。仍要启用？`
                                  : `确认启用模型 ${m.name}？`,
                              )}
                            >
                              {busy === `llm:${m.id}` ? "处理中…" : "启用"}
                            </button>
                          )}
                          <button
                            type="button"
                            className="btn btn-ghost ops-mini-btn"
                            disabled={!!busy}
                            onClick={() => void llmQuota(m)}
                          >
                            调整额度
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                  {!llmModels.length && (
                    <tr><td colSpan={6} className="muted">尚未登记任何模型（重启主服务后会写入默认模型）。</td></tr>
                  )}
                </tbody>
              </table>
            </div>
            <p className="muted ops-hint">
              Hermes 每次发起调用前检查此处状态：已停用或额度耗尽的模型会被拦截并降级为规则模式；
              调用成功后按实际用量扣减额度，耗尽时自动标记「额度耗尽」。调整总 token 额度后若额度恢复充足会自动恢复「启用」。
              员工（profile）的模型通道设置已移至「组织配置 → 模型通道」。
            </p>
          </>
        )}
      </section>

      <section className="ops-card ops-nodes" aria-label="节点监控">
        <div className="ops-nodes-head">
          <div>
            <h2>节点监控</h2>
            <p className="ops-nodes-sub">
              CTO 节点台账 · 每 {nodes?.cadenceLabel ?? "1 天"}自动巡检 · 读取 SQLite
              {nodes?.dbPath ? `（${nodes.dbPath}）` : ""}
            </p>
          </div>
          <div className="ops-nodes-meta">
            <span className={`ops-pill ${nodes?.stale ? "warn" : "ok"}`}>
              {nodes?.stale
                ? `巡检延迟 ${nodes.ageMinutes ?? "?"} 分钟`
                : `${nodes?.cadenceLabel ?? "1 天"}巡检`}
            </span>
            <span>最近 <b>{shortTime(nodes?.lastCheck)}</b></span>
            <span>下次 <b>{shortTime(nodes?.nextCheck)}</b></span>
            <button type="button" className="btn btn-ghost ops-mini-btn" onClick={() => void load()}>
              刷新
            </button>
          </div>
        </div>

        {!nodes?.available ? (
          <p className="muted ops-nodes-empty">
            {nodes?.error || "节点台账暂不可用，等待 CTO 首轮巡检写入 ops/nodes.db。"}
          </p>
        ) : (
          <>
            <div className="node-summary">
              <div><b>{nodes.summary.nodes}</b><small>节点</small></div>
              <div><b>{nodes.summary.services}</b><small>监控服务</small></div>
              <div><b className={nodes.summary.failed ? "ops-bad" : "ok-text"}>{nodes.summary.ok}</b><small>最近在线</small></div>
              <div><b className={nodes.summary.failed ? "ops-bad" : ""}>{nodes.summary.failed}</b><small>异常项</small></div>
              <div><b className={nodes.summary.criticalFailed ? "ops-bad" : ""}>{nodes.summary.criticalFailed}</b><small>高危异常</small></div>
            </div>

            <div className="node-grid">
              {nodes.nodes.map((node) => (
                <article key={node.id} className="node-card">
                  <header className="node-top">
                    <span className={`node-dot ${node.status === "ok" ? "ok" : node.status === "fail" ? "fail" : "unknown"}`} />
                    <div className="node-title">
                      <b>{node.name}</b>
                      <small title={`${node.host} · ${node.role}`}>
                        {node.host} · {node.role || "未标注角色"}
                      </small>
                    </div>
                    <span className={`ops-pill ${node.status === "ok" ? "ok" : node.status === "fail" ? "bad" : ""}`}>
                      {node.status === "ok" ? "全部在线" : node.status === "fail" ? `${node.failed} 项异常` : "待巡检"}
                    </span>
                  </header>

                  <div className="node-metrics">
                    <div>
                      <b>{node.uptime24h != null ? `${node.uptime24h}%` : "—"}</b>
                      <small>24h 可用率</small>
                    </div>
                    <div>
                      <b>{node.avgLatencyMs != null ? `${node.avgLatencyMs}ms` : "—"}</b>
                      <small>平均时延</small>
                    </div>
                    <div>
                      <b>{node.ok}/{node.total}</b>
                      <small>服务在线</small>
                    </div>
                    <div>
                      <b>{shortTime(node.lastCheck)}</b>
                      <small>最近检查</small>
                    </div>
                  </div>

                  {node.trend.length > 0 && (
                    <div className="node-spark" aria-label="最近巡检轮次的在线服务数">
                      {node.trend.map((p, i) => (
                        <i
                          key={`${p.ts}-${i}`}
                          className={p.failed ? "bad" : "ok"}
                          style={{ height: `${Math.max(18, (p.ok / Math.max(1, p.total)) * 100)}%` }}
                          title={`${shortTime(p.ts)} · ${p.ok}/${p.total} 在线`}
                        />
                      ))}
                    </div>
                  )}

                  <ul className="node-svc-list">
                    {node.services.map((svc) => (
                      <li key={svc.id} className={`node-svc ${svc.status === "ok" ? "ok" : svc.status === "fail" ? "fail" : "unknown"}`}>
                        <span className="node-svc-status" />
                        <b title={svc.name}>{svc.name}</b>
                        <span className="node-svc-meta">{svc.proto ? svc.proto.toUpperCase() : "—"} {svc.port ?? "—"}</span>
                        <span className="node-svc-lat">{svc.latencyMs != null ? `${svc.latencyMs}ms` : "—"}</span>
                        <span className={`ops-pill ${svc.status === "ok" ? "ok" : svc.status === "fail" ? "bad" : ""}`}>
                          {svc.status === "ok" ? "正常" : svc.status === "fail" ? "异常" : "未知"}
                        </span>
                      </li>
                    ))}
                    {!node.services.length && <li className="muted">该节点未登记服务。</li>}
                  </ul>
                  {node.note && <p className="node-note">{node.note}</p>}
                </article>
              ))}
            </div>

            <div className="patrol-history">
              <div className="patrol-history-head">
                <h3>巡检历史 <small className="muted">最近 {history.length} 轮（每轮约 {nodes?.cadenceLabel ?? "1 天"}）</small></h3>
                <span className="patrol-legend"><i className="ok" />正常<i className="bad" />异常</span>
              </div>
              <div className="patrol-strip">
                {history.map((p, i) => (
                  <span
                    key={`${p.ts}-${i}`}
                    className={`patrol-bar ${p.failed ? "bad" : "ok"}`}
                    title={`${shortTime(p.ts)} · ${p.ok}/${p.total} 在线${p.failed ? ` · ${p.failed} 项异常` : ""}`}
                  />
                ))}
                {!history.length && <span className="muted">尚无巡检历史。</span>}
              </div>
            </div>
          </>
        )}
      </section>

      <div className="ops-layout">
        <section className="ops-card">
          <h2>任务执行情况</h2>
          <div className="ops-stage-list">
            {stageCounts.length === 0 && <p className="muted">暂无流水线内容条目。</p>}
            {stageCounts.map(([stage, count]) => (
              <div key={stage} className="ops-stage">
                <span>{stage}</span>
                <div className="ops-bar"><i style={{ width: `${(count / maxStage) * 100}%` }} /></div>
                <b>{count}</b>
              </div>
            ))}
          </div>
          <h3>阻塞条目 <small className="muted">（{data?.pipeline?.blocked?.length || 0}）</small></h3>
          <ul className="ops-list">
            {(data?.pipeline?.blocked || []).slice(-8).reverse().map((it) => (
              <li key={it.id}>
                <span className="ops-pill warn">{it.blockedBy}</span>
                <span className="ops-list-title" title={it.title}>{it.title || it.id}</span>
              </li>
            ))}
            {!(data?.pipeline?.blocked || []).length && <li className="muted">当前无阻塞条目。</li>}
          </ul>
          <h3>最近流水线</h3>
          <ul className="ops-list">
            {(data?.pipeline?.recent || []).slice(-6).reverse().map((it) => (
              <li key={it.id}>
                <span className="ops-pill">{it.stage}</span>
                <span className="ops-list-title" title={it.title}>{it.title || it.id}</span>
              </li>
            ))}
          </ul>
        </section>

        <section className="ops-card">
          <h2>异常与处置 <small className="muted">（{alerts.length} 条）</small></h2>
          <ul className="ops-alerts">
            {alerts.map((a) => (
              <li key={a.id} className={`ops-alert lv-${a.level}`}>
                <div className="ops-alert-head">
                  <span className="ops-level">{LEVEL_CN[a.level] || a.level}</span>
                  <b>{a.title}</b>
                </div>
                <p>{a.detail}</p>
                <small>{a.source} · {shortTime(a.at)}</small>
                <div className="ops-alert-action">建议：{a.action}</div>
              </li>
            ))}
            {!alerts.length && <li className="muted">当前未发现异常。</li>}
          </ul>

          <h3>恢复运行</h3>
          <div className="ops-actions">
            <button
              type="button"
              className="btn btn-primary"
              disabled={!!busy}
              onClick={() => void recover(
                "patrol",
                undefined,
                "将触发 CEO 巡检：清理陈旧 trace，若无人审批且无在跑任务会派单「全员复工」，可能启动新一轮编排。确认继续？",
              )}
            >
              {busy.startsWith("patrol") ? "执行中…" : "一键恢复运行"}
            </button>
            <button
              type="button"
              className="btn btn-ghost"
              disabled={!!busy}
              onClick={() => void recover("reload")}
            >
              {busy.startsWith("reload") ? "执行中…" : "热加载配置"}
            </button>
          </div>
          <p className="muted ops-hint">
            巡检会按「待审批 → 有任务在跑 → 派单复工」顺序判断；配置热加载校验失败会保留旧值。
          </p>

          <h3>运行断点 <small className="muted">（{breakRuns.length}）</small></h3>
          {breakRuns.length === 0 && <p className="muted">没有停在断点的 trace。</p>}
          {breakRuns.map((r) => (
            <div key={r.traceId} className="ops-approval">
              <div>
                <b>{STATUS_CN[r.status] || r.status} · 停在「{r.stage || "—"}」</b>
                <small>{r.traceId} · 更新于 {shortTime(r.updatedAt)} · 已自动重试 {r.resumeTries || 0} 次</small>
              </div>
              <div className="ops-approval-btns">
                <button className="btn btn-ghost" disabled={!!busy}
                  onClick={() => void recover("resume", r.traceId,
                    `确认从阶段「${r.stage || "断点"}」续跑 ${r.traceId}？续跑会继续调用 AI 员工，可能产生模型费用。`)}>
                  {busy === `resume:${r.traceId}` ? "续跑中…" : "续跑"}
                </button>
              </div>
            </div>
          ))}
          <p className="muted ops-hint">
            断点来自过程库 pipeline_runs：进程重启会留下 interrupted，审批超时留下 timeout；续跑按该阶段快照恢复，不会重跑已完成阶段。
          </p>

          <h3>待处理审批 <small className="muted">（{approvals.length}）</small></h3>
          {approvals.length === 0 && <p className="muted">当前没有 pending 审批单。</p>}
          {approvals.map((a) => (
            <div key={a.id} className="ops-approval">
              <div>
                <b title={a.title}>{a.title || a.action}</b>
                <small>{a.id} · {a.action} · 风险 {a.risk || "—"} · {shortTime(a.createdAt)}</small>
              </div>
              <div className="ops-approval-btns">
                <button className="btn btn-ghost" disabled={!!busy}
                  onClick={() => void recover("approve", a.id, `确认批准「${a.title || a.id}」？`)}>批准</button>
                <button className="btn btn-ghost" disabled={!!busy}
                  onClick={() => void recover("reject", a.id, `确认驳回「${a.title || a.id}」？`)}>驳回</button>
              </div>
            </div>
          ))}
          <p className="muted ops-hint">{data?.actions?.manualOnly}</p>
        </section>
      </div>

      <section className="ops-card ops-video">
        <h2>视频生成环节</h2>
        <div className="ops-services">
          <div className="ops-service">
            <span className="ops-pill ok">主流水线</span>
            <b>om_render / Remotion 出片</b>
            <small>渲染条目 {renders.length} · 失败 {stats.renderFailed ?? "-"}</small>
          </div>
          {services.map((s) => (
            <div key={s.id} className="ops-service">
              <span className={`ops-pill ${s.online ? (s.status === "degraded" ? "warn" : "ok") : "bad"}`}>
                {s.online ? (s.status === "degraded" ? "降级" : "在线") : "离线"}
              </span>
              <b>{s.name}</b>
              <small>{s.url} · {s.jobsNote}</small>
            </div>
          ))}
          {om && (
            <>
              <div className="ops-service om-channel">
                <span className={`ops-pill ${om.cli.available ? "ok" : "bad"}`}>
                  {om.cli.available ? "通道可用" : "通道不可用"}
                </span>
                <b>OpenMontage CLI 渲染通道</b>
                <small
                  className="mono"
                  title={`工作目录 ${om.cli.composerDir} · 入口 ${om.cli.entry}`}
                >
                  npx {omChecks.npx ? "可用" : "缺失"} · 依赖{" "}
                  {omChecks.nodeModules ? "已安装" : "未安装"} · 入口{" "}
                  {omChecks.entry ? "存在" : "缺失"}
                  {!om.cli.available && om.cli.reason ? ` · ${om.cli.reason}` : ""}
                </small>
              </div>
              <a
                className={`ops-service om-channel om-link${om.backlot.online ? "" : " is-standby"}`}
                href="http://192.168.31.206:4750"
                target="_blank"
                rel="noreferrer"
                title={`点击在新窗口打开 Backlot 看板（内网 http://192.168.31.206:4750）`}
                onClick={(e) => {
                  // 跳转时判断访问方式：经域名（外网）访问时无法直达内网看板，给出提示不跳死链
                  const host = window.location.hostname;
                  const lan = /^(192\.168|10\.|172\.(1[6-9]|2\d|3[01])\.|localhost$)/.test(host);
                  if (!lan) {
                    e.preventDefault();
                    setFeedback({
                      ok: false,
                      text: "当前经域名（外网）访问，无法直达内网看板 192.168.31.206:4750；请在内网环境打开运维监控后点击跳转。",
                    });
                  }
                }}
              >
                <span className={`ops-pill ${om.backlot.online ? "ok" : ""}`}>
                  {om.backlot.online ? "看板在线" : "看板待机"}
                </span>
                <b>OpenMontage Backlot 看板 ↗</b>
                <small title={om.backlot.projects?.map((p) => p.name).join("、") || om.backlot.boardUrl}>
                  {om.backlot.boardUrl} · {om.backlot.projectsNote}
                  {om.backlot.online && om.backlot.projects.length > 0 &&
                    `：${om.backlot.projects.slice(0, 3).map((p) => p.name).join("、")}${om.backlot.projects.length > 3 ? " 等" : ""}`}
                </small>
              </a>
            </>
          )}
        </div>

        <h3>生成任务记录 <small className="muted">（{data?.video?.localJobsFile || "media-gen/output/jobs.json"}）</small></h3>
        <div className="table-wrap">
          <table className="table ops-table">
            <thead>
              <tr><th>任务</th><th>类型</th><th>状态</th><th>进度</th><th>创建</th><th>耗时</th><th>说明</th></tr>
            </thead>
            <tbody>
              {jobs.map((j) => (
                <tr key={j.id}>
                  <td className="mono">{j.id}</td>
                  <td>{j.kind === "video" ? "视频" : j.kind === "image" ? "图片" : j.kind}</td>
                  <td><span className={`ops-pill ${j.status === "succeeded" ? "ok" : j.status === "failed" || j.status === "interrupted" ? "bad" : "warn"}`}>
                    {STATUS_CN[j.status] || j.status}</span></td>
                  <td>{j.progress?.step ?? "-"}/{j.progress?.total ?? "-"}</td>
                  <td className="nowrap">{shortTime(j.createdAt)}</td>
                  <td className="nowrap">{j.elapsedSec != null ? `${Math.round(j.elapsedSec)}s` : "—"}</td>
                  <td className="ops-error" title={j.error || j.prompt}>
                    {j.error || j.prompt || j.outputPath || "—"}
                  </td>
                </tr>
              ))}
              {!jobs.length && (
                <tr><td colSpan={7} className="muted">暂无落盘任务记录。</td></tr>
              )}
            </tbody>
          </table>
        </div>

        <h3>待出片内容 <small className="muted">（卡在门禁，共 {stats.blockedTotal ?? 0} 条，展示最近 {pendingRender.length} 条）</small></h3>
        <ul className="ops-list">
          {pendingRender.slice().reverse().map((r) => (
            <li key={r.id}>
              <span className="ops-pill warn">{r.blockedBy || r.stage}</span>
              <span className="ops-list-title" title={r.title}>{r.title || r.id}</span>
            </li>
          ))}
          {!pendingRender.length && <li className="muted">没有卡在门禁的内容。</li>}
        </ul>

        <h3>主流水线出片结果</h3>
        {renders.length === 0 && <p className="muted">当前流水线条目未带出片结果（尚未进入渲染阶段）。</p>}
        <ul className="ops-list">
          {renders.slice(-10).reverse().map((r) => (
            <li key={r.id}>
              <span className={`ops-pill ${r.state === "ok" ? "ok" : r.state === "failed" ? "bad" : "warn"}`}>
                {STATUS_CN[r.state] || r.state}
              </span>
              <span className="ops-list-title" title={r.title}>{r.title || r.id}</span>
              <small className="ops-error">{r.blockedBy || r.error || ""}</small>
            </li>
          ))}
        </ul>
      </section>

      {/* OpenMontage 项目看板（API 代理取数 + 媒体直连内网 Backlot） */}
      <section className="ops-card wide" aria-label="OpenMontage 项目看板">
        <h2>
          OpenMontage 项目看板
          <small className="muted">
            （Backlot 数据经 /api/om/* 代理 · 海报与成片媒体直连 {omBoardUrl}）
          </small>
        </h2>
        {!om?.backlot?.online ? (
          <p className="muted">Backlot 看板服务未运行（systemctl status backlot-board）。</p>
        ) : (
          <div className="om-board">
            {omProjects.map((p) => (
              <article key={p.id} className={`om-proj${omOpenId === p.id ? " is-open" : ""}`}>
                <header
                  className="om-row"
                  role="button"
                  tabIndex={0}
                  onClick={() => toggleOmProject(p.id)}
                  onKeyDown={(e) => e.key === "Enter" && toggleOmProject(p.id)}
                  title="点击展开/收起看板详情"
                >
                  {p.poster ? (
                    <img className="om-poster" src={omPosterSrc(p)} alt="" loading="lazy" />
                  ) : (
                    <span className="om-poster" aria-hidden="true" />
                  )}
                  <span className="om-cell"><b>{p.name}</b></span>
                  <span className="om-cell"><small>{p.pipelineType || "未标工艺"}</small></span>
                  <span className="om-cell">
                    <small>{p.activeStage ? `当前阶段 ${p.activeStage}` : p.live ? "进行中" : "空闲"}</small>
                  </span>
                  <span className="om-cell"><small>渲染 {p.renderCount ?? 0} · 场景 {p.sceneCount ?? 0}</small></span>
                  <span className="om-cell">
                    <span className="om-stage-mini" aria-hidden="true">
                      {p.stageStates.map((s) => (
                        <i key={s.name} className={`om-dot st-${s.status}`} title={`${s.name}: ${s.status}`} />
                      ))}
                    </span>
                  </span>
                  <span className={`ops-pill ${p.live ? "ok" : p.awaitingHuman ? "warn" : ""}`}>
                    {p.awaitingHuman ? "待人工" : p.live ? "进行中" : "空闲"}
                  </span>
                </header>
                {omOpenId === p.id && (
                  <div className="om-detail">
                    {omDetailLoading && <p className="muted">看板状态加载中…</p>}
                    {!omDetailLoading && omDetailErr && <p className="ops-error">{omDetailErr}</p>}
                    {!omDetailLoading && !omDetailErr && omDetail?.stages?.length ? (
                      <>
                        <div className="om-stage-rail">
                          {omDetail.stages.map((s) => (
                            <div key={s.name} className={`om-stage st-${s.status}`} title={s.error || s.status}>
                              <i aria-hidden="true" />
                              <span>{s.name}</span>
                              {s.status === "awaiting_human" && <small>待人工</small>}
                              {s.error && <small className="ops-error">{String(s.error).slice(0, 40)}</small>}
                            </div>
                          ))}
                        </div>
                        <ul className="om-renders">
                          {(omDetail.media?.renders || []).slice(0, 8).map((r) => (
                            <li key={r.path}>
                              <a
                                href={omMediaHref(p.id, r.path)}
                                target="_blank"
                                rel="noreferrer"
                                title={lanAccess ? "内网直连 Backlot 播放" : "经 workbench 代理播放（域名访问）"}
                              >
                                {r.path.split("/").pop()}
                              </a>
                              <small className="muted">{r.size ? fmtBytes(r.size) : ""}</small>
                            </li>
                          ))}
                          {!(omDetail.media?.renders || []).length && (
                            <li className="muted">暂无成片渲染。</li>
                          )}
                        </ul>
                      </>
                    ) : null}
                    {!omDetailLoading && !omDetailErr && omDetail && !omDetail.stages?.length && (
                      <p className="muted">该项目暂无流水线看板状态。</p>
                    )}
                  </div>
                )}
              </article>
            ))}
            {!omProjects.length && <p className="muted">看板暂无项目。</p>}
          </div>
        )}
      </section>

      {/* ComfyUI 节点监控（system_stats / queue / history） */}
      <section className="ops-card wide" aria-label="ComfyUI 节点监控">
        <h2>
          ComfyUI 节点
          <small className="muted">（192.168.21.157 · 出图 :8188 · 视频 :8189 · 素材补齐链路依赖）</small>
        </h2>
        <div className="om-board">
          {comfyNodes.map((n) => (
            <article key={n.id} className="om-proj">
              <header className="om-row comfy-cols">
                <span className={`ops-pill ${n.online ? "ok" : "bad"}`}>{n.online ? "在线" : "离线"}</span>
                <span className="om-cell">
                  <b>
                    {n.name} <small className="mono">:{n.id}</small>
                  </b>
                  <small className="mono">ComfyUI {n.version || "—"}</small>
                </span>
                <span className="om-cell">
                  <small>
                    {n.online
                      ? `${n.device?.name || "GPU"} · 显存 ${fmtBytes(n.device?.vramFree)}/` +
                        `${fmtBytes(n.device?.vramTotal)} · 内存 ${fmtBytes(n.ramFree)}/${fmtBytes(n.ramTotal)}`
                      : n.error || "连接失败"}
                  </small>
                </span>
                <span className="ops-pill warn">
                  {n.online ? `${n.queue?.running ?? 0} 运行 / ${n.queue?.pending ?? 0} 排队` : "—"}
                </span>
              </header>
              {n.online && (n.running || []).length > 0 && (
                <div className="om-detail comfy-running">
                  {(n.running || []).map((t) => {
                    const pct = t.progress?.pct ?? 0;
                    return (
                      <details key={t.id} className="comfy-run" open={(n.running || []).length === 1}>
                        <summary>
                          <span className="mono">#{t.id.slice(0, 8)}</span>
                          <span className="ops-pill ok">执行中</span>
                          <span className="comfy-progress" aria-hidden="true">
                            <i style={{ width: `${pct}%` }} />
                          </span>
                          <span className="muted">
                            {pct}% · 已执行 {fmtElapsed(t.elapsed)}
                            {t.progress?.node ? ` · 节点 ${t.progress.node}` : ""}
                            {t.model ? ` · ${t.model}` : ""}
                            {t.steps != null ? ` · ${t.steps} 步` : ""}
                          </span>
                        </summary>
                        <div className="comfy-run-body">
                          {t.progress?.preview && (
                            <img
                              className="comfy-preview"
                              src={`/api/comfy/preview/${n.id}?t=${previewTick}`}
                              alt="执行中阶段性画面"
                              loading="lazy"
                            />
                          )}
                          {t.progress?.max ? (
                            <small className="muted">
                              当前节点 {t.progress.node || "—"}：{t.progress.value}/{t.progress.max}（{pct}%）
                            </small>
                          ) : null}
                          {t.prompt && <p className="comfy-prompt">{t.prompt}</p>}
                          <small className="muted">
                            graph 节点 {t.nodes} 个：{(t.types || []).join(" → ")}
                          </small>
                        </div>
                      </details>
                    );
                  })}
                  {(n.pending || []).length > 0 && (
                    <div className="comfy-pend">
                      {(n.pending || []).map((t) => (
                        <small key={t.id} className="muted mono" title={t.prompt || ""}>
                          待执行 #{t.id.slice(0, 8)}{t.model ? ` · ${t.model}` : ""}
                        </small>
                      ))}
                      {(n.queue?.pending ?? 0) > (n.pending || []).length && (
                        <small className="muted">
                          …另有 {(n.queue?.pending ?? 0) - (n.pending || []).length} 条排队
                        </small>
                      )}
                    </div>
                  )}
                </div>
              )}
              {n.online && (n.recent || []).length > 0 && (
                <div className="om-detail">
                  <ul className="om-renders">
                    {n.recent!.map((r) => (
                      <li key={r.id} className="comfy-task">
                        <span className="mono">#{r.id}</span>
                        <span className={`ops-pill ${r.status === "success" ? "ok" : r.status === "error" ? "bad" : "warn"}`}>
                          {r.status || "unknown"}
                        </span>
                        <small className="muted">输出 {r.outputs} 项</small>
                        <div className="comfy-files">
                          {(r.files || []).map((f, i) => {
                            const url = comfyViewUrl(n.id, f);
                            return f.kind === "image" ? (
                              <a key={i} href={url} target="_blank" rel="noreferrer" title={`查看 ${f.filename}`}>
                                <img
                                  className="comfy-thumb"
                                  src={url}
                                  alt={f.filename}
                                  loading="lazy"
                                />
                              </a>
                            ) : (
                              <a key={i} className="comfy-file" href={url} target="_blank" rel="noreferrer">
                                {f.kind === "video" ? "▶ " : f.kind === "audio" ? "♪ " : ""}{f.filename}
                              </a>
                            );
                          })}
                          {!(r.files || []).length && <small className="muted">无可展示产出物</small>}
                        </div>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </article>
          ))}
          {!comfyNodes.length && <p className="muted">未配置 ComfyUI 节点。</p>}
        </div>
      </section>

      <section className="ins-sources">
        <h2>口径说明</h2>
        <ul>{(data?.notes || []).map((n, i) => <li key={i}>{n}</li>)}</ul>
      </section>
    </div>
  );
}
