import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { appRoot } from "../appRoot";
import type { Agent, Approval, OpcState, Work } from "../types";

// 公网挂在 /workbench/app（无尾斜杠）下：用 appRoot() 统一推导，避免算成 "/"

const STATUS_TEXT: Record<string, string> = {
  working: "执行中",
  meeting: "会议中",
  done: "已交付",
  idle: "待命",
};

const PROJECT_FALLBACK: Record<string, { name: string; color: string }> = {
  wenren: { name: "产品一组", color: "#2563EB" },
  gou: { name: "产品二组", color: "#EA580C" },
  tongxinyuan: { name: "产品三组", color: "#7C3AED" },
};
const PROJECT_ORDER = ["wenren", "gou", "tongxinyuan"];
// 管理层：CEO / CCO / CTO + 小秘书
const MGMT_IDS = ["ceo", "cco", "cto", "secretary"];
// 老板不占工位
const FLOOR_HIDDEN = new Set(["boss"]);

type WorkFacets = {
  total: number;
  byStatus: Record<string, number>;
  byProject: Record<string, number>;
  /** 看板 KPI 的全量计数，与 ?metric= 下钻同口径（老服务可能没有，前端有回退） */
  byMetric?: Record<string, number>;
  withFinal: number;
  withReview: number;
};
type WorksResp = { ok: boolean; total: number; items: Work[]; facets?: WorkFacets };
type InspirationResp = {
  ok: boolean;
  counts: Record<string, number>;
  sources?: Record<string, number>;
};
type OpsService = { id: string; name: string; online: boolean; status?: string };
type OpsResp = {
  ok: boolean;
  generatedAt?: string;
  service?: { ok: boolean; uptimeSec: number; engine?: string; hermes?: Record<string, number | string> };
  pipeline?: {
    stageCounts?: Record<string, number>;
    blocked?: { id: string; title: string; stage: string; blockedBy: string }[];
  };
  video?: {
    services?: OpsService[];
    localJobs?: { id: string; status: string; kind?: string }[];
    pipelineRender?: { id: string; title: string; stage: string; state: string }[];
    pendingRender?: { id: string; title: string; stage: string; blockedBy: string }[];
  };
  alerts?: { id: string; level: string; title: string; detail: string; source?: string }[];
};
/* 加工厂流水线（出厂后流程监控用） */
type FactoryProduct = {
  itemId: string;
  traceId: string;
  serialNo: string;
  title: string;
  workshopNo: string;
  craftName: string;
  decidedAt: string;
  shippedAt: string;
  run: { status: string; stage: string; stageIndex: number; updatedAt: string; closedAt: string };
};
type FactoryResp = { ok: boolean; products: FactoryProduct[] };

async function apiGet<T>(url: string): Promise<T> {
  const res = await fetch(url, { credentials: "include" });
  if (res.status === 401) {
    window.location.assign(`${appRoot()}app/login`);
    throw new Error("unauthorized");
  }
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as T;
}

function fmtUptime(sec?: number): string {
  if (!sec || sec < 0) return "-";
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  if (d) return `${d} 天 ${h} 小时`;
  if (h) return `${h} 小时 ${m} 分`;
  return `${m} 分钟`;
}

function shortTime(value?: string): string {
  return value ? value.replace("T", " ").slice(5, 16) : "-";
}

function daysSince(value?: string): number {
  const t = Date.parse(value || "");
  if (!t) return 0;
  return Math.floor((Date.now() - t) / 86400000);
}

// 头像等静态资源在「服务根」，公网需要带 /workbench 前缀。
// 注意：公网 nginx 的 sub_filter 会把接口 JSON 里的 "/avatars/..." 也改写成
// "/workbench/avatars/..."，这里必须先判重，否则会变成 /workbench/workbench/...
function assetUrl(path?: string): string {
  if (!path) return "";
  if (!path.startsWith("/")) return path;
  const prefix = appRoot().replace(/\/$/, "");
  if (!prefix) return path;
  if (path === prefix || path.startsWith(`${prefix}/`)) return path;
  return `${prefix}${path}`;
}

// 应用构建产物（dist/assets）里的资源：相对「应用根」，公网同样要补 /workbench 前缀。
// 缩略图放在这里（immutable 长缓存），不动后端的 /avatars 路由。
function appAssetUrl(path: string): string {
  const prefix = appRoot().replace(/\/$/, "");
  return `${prefix}/app/${path.replace(/^\//, "")}`;
}

// 岗位职责：短句，控制在 7-8 个汉字，避免把工位撑开
function dutyFor(role: string, scope?: string): string {
  const r = role || "";
  if (/秘书/.test(r)) return "日程与会议协调";
  if (/首席创意|创意官|CCO/i.test(r)) return "创意与风格把控";
  if (/CEO|首席执行官/i.test(r)) return "统筹经营与决策";
  if (/CTO|技术总监/i.test(r)) return "技术与系统稳定";
  if (/产品经理/.test(r)) return "选题与产线推进";
  if (/文案/.test(r)) return "文案撰写与把关";
  if (/视频/.test(r)) return "分镜剪辑与成片";
  if (/发布|运营/.test(r)) return "发布排期与监控";
  if (/审核/.test(r)) return "内容审核与合规";
  if (/热点|采集/.test(r)) return "热点追踪与采集";
  if (/知识库/.test(r)) return "知识沉淀与检索";
  if (scope) return scope.length > 8 ? `${scope.slice(0, 8)}…` : scope;
  return "协同与支持";
}

// 按岗位给工位做差异化装饰
type DeskRole = { key: string; label: string };

function deskRole(role: string, isMgmt: boolean): DeskRole {
  const r = role || "";
  if (isMgmt) return { key: "lead", label: "管理" };
  if (/视频|剪辑|分镜|渲染|摄影|摄像|拍摄/.test(r)) return { key: "video", label: "视频" };
  if (/设计|美术|视觉|ui|ux/i.test(r)) return { key: "design", label: "设计" };
  if (/技术|工程|开发|运维|数据|算法|后端|前端/.test(r)) return { key: "tech", label: "技术" };
  if (/运营|发布|增长|市场|渠道|投放/.test(r)) return { key: "ops", label: "运营" };
  if (/创意|文案|选题|策划|灵感|编辑|编剧/.test(r)) return { key: "creative", label: "创意" };
  return { key: "support", label: "支撑" };
}

// 工作状态图标：执行中 / 会议中 / 已交付 / 待命
function StatusIcon({ status }: { status: string }) {
  const base = {
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 1.9,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
  };
  if (status === "working") {
    return <svg {...base}><path d="M3 12h4l2.5-7 4 14L16 12h5" /></svg>;
  }
  if (status === "meeting") {
    return (
      <svg {...base}>
        <path d="M20 12a7 7 0 0 1-7 7H8l-4 3v-4.6A7 7 0 1 1 20 12Z" />
        <path d="M9 11h.01M12.5 11h.01M16 11h.01" />
      </svg>
    );
  }
  if (status === "done") {
    return <svg {...base}><circle cx="12" cy="12" r="8.5" /><path d="m8.5 12 2.5 2.5 4.5-5" /></svg>;
  }
  return (
    <svg {...base}>
      <path d="M5 9h11v6a4 4 0 0 1-4 4H9a4 4 0 0 1-4-4V9Z" />
      <path d="M16 10h1.5a2.5 2.5 0 0 1 0 5H16" />
      <path d="M8 5.5c0 1-1 1.5-1 2.8M11.5 5.5c0 1-1 1.5-1 2.8" />
    </svg>
  );
}

// 短视频架构原则（依据 ep2/ep3 制作记录里的口播时间轴与固定镜头结构）
const VIDEO_PRINCIPLES = [
  { t: "口播先行", d: "先定语音时间轴，画面跟着语音走，避免字幕与口播错位。" },
  { t: "3 秒钩子", d: "开头必须先抓住注意力，再进入正题。" },
  { t: "固定镜头结构", d: "按秒切分镜头（如 0–4 / 4–14 …），先定结构再填内容。" },
  { t: "单点强节奏", d: "一条视频只讲清一个点，节奏紧凑、信息不堆叠。" },
];

export function HomePage() {
  const [state, setState] = useState<OpcState | null>(null);
  const [works, setWorks] = useState<WorksResp | null>(null);
  const [ins, setIns] = useState<InspirationResp | null>(null);
  const [ops, setOps] = useState<OpsResp | null>(null);
  const [factory, setFactory] = useState<FactoryResp | null>(null);
  const [error, setError] = useState("");
  const [approvalMsg, setApprovalMsg] = useState("");
  // 音效开关持久化：刷新后保持上次选择（默认开）
  const [soundOn, setSoundOn] = useState(() => {
    try {
      return window.localStorage.getItem("floor-sound") !== "0";
    } catch {
      return true;
    }
  });
  const audioRef = useRef<AudioContext | null>(null);
  const lastHoverRef = useRef(0);

  // 浏览器要求先有用户手势才能播音频：首次点击/触摸时解锁
  useEffect(() => {
    const unlock = () => {
      try {
        if (!audioRef.current) {
          const Ctor = window.AudioContext
            || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
          if (Ctor) audioRef.current = new Ctor();
        }
        void audioRef.current?.resume();
      } catch {
        /* 不支持音频时静默降级 */
      }
      window.removeEventListener("pointerdown", unlock);
    };
    window.addEventListener("pointerdown", unlock);
    return () => window.removeEventListener("pointerdown", unlock);
  }, []);

  // 悬停工位时的轻提示音（很短、音量很低，可一键关闭）
  const playHover = useCallback(() => {
    if (!soundOn) return;
    const now = performance.now();
    if (now - lastHoverRef.current < 140) return;
    lastHoverRef.current = now;
    try {
      if (!audioRef.current) {
        const Ctor = window.AudioContext
          || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
        if (!Ctor) return;
        audioRef.current = new Ctor();
      }
      const ctx = audioRef.current;
      if (ctx.state === "suspended") void ctx.resume();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      const t = ctx.currentTime;
      osc.type = "sine";
      osc.frequency.setValueAtTime(660, t);
      osc.frequency.exponentialRampToValueAtTime(880, t + 0.12);
      gain.gain.setValueAtTime(0.0001, t);
      gain.gain.exponentialRampToValueAtTime(0.035, t + 0.012);
      gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.17);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(t);
      osc.stop(t + 0.19);
    } catch {
      /* 忽略音频异常 */
    }
  }, [soundOn]);

  const loadState = useCallback(() => {
    apiGet<OpcState>("/api/state").then(setState).catch((e) => setError(String(e?.message || e)));
  }, []);
  const loadWorks = useCallback(() => {
    apiGet<WorksResp>("/api/works?size=100").then(setWorks).catch(() => undefined);
  }, []);
  const loadIns = useCallback(() => {
    apiGet<InspirationResp>("/api/inspiration").then(setIns).catch(() => undefined);
  }, []);
  const loadOps = useCallback(() => {
    apiGet<OpsResp>("/api/ops").then(setOps).catch(() => undefined);
  }, []);
  const loadFactory = useCallback(() => {
    apiGet<FactoryResp>("/api/factory").then(setFactory).catch(() => undefined);
  }, []);

  useEffect(() => {
    loadState();
    loadWorks();
    loadIns();
    loadOps();
    loadFactory();
    const t1 = window.setInterval(loadState, 10000);
    const t2 = window.setInterval(loadWorks, 30000);
    const t3 = window.setInterval(loadIns, 60000);
    const t4 = window.setInterval(loadOps, 15000);
    const t5 = window.setInterval(loadFactory, 10000);
    return () => {
      window.clearInterval(t1);
      window.clearInterval(t2);
      window.clearInterval(t3);
      window.clearInterval(t4);
      window.clearInterval(t5);
    };
  }, [loadState, loadWorks, loadIns, loadOps, loadFactory]);

  const agents = state?.agents ?? [];
  // 老板不占工位，工位图与在岗统计都排除
  const floorAgents = useMemo(() => agents.filter((a) => !FLOOR_HIDDEN.has(a.id)), [agents]);
  const items = works?.items ?? [];
  const facets = works?.facets;
  const byStatus = facets?.byStatus ?? {};

  const projName = (id?: string) =>
    state?.projects?.find((p) => p.id === id)?.name || PROJECT_FALLBACK[id || ""]?.name || "中台";
  const projColor = (id?: string) =>
    state?.projects?.find((p) => p.id === id)?.color || PROJECT_FALLBACK[id || ""]?.color || "#6B7280";

  // 本地日期（YYYY-MM-DD）。不能用 toISOString()——那是 UTC 日期，
  // +08:00 时区每天的 0-8 点会把「今天」算成昨天，当天出厂/完成等按日统计全为 0。
  const today = new Date().toLocaleDateString("sv-SE");

  // 指标统一用工厂口径（与加工厂/成品仓库一致的生命周期）：
  // 进厂=CCO 审批发流水号 → 生产中 → 质检审核通过出厂
  const metrics = useMemo(() => {
    // 优先用后端 byMetric（全量、与下钻同一套判断）；老服务没这个字段时退回原有前端算法
    const bm = facets?.byMetric;
    const totalWorks = facets?.total ?? items.length;
    const doing = bm?.doing ?? byStatus["生产中"] ?? 0;
    const shipped = bm?.shipped ?? byStatus["已出厂"] ?? 0;
    const completed = byStatus["已完工"] ?? 0;
    const interrupted = bm?.interrupted ?? byStatus["已中断"] ?? 0;
    const doneToday = bm?.today ?? items.filter(
      (w) => (w.shippedAt || "").slice(0, 10) === today,
    ).length;
    const failing = bm?.failing ?? items.filter(
      (w) => w.statusKey === "interrupted"
        || w.reviewPass === false
        || (w.statusKey === "doing" && w.completeness < 50 && daysSince(w.updatedAt) >= 7),
    ).length;
    return { totalWorks, doing, shipped, completed, interrupted, doneToday, failing };
  }, [facets, byStatus, items, today]);

  // 热门/上线表现：已出厂优先，按质检结论 → 完整度 → 出厂时间
  const hotWorks = useMemo(() => {
    const pool = items.filter((w) => w.statusKey === "shipped");
    const base = pool.length ? pool : items;
    return [...base]
      .sort((a, b) =>
        (Number(b.reviewPass === true) - Number(a.reviewPass === true))
        || String(b.shippedAt || b.updatedAt).localeCompare(String(a.shippedAt || a.updatedAt)))
      .slice(0, 5);
  }, [items]);

  // 滞销/受阻：流水中断、质检未通过、长期停滞
  const blockedWorks = useMemo(() => {
    const rows = items
      .map((w) => {
        let reason = "";
        if (w.statusKey === "interrupted") reason = "流水中断";
        else if (w.reviewPass === false) reason = "质检未通过";
        else if (w.statusKey === "doing" && w.completeness < 50 && daysSince(w.updatedAt) >= 7) {
          reason = `停滞 ${daysSince(w.updatedAt)} 天`;
        }
        return reason ? { w, reason } : null;
      })
      .filter((x): x is { w: Work; reason: string } => x !== null);
    return rows.slice(0, 5);
  }, [items]);

  // 出厂后流程：发布审批（老板拍板）→ 发布 → 知识归档 → 汇报
  const POST_STAGES = [
    { id: "publish_approval", label: "发布审批" },
    { id: "release", label: "发布" },
    { id: "archive", label: "知识归档" },
    { id: "report", label: "汇报生成" },
  ];
  const POST_STATUS_TEXT: Record<string, string> = {
    running: "进行中", completed: "已完成", interrupted: "已中断", timeout: "审批超时",
    aborted: "已停止", error: "编排异常", blocked: "已阻断", rejected: "已驳回", incomplete: "未收口",
  };
  const shippedProducts = useMemo(
    () => (factory?.products ?? []).filter((p) => p.shippedAt),
    [factory],
  );
  const pendingTraceIds = useMemo(
    () => new Set((state?.approvals ?? [])
      .filter((a) => a.status === "pending")
      .map((a) => String((a as unknown as { traceId?: string }).traceId || ""))),
    [state],
  );
  const postStateOf = (p: FactoryProduct): { label: string; tone: "ok" | "boss" | "doing" | "stuck"; stepIdx: number } => {
    const stage = p.run?.stage || "";
    const status = p.run?.status || "";
    const idx = POST_STAGES.findIndex((s) => s.id === stage);
    const at = (i: number) => POST_STAGES[i]?.label || stage || "出厂";
    if (status === "completed") return { label: "全流程完成", tone: "ok", stepIdx: POST_STAGES.length - 1 };
    if (status === "running") {
      if (stage === "publish_approval") {
        return pendingTraceIds.has(p.traceId)
          ? { label: "发布审批 · 待老板拍板", tone: "boss", stepIdx: 0 }
          : { label: "发布审批 · 审批单开启中", tone: "doing", stepIdx: 0 };
      }
      return { label: `${at(Math.max(0, idx))} · 进行中`, tone: "doing", stepIdx: Math.max(0, idx) };
    }
    return {
      label: `卡在「${at(Math.max(0, idx))}」· ${POST_STATUS_TEXT[status] || status || "状态未知"}`,
      tone: "stuck",
      stepIdx: Math.max(0, idx),
    };
  };

  // 创作漏斗与工厂生命周期对齐：创意池 → CCO 审批进厂 → 生产中 → 已出厂
  // 每一段也可点，落到对应的素材/作品清单，避免只剩一个孤零零的数字
  const funnel = useMemo(() => [
    { key: "idea", label: "需求池", value: ins?.counts?.total ?? 0, hint: "公开需求 / 素材", to: "/materials?tab=idea" },
    { key: "entered", label: "受理审批", value: facets?.total ?? 0, hint: "受理并编号", to: "/works" },
    { key: "doing", label: "处理中", value: metrics.doing, hint: "在制加工任务", to: "/works?metric=doing" },
    { key: "shipped", label: "已交付", value: metrics.shipped, hint: "质检通过", to: "/works?metric=shipped&view=grid" },
  ], [ins, facets, metrics.doing, metrics.shipped]);

  const people = useMemo(() => {
    // 管理层固定顺序：CEO / CCO / CTO，小秘书单独放最右侧
    const mgmtOrder = ["ceo", "cco", "cto"];
    const mgmt = floorAgents
      .filter((a) => MGMT_IDS.includes(a.id))
      .sort((a, b) => {
        const ia = mgmtOrder.indexOf(a.id);
        const ib = mgmtOrder.indexOf(b.id);
        return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
      });
    const mid: Agent[] = [];
    const byProj = new Map<string, Agent[]>();
    for (const a of floorAgents) {
      if (MGMT_IDS.includes(a.id)) continue;
      if (a.projectId && PROJECT_ORDER.includes(a.projectId)) {
        const arr = byProj.get(a.projectId) ?? [];
        arr.push(a);
        byProj.set(a.projectId, arr);
      } else {
        mid.push(a);
      }
    }
    const groups: { key: string; name: string; color: string; members: Agent[] }[] = [
      { key: "mgmt", name: "管理层", color: "#4F46E5", members: mgmt },
      ...PROJECT_ORDER.filter((p) => (byProj.get(p) ?? []).length)
        .map((p) => ({ key: p, name: projName(p), color: projColor(p), members: byProj.get(p) ?? [] })),
    ];
    if (mid.length) groups.push({ key: "mid", name: "中台支撑", color: "#6B7280", members: mid });
    return groups;
  }, [floorAgents, state]);

  const statusSummary = useMemo(() => {
    const c: Record<string, number> = { working: 0, meeting: 0, idle: 0, done: 0 };
    for (const a of floorAgents) c[a.status || "idle"] = (c[a.status || "idle"] ?? 0) + 1;
    return c;
  }, [floorAgents]);

  const pending = (state?.approvals ?? []).filter((a) => a.status === "pending");
  const opsService = ops?.service;
  const opsVideo = ops?.video;
  const onlineServices = (opsVideo?.services ?? []).filter((s) => s.online).length;
  const totalServices = (opsVideo?.services ?? []).length;
  const runningJobs = (opsVideo?.localJobs ?? []).filter(
    (j) => /run|process|queue|pending/i.test(j.status || ""),
  ).length;
  const pendingRender = opsVideo?.pendingRender?.length ?? 0;
  const alerts = (ops?.alerts ?? []).slice(0, 3);

  const decide = async (approval: Approval, decision: "approve" | "reject") => {
    setApprovalMsg("");
    try {
      const res = await fetch(`/api/approvals/${approval.id}`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision }),
      });
      if (res.status === 401) {
        window.location.assign(`${appRoot()}app/login`);
        return;
      }
      const json = await res.json().catch(() => ({}));
      if (!res.ok) {
        setApprovalMsg(String(json?.reason || json?.error || `HTTP ${res.status}`));
        return;
      }
      setApprovalMsg(decision === "approve" ? "已通过" : "已驳回");
      loadState();
    } catch (e: any) {
      setApprovalMsg(String(e?.message || e));
    }
  };

  // 每个数字都带下钻地址：口径由后端 metric 复用同一套判断，点进去看到的清单就是这里统计出的那批作品。
  // 成片类（总数/当天出厂/已出厂）默认走缩略图，其余默认列表，用户仍可在成品仓库页自由切换。
  const kpis = [
    { key: "total", label: "成品产出", value: metrics.totalWorks, hint: `${facets?.withFinal ?? 0} 件已交付`, tone: "", to: "/works?view=grid" },
    { key: "done", label: "当天交付", value: metrics.doneToday, hint: "今天质检通过", tone: "ok", to: "/works?metric=today&view=grid" },
    { key: "doing", label: "处理中", value: metrics.doing, hint: "在制加工任务", tone: "", to: "/works?metric=doing" },
    { key: "shipped", label: "已交付", value: metrics.shipped, hint: "质检通过", tone: "ok", to: "/works?metric=shipped&view=grid" },
    { key: "interrupted", label: "已中断", value: metrics.interrupted, hint: "待续跑/处理", tone: "warn", to: "/works?metric=interrupted" },
    { key: "failing", label: "受阻 / 积压", value: metrics.failing, hint: "中断/未过审/停滞", tone: "danger", to: "/works?metric=failing" },
  ];

  return (
    <section className="page ceo">
      <div className="page-head">
        <div>
          <h1>加工厂总览</h1>
          <p className="muted home-sub">从知识库取素材 → 视频 / 图片 / 图文加工 → 成品出库，一屏看住整条产线</p>
        </div>
        <span className="muted nowrap">
          {state?.serverTime ? `服务器时间 ${state.serverTime.replace("T", " ").slice(0, 19)}` : "连接中…"}
        </span>
      </div>

      {error && <div className="banner error-banner">状态加载失败：{error}</div>}

      {/* 0. 主流程带：取料 → 加工 → 出库，每一步都是一个入口 */}
      <div className="factory-flow">
        <Link to="/knowledge" className="factory-flow-step">
          <span className="factory-flow-no">1</span>
          <span className="factory-flow-body">
            <b className="factory-flow-title">取料 · 知识库素材</b>
            <span className="factory-flow-desc">从知识库与素材库挑图片、视频、文案与案例，按评分入池待用。</span>
            <span className="factory-flow-tag">去知识库 →</span>
          </span>
        </Link>
        <Link to="/factory" className="factory-flow-step">
          <span className="factory-flow-no">2</span>
          <span className="factory-flow-body">
            <b className="factory-flow-title">加工 · 短视频 / 图文</b>
            <span className="factory-flow-desc">按车间工艺把素材做成短视频、图卡、长图与图文稿，模板可复用。</span>
            <span className="factory-flow-tag">进加工车间 →</span>
          </span>
        </Link>
        <Link to="/works" className="factory-flow-step">
          <span className="factory-flow-no">3</span>
          <span className="factory-flow-body">
            <b className="factory-flow-title">出库 · 成品仓库</b>
            <span className="factory-flow-desc">质检通过的成品统一归档，可下载、可二次加工或再出片。</span>
            <span className="factory-flow-tag">看成品 →</span>
          </span>
        </Link>
      </div>

      {/* 0. 待我拍板：列表置顶，没有待审批就不占位置 */}
      {pending.length > 0 && (
        <section className="card ceo-block approval-top">
          <div className="block-head">
            <div>
              <h2>待我拍板</h2>
              <p className="muted">开工 / 发布 / 对外动作必须人工拍板</p>
            </div>
            <span className="pill-count">{pending.length} 待审批</span>
          </div>
          {approvalMsg && <p className="muted">{approvalMsg}</p>}
          <div className="approval-list">
            {pending.slice(-3).reverse().map((approval) => (
              <div key={approval.id} className="approval-card">
                <h3>{approval.title || approval.action || approval.id}</h3>
                <div className="approval-line">
                  风险：{approval.risk || "-"} · 动作：{approval.action || "-"} · 内容 {(approval.items || []).length} 条
                </div>
                <div className="approval-actions">
                  <button type="button" className="btn btn-ok" onClick={() => decide(approval, "approve")}>
                    {approval.action === "publish.execute" ? "通过并发布" : "通过并开工"}
                  </button>
                  <button type="button" className="btn btn-ghost" onClick={() => decide(approval, "reject")}>
                    驳回
                  </button>
                </div>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* 1. 运营指标：每个数字都是入口，点开看对应作品清单（列表/缩略图可切换） */}
      <div className="ceo-kpis">
        {kpis.map((k) => (
          <Link
            key={k.key}
            to={k.to}
            className={`ceo-kpi ceo-kpi-link${k.tone ? ` ceo-kpi-${k.tone}` : ""}`}
            title={`查看「${k.label}」的 ${k.value} 件产出明细`}
          >
            <span className="ceo-kpi-label">{k.label}</span>
            <b className="ceo-kpi-value">{k.value}</b>
            <span className="ceo-kpi-hint">{k.hint}</span>
          </Link>
        ))}
      </div>

      {/* 1.5 GEO / A2A 专用入口：双引擎体检与验收矩阵，独立工程 MetaHubGeo */}
      <Link
        to="/geohub"
        className="card ceo-block"
        style={{ display: "flex", alignItems: "center", gap: 16, textDecoration: "none", marginTop: 14 }}
      >
        <span
          style={{
            width: 46,
            height: 46,
            borderRadius: 12,
            display: "grid",
            placeItems: "center",
            background: "linear-gradient(135deg,#2f6bff,#7a4dff)",
            color: "#fff",
            fontWeight: 700,
            fontSize: 12,
            letterSpacing: 0.5,
            flex: "none",
          }}
        >
          GEO
        </span>
        <span style={{ flex: 1, minWidth: 0 }}>
          <b style={{ display: "block", fontSize: 16 }}>GEO / A2A 可见性中枢</b>
          <span className="muted" style={{ display: "block", fontSize: 13, marginTop: 3 }}>
            AVC 全站取证 × Canonry 16 因子 × 实时探针，一屏出验收矩阵与修复队列
          </span>
        </span>
        <span className="pill-count">进入 →</span>
      </Link>

      {/* 2. 成品产出表现 */}
      <div className="ceo-grid-2">
        <section className="card ceo-block">
          <div className="block-head">
            <div>
              <h2>热门成品 · 交付表现</h2>
              <p className="muted">已交付产出按质检结论与交付时间排序</p>
            </div>
            <Link to="/works" className="ceo-more">成品仓库 →</Link>
          </div>
          {hotWorks.length === 0 ? (
            <p className="muted">暂无已交付产出，流水线质检通过后转入这里。</p>
          ) : (
            <div className="ceo-list">
              {hotWorks.map((w, i) => (
                <div key={w.id} className="ceo-row">
                  <span className="ceo-rank">{i + 1}</span>
                  <div className="ceo-row-main">
                    <div className="ceo-row-title">{w.title}</div>
                    <div className="ceo-row-sub">
                      <span className="ceo-dot" style={{ background: projColor(w.projectId) }} />
                      {w.projectName} · {w.workshopNo ? `${w.workshopNo}号车间 · ${w.craftName}` : w.stageName}
                      {w.shippedAt ? ` · 交付 ${shortTime(w.shippedAt)}` : ""}
                    </div>
                  </div>
                  <span className={`ceo-pill${w.reviewPass === true ? " is-ok" : ""}`}>
                    {w.reviewPass === true ? "质检通过" : w.reviewPass === false ? "未通过" : "已交付"}
                  </span>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="card ceo-block">
          <div className="block-head">
            <div>
              <h2>受阻 / 积压产出</h2>
              <p className="muted">流水中断、质检未通过、或处理长期停滞</p>
            </div>
            <Link to="/works" className="ceo-more">全部 →</Link>
          </div>
          {blockedWorks.length === 0 ? (
            <p className="muted">当前没有受阻产出，产线通畅。</p>
          ) : (
            <div className="ceo-list">
              {blockedWorks.map(({ w, reason }) => (
                <div key={w.id} className="ceo-row">
                  <span className="ceo-rank ceo-rank-warn">!</span>
                  <div className="ceo-row-main">
                    <div className="ceo-row-title">{w.title}</div>
                    <div className="ceo-row-sub">
                      <span className="ceo-dot" style={{ background: projColor(w.projectId) }} />
                      {w.projectName} · {w.stageName} · 更新 {shortTime(w.updatedAt)}
                    </div>
                  </div>
                  <span className="ceo-pill is-danger">{reason}</span>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>

      {/* 3. 加工产线 */}
      <section className="card ceo-block">
        <div className="block-head">
          <div>
            <h2>加工产线</h2>
            <p className="muted">需求池 → 受理审批 → 处理中 → 已交付 的当前分布（与加工厂一致）</p>
          </div>
          <span className="pill-count">共 {metrics.totalWorks} 件在管</span>
        </div>
        <div className="ceo-funnel">
          {funnel.map((s, i) => (
            <Link key={s.key} to={s.to} className="ceo-stage" title={`查看「${s.label}」明细`}>
              <span className="ceo-stage-label">{s.label}</span>
              <b className="ceo-stage-value">{s.value}</b>
              {s.hint && <span className="ceo-stage-hint">{s.hint}</span>}
              {i < funnel.length - 1 && <span className="ceo-stage-arrow" aria-hidden="true">›</span>}
            </Link>
          ))}
        </div>

        <div className="ceo-principle">
          <div className="ceo-principle-head">
            <h3>短视频架构确定原则</h3>
            <Link to="/knowledge" className="ceo-more">知识库 →</Link>
          </div>
          <div className="ceo-principle-grid">
            {VIDEO_PRINCIPLES.map((p) => (
              <div key={p.t} className="ceo-principle-item">
                <b>{p.t}</b>
                <span>{p.d}</span>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* 4. 工位图：俯视 3D 工位区 */}
      <section className="card ceo-block floor-block">
        <div className="block-head">
          <div>
            <h2>工位图 · 任务分配</h2>
            <p className="muted">
              名册 {agents.length} 人 · 在岗 {floorAgents.length} 人 · 执行中 {statusSummary.working} · 会议中 {statusSummary.meeting} · 待命 {statusSummary.idle} · 已交付 {statusSummary.done}
            </p>
          </div>
          <div className="floor-legend">
            {Object.entries(STATUS_TEXT).map(([k, label]) => (
              <span key={k} className={`floor-legend-item is-${k}`}>
                <i />{label}
              </span>
            ))}
            <button
              type="button"
              className={`floor-sound${soundOn ? " is-on" : ""}`}
              onClick={() =>
                setSoundOn((v) => {
                  const next = !v;
                  try {
                    window.localStorage.setItem("floor-sound", next ? "1" : "0");
                  } catch {
                    /* 隐私模式等场景忽略写入失败 */
                  }
                  return next;
                })
              }
              aria-pressed={soundOn}
              title="悬停工位时播放轻提示音"
            >
              {soundOn ? "音效开" : "音效关"}
            </button>
            <Link to="/org" className="ceo-more">组织配置 →</Link>
          </div>
        </div>

        <div className="floor-stage">
          <div className="floor-room">
            {people.map((group) => {
              const zoneTier = group.key === "mgmt" ? "is-mgmt" : group.key === "mid" ? "is-mid" : "is-project";
              return (
                <div
                  key={group.key}
                  className={`floor-zone ${zoneTier}`}
                  style={{ "--zone": group.color } as React.CSSProperties}
                >
                  <div className="floor-zone-label">
                    <span className="ceo-dot" style={{ background: group.color }} />
                    {group.name}
                    <em>{group.members.length} 工位</em>
                  </div>
                  <div className="floor-desks">
                    {group.members.map((a, i) => {
                      const dr = deskRole(a.role, group.key === "mgmt");
                      const status = a.status || "idle";
                      const statusText = STATUS_TEXT[status] || status;
                      // 工位小头像用 128px 缩略图（/app/assets 下，长缓存）；悬停大图用原图
                      const photo = assetUrl(a.avatar || `/avatars/${a.id}.png`);
                      const thumb = appAssetUrl(`assets/avatars-thumb/${a.id}.png`);
                      return (
                        <article
                          key={a.id}
                          className={`desk is-${status} role-${dr.key}${a.id === "secretary" ? " desk-secretary" : ""}`}
                          style={{ "--d": `${(i % 6) * 0.05}s` } as React.CSSProperties}
                          onPointerEnter={(e) => {
                            // 原图体积大：首次悬停才加载，平时不占带宽
                            const img = e.currentTarget.querySelector<HTMLImageElement>(".desk-photo-img");
                            if (img && img.dataset.src && !img.getAttribute("src")) img.src = img.dataset.src;
                            playHover();
                          }}
                        >
                          <span className="desk-edge" aria-hidden="true" />

                          <span className="desk-avatar-wrap">
                            <span className="desk-avatar desk-avatar-fallback">{(a.name || "?").slice(0, 1)}</span>
                            <img
                              className="desk-avatar desk-avatar-img"
                              src={thumb}
                              alt={`${a.name} 头像`}
                              loading="lazy"
                              decoding="async"
                              onError={(e) => {
                                // 回退链：缩略图 → 原头像 → 通用兜底 → 隐藏留姓氏
                                const img = e.currentTarget;
                                const step = Number(img.dataset.fb || 0);
                                if (step === 0) {
                                  img.dataset.fb = "1";
                                  img.src = photo;
                                } else if (step === 1) {
                                  img.dataset.fb = "2";
                                  img.src = assetUrl("/avatars/scout.png");
                                } else {
                                  img.style.display = "none";
                                }
                              }}
                            />
                          </span>

                          <div className="desk-info">
                            <span className="desk-role">{a.role}</span>
                            <b className="desk-name">{a.name}</b>
                            <span className="desk-duty" title={dutyFor(a.role, a.scope)}>
                              {dutyFor(a.role, a.scope)}
                            </span>
                          </div>

                          <span className={`desk-status is-${status}`} title={statusText} aria-label={statusText}>
                            <StatusIcon status={status} />
                          </span>

                          {/* 悬停：照片铺满桌面，保持比例裁剪；原图由 onPointerEnter 按需注入 */}
                          <span className="desk-photo" aria-hidden="true">
                            <img
                              className="desk-photo-img"
                              data-src={photo}
                              alt=""
                              decoding="async"
                              onError={(e) => {
                                e.currentTarget.closest(".desk-photo")?.classList.add("is-broken");
                              }}
                            />
                            <span className="desk-photo-cap">{a.name} · {a.role}</span>
                          </span>
                        </article>
                      );
                    })}
                  </div>
                </div>
              );
            })}
            {!people.length && <p className="muted floor-empty">员工名册加载中…</p>}
          </div>
        </div>
      </section>

      {/* 5. IT 系统运行 */}
      <section className="card ceo-block">
        <div className="block-head">
          <div>
            <h2>IT 系统运行</h2>
            <p className="muted">产线健康、视频产线与告警</p>
          </div>
          <Link to="/ops" className="ceo-more">运维监控 →</Link>
        </div>
        <div className="ceo-sys">
          <div className="ceo-sys-row">
            <span>主服务</span>
            <span className={`ceo-pill${opsService?.ok ? " is-ok" : " is-danger"}`}>
              {opsService?.ok ? "运行中" : ops ? "异常" : "加载中"}
            </span>
          </div>
          <div className="ceo-sys-row">
            <span>已运行</span>
            <b>{fmtUptime(opsService?.uptimeSec)}</b>
          </div>
          <div className="ceo-sys-row">
            <span>视频服务</span>
            <b>{totalServices ? `${onlineServices}/${totalServices} 在线` : "-"}</b>
          </div>
          <div className="ceo-sys-row">
            <span>渲染队列</span>
            <b>
              执行 {runningJobs} · 阻塞 {pendingRender}
            </b>
          </div>
        </div>
        {alerts.length > 0 ? (
          <div className="ceo-alerts">
            {alerts.map((a) => (
              <div key={a.id} className={`ceo-alert is-${a.level}`}>
                <b>{a.title}</b>
                <span>{a.detail}</span>
              </div>
            ))}
          </div>
        ) : (
          <p className="muted ceo-ok">暂无告警，系统平稳。</p>
        )}
      </section>

      {/* 6. 出厂后流程：发布审批（老板拍板）→ 发布 → 归档 → 汇报 */}
      <section className="card ceo-block">
        <div className="block-head">
          <div>
            <h2>交付后流程</h2>
            <p className="muted">
              发布审批（需老板拍板）→ 发布 → 知识归档 → 汇报生成；卡住的环节在此可见
            </p>
          </div>
          <span className="pill-count">{shippedProducts.length} 件已交付</span>
        </div>
        {shippedProducts.length === 0 ? (
          <p className="muted">暂无已交付产出。流水线质检通过并交付后，后段流程在这里跟踪。</p>
        ) : (
          <div className="ceo-list">
            {shippedProducts.map((p) => {
              const ps = postStateOf(p);
              return (
                <div key={`post-${p.itemId || p.traceId}`} className="ceo-row">
                  <span className={`ceo-rank${ps.tone === "stuck" || ps.tone === "boss" ? " ceo-rank-warn" : ""}`}>
                    {ps.tone === "boss" ? "!" : ps.tone === "stuck" ? "×" : "✓"}
                  </span>
                  <div className="ceo-row-main">
                    <div className="ceo-row-title">
                      {p.serialNo ? `${p.serialNo} · ${p.title}` : p.title}
                    </div>
                    <div className="ceo-row-sub">
                      {POST_STAGES.map((s, i) => (
                        <span key={s.id}>
                          {i > 0 && " → "}
                          {i === ps.stepIdx && ps.tone !== "ok" ? (
                            <b>{s.label}</b>
                          ) : (
                            <span className="muted">{s.label}</span>
                          )}
                        </span>
                      ))}
                    </div>
                  </div>
                  <span
                    className={`ceo-pill${ps.tone === "ok" ? " is-ok" : ps.tone === "boss" || ps.tone === "stuck" ? " is-danger" : ""}`}
                  >
                    {ps.label}
                  </span>
                </div>
              );
            })}
          </div>
        )}
      </section>

      <p className="ceo-note muted">
        说明：成品仓库暂未接入平台播放量，热门/滞销以「上线状态 + 评审结论 + 完整度 + 停滞天数」等真实信号排序，未做播放数据臆造。
      </p>
    </section>
  );
}
