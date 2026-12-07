import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useGetIdentity } from "@refinedev/core";
import type { OpcUser } from "../types";
import { appRoot } from "../appRoot";
import { FactoryShotsPanel } from "../components/FactoryShots";
import { FactoryLinePanel } from "../components/FactoryLinePanel";
import { FACTORY_LINES, LINE_BY_KEY, type LineKey } from "../factoryLines";

const MarkdownBody = lazy(() => import("../components/MarkdownBody"));

// 手机屏上的作者头像（服务根下，公网需要 /workbench 前缀）
const CCO_AVATAR = `${appRoot()}avatars/cco.png`;

// ---------- 类型 ----------
interface Workshop {
  no: string;
  id: string;
  name: string;
  product: string;
  desc: string;
}
/* 工艺步骤：每个工艺的工序序列与名称不同，CCO 定工艺时定格（快照存 product_crafts.steps） */
interface CraftStep {
  id: string;
  name: string;
  omStage: string;
  opcStage: string;
  status: string;
  startedAt: string;
  finishedAt: string;
}
interface StepView {
  trace_id?: string;
  stage_id: string;
  stage_name: string;
  om_stage: string;
  status: string;
  started_at: string;
  finished_at: string;
  detail: { items?: number; kind?: string; name?: string } | null;
}
interface Product {
  itemId: string;
  traceId: string;
  serialNo: string;
  projectId: string;
  title: string;
  workshopNo: string;
  craftId: string;
  craftName: string;
  product: string;
  renderMode: string;
  reason: string;
  decidedBy: string;
  decidedAt: string;
  shippedAt: string;
  craftSteps: CraftStep[];
  run: { status: string; stage: string; stageIndex: number; updatedAt: string; closedAt: string };
  steps: StepView[];
  /** 工位已开工、CCO 还没定工艺发流水号的在制任务（评估阶段占位） */
  pendingCraft?: boolean;
  currentStage?: string;
}
interface FactoryData {
  ok: boolean;
  workshops: Workshop[];
  products: Product[];
}
interface StepEvent {
  id: number;
  kind: string;
  at: string;
  data: Record<string, unknown> | null;
}
/* 阶段成果：交付目录里该环节对应的文件（md 附正文，图片/视频走 /vault 只读发布） */
interface StepArtifact {
  name: string;
  label: string;
  kind: "md" | "image" | "video";
  size: number;
  at: string;
  url: string;
  text?: string;
}
interface StepDetail {
  ok: boolean;
  step?: StepView;
  events?: StepEvent[];
  artifacts?: StepArtifact[];
  error?: string;
}

const STATUS_LABEL: Record<string, string> = {
  running: "生产中",
  completed: "已完工",
  interrupted: "已中断",
  done: "已过站",
  stopped: "暂停待放行",
  failed: "故障",
  pending: "待上料",
};
const RUN_LABEL: Record<string, string> = {
  running: "生产中",
  completed: "已完工",
  blocked: "已受阻终止",
  interrupted: "已中断",
};

function shortTime(value?: string) {
  return value ? value.replace("T", " ").slice(0, 19) : "-";
}

function fmtSize(bytes: number) {
  if (!bytes) return "-";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

async function factoryGet<T>(url: string): Promise<T> {
  const res = await fetch(url, { credentials: "include", cache: "no-store" });
  if (res.status === 401) {
    window.location.assign("/app/login");
    throw new Error("登录已过期");
  }
  return (await res.json()) as T;
}

export function FactoryPage() {
  const { data: identity } = useGetIdentity<OpcUser>();
  const isBoss = String(identity?.role ?? "").includes("老板");

  // 二级导航：按要素类型切换车间（URL ?line= 可深链）
  const [searchParams, setSearchParams] = useSearchParams();
  const paramLine = searchParams.get("line") as LineKey;
  const activeLine: LineKey = paramLine && LINE_BY_KEY[paramLine] ? paramLine : "all";
  const selectLine = (key: LineKey) => setSearchParams(key === "all" ? {} : { line: key });

  const [data, setData] = useState<FactoryData | null>(null);
  const [loadErr, setLoadErr] = useState("");
  const [selectedNo, setSelectedNo] = useState<string>("");   // 空 = 全部车间
  const [stepOpen, setStepOpen] = useState<{ traceId: string; stageId: string; name: string } | null>(null);
  const [stepDetail, setStepDetail] = useState<StepDetail | null>(null);
  const [stepLoading, setStepLoading] = useState(false);
  // 分镜工作台：按内容单展开（分镜清单 + 多渠道并发制作）
  const [wsOpen, setWsOpen] = useState<{ traceId: string; itemId: string } | null>(null);

  const toggleStep = (traceId: string, stageId: string, name: string) => {
    if (stepOpen?.traceId === traceId && stepOpen?.stageId === stageId) {
      setStepOpen(null);
      setStepDetail(null);
      return;
    }
    openStep(traceId, stageId, name);
  };
  const [resuming, setResuming] = useState<string>("");
  const [resumeMsg, setResumeMsg] = useState("");

  // 工位成果：图片/视频进右侧"手机屏"，md 正文进左侧文字区
  const stepArtifacts = stepDetail?.artifacts ?? [];
  const stepMedia =
    stepArtifacts.find((a) => a.kind === "video") ?? stepArtifacts.find((a) => a.kind === "image");
  const stepTexts = stepArtifacts.filter((a) => a.kind === "md");

  // 手机屏内的播放控制（不用原生控件，避免和作者信息叠在一起）
  const phoneVideoRef = useRef<HTMLVideoElement | null>(null);
  const [phonePlaying, setPhonePlaying] = useState(false);
  const togglePhonePlay = () => {
    const v = phoneVideoRef.current;
    if (!v) return;
    if (v.paused) void v.play();
    else v.pause();
  };
  // 切换工位时回到"待播放"状态
  useEffect(() => {
    setPhonePlaying(false);
  }, [stepOpen?.traceId, stepOpen?.stageId]);

  const load = useCallback(() => {
    factoryGet<FactoryData>("/api/factory")
      .then((d) => {
        setData(d);
        setLoadErr("");
      })
      .catch((e) => setLoadErr(String(e.message || e)));
  }, []);

  useEffect(() => {
    load();
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [load]);

  const workshops = data?.workshops ?? [];
  const products = data?.products ?? [];
  const shownProducts = useMemo(
    () => (selectedNo ? products.filter((p) => p.workshopNo === selectedNo) : products),
    [products, selectedNo],
  );
  /* 工厂生命周期：CCO 审批进厂 → 加工 → 流水结束转入历史。
     判定「已结束」不能只看 shippedAt：有的单质检通过后没回填 shipped_at，
     有的单 blocked 已终止，它们都不该继续挂在实时监控里。
     口径：出厂 / 终态(completed、blocked、interrupted) 算结束；
     closedAt 只在状态缺失时兜底——续跑中的 run 会保留旧 closedAt 但状态是 running，
     不能因此把在制单踢进历史。 */
  const isFinished = (p: Product) => {
    const status = p.run?.status;
    if (status === "running") return !!p.shippedAt;   // 在跑就是监控；除非已出厂（正常不会同时出现）
    return !!p.shippedAt || !!p.run?.closedAt
      || ["completed", "blocked", "interrupted"].includes(status || "");
  };
  const producingCount = products.filter((p) => !isFinished(p)).length;
  const historyCount = products.filter(isFinished).length;
  const monitorProducts = shownProducts.filter((p) => !isFinished(p));
  const historyProducts = shownProducts.filter(isFinished);
  const [showHistory, setShowHistory] = useState(true);
  const selectedWorkshop = workshops.find((w) => w.no === selectedNo);

  const openStep = (traceId: string, stageId: string, name: string) => {
    setStepOpen({ traceId, stageId, name });
    setStepDetail(null);
    setStepLoading(true);
    factoryGet<StepDetail>(`/api/factory/step/${encodeURIComponent(traceId)}/${encodeURIComponent(stageId)}`)
      .then(setStepDetail)
      .catch((e) => setStepDetail({ ok: false, error: String(e.message || e) }))
      .finally(() => setStepLoading(false));
  };

  const resume = async (traceId: string) => {
    setResuming(traceId);
    setResumeMsg("");
    try {
      const res = await fetch("/api/ops/recover", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "resume", traceId }),
      });
      const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
      if (!res.ok || body.ok === false) throw new Error(String(body.error || `HTTP ${res.status}`));
      setResumeMsg(`已下发续跑指令：从断点阶段恢复（trace ${traceId}）`);
      load();
    } catch (e) {
      setResumeMsg(`续跑失败：${(e as Error).message}`);
    } finally {
      setResuming("");
    }
  };

  // 横向工艺轴：按产品自己的工艺步骤序列（CCO 定工艺时定格）计算进度
  const axisProgress = (p: Product) => {
    const steps = p.craftSteps ?? [];
    let last = -1;
    steps.forEach((s, idx) => {
      if (s.status && s.status !== "pending" && idx > last) last = idx;
    });
    return steps.length ? Math.max(0, ((last + 1) / steps.length) * 100) : 0;
  };

  return (
    <section className="page fac-page">
      <div className="page-head">
        <div>
          <h1>加工车间</h1>
          <p className="muted home-sub">
            所有要素统一处理的车间总和：文章、声音、图片、视频及其它原料，按要素类型分车间加工、标准化流程出厂。
            用下方二级导航切换各要素车间；进厂前的选题调度与出厂后的发布/归档由 hermes 编排，不属车间工序。
          </p>
        </div>
        <div className="fac-meta">
          <span className="live-badge" title="每 3 秒自动刷新">
            <i aria-hidden="true" />实时监控
          </span>
          <span className="muted">
            在制 {producingCount} · 历史 {historyCount}
          </span>
        </div>
      </div>

      {/* 二级导航：按要素类型切换车间，统一管理 */}
      <nav className="fac-lines" role="tablist" aria-label="要素车间导航">
        {FACTORY_LINES.map((l) => (
          <button
            key={l.key}
            type="button"
            role="tab"
            aria-selected={activeLine === l.key}
            className={`fac-line-tab${activeLine === l.key ? " is-active" : ""}`}
            onClick={() => selectLine(l.key)}
            title={l.subtitle}
          >
            {l.label}
          </button>
        ))}
      </nav>

      {loadErr && <div className="fac-error">监控数据加载失败：{loadErr}</div>}
      {resumeMsg && <div className="fac-note">{resumeMsg}</div>}

      {activeLine === "all" ? (
        <>
          {/* 顶部：流水线监控（横向工艺轴） */}
      <div className="fac-monitors">
        <div className="fac-section-head">
          <h2>
            流水线监控
            <span className="fac-section-tag">
              {selectedWorkshop
                ? `${selectedWorkshop.no}号车间 · ${selectedWorkshop.name}`
                : "全部车间"}
            </span>
          </h2>
          <div className="fac-section-ops">
            {selectedNo && (
              <button type="button" className="btn btn-ghost fac-btn" onClick={() => setSelectedNo("")}>
                显示全部车间
              </button>
            )}
            <span className="muted">在制 {monitorProducts.length} 条流水线</span>
          </div>
        </div>

        {monitorProducts.length === 0 ? (
          <div className="fac-empty">
            {selectedNo
              ? "该车间暂无在制流水线。点击下方其他车间查看，或选择「显示全部车间」。"
              : "当前无在制流水线。内容单经 CCO 审批进厂后在这里实时监控，"
                + "流水结束后转入下方「历史产品」。"}
          </div>
        ) : (
          monitorProducts.map((p) => {
            const w = workshops.find((x) => x.no === p.workshopNo);
            return (
              <div key={p.itemId || p.traceId} className={`fac-product${p.pendingCraft ? " fac-product-pending" : ""}`}>
                <div className="fac-product-head">
                  <div className="fac-product-title">
                    <b>{p.serialNo ? `${p.serialNo} · ${p.title}` : p.title}</b>
                    {p.pendingCraft && <span className="fac-pending-tag">工艺待定 · 进厂中</span>}
                    <span className={`fac-run ${p.shippedAt ? "s-shipped" : `s-${p.run.status}`}`}>
                      {p.shippedAt ? "已出厂" : (RUN_LABEL[p.run.status] || p.run.status)}
                    </span>
                  </div>
                  <div className="fac-product-meta muted">
                    {p.pendingCraft
                      ? `当前工位：${p.currentStage || p.run.stage || "制作评估"} · 工位已开工，CCO 定工艺后生成流水号 · trace ${p.traceId}`
                      : `${w ? `${w.no}号车间` : p.workshopNo} · 工艺：${p.craftName} · 出片模式：${p.renderMode || "-"}
                    · 决策：{p.decidedBy} · {shortTime(p.decidedAt)} · trace ${p.traceId}`}
                    {p.shippedAt && ` · 出厂：${shortTime(p.shippedAt)}`}
                  </div>
                  <div className="fac-product-reason" title={p.reason}>
                    {p.pendingCraft ? "进度：" : "CCO 决策依据："}{p.reason}
                  </div>
                  <div className="fac-product-ctl">
                    <button
                      type="button"
                      className={`btn fac-btn ${wsOpen?.traceId === p.traceId ? "" : "btn-ghost"}`}
                      onClick={() => setWsOpen(
                        wsOpen?.traceId === p.traceId ? null : { traceId: p.traceId, itemId: p.itemId },
                      )}
                    >
                      {wsOpen?.traceId === p.traceId ? "收起分镜工作台" : "分镜工作台"}
                    </button>
                    {isBoss && p.run.status !== "completed" && p.run.stage && (
                      <button
                        type="button"
                        className="btn btn-ghost fac-btn"
                        disabled={resuming === p.traceId}
                        onClick={() => resume(p.traceId)}
                      >
                        {resuming === p.traceId ? "下发中…" : "续跑此单"}
                      </button>
                    )}
                  </div>
                </div>

                {/* 横向工艺轴：图形 + 动画 */}
                <div className="fac-axis-wrap">
                  <div className="fac-axis-track">
                    <div
                      className="fac-axis-fill"
                      style={{ width: `${axisProgress(p)}%` }}
                      aria-hidden="true"
                    />
                  </div>
                  <div className="fac-axis">
                    {(p.craftSteps ?? []).map((cs, idx) => {
                      const status = cs.status || "pending";
                      return (
                        <button
                          key={`${cs.id}-${idx}`}
                          type="button"
                          className={`fac-node n-${status}${status === "running" ? " pulse" : ""}`}
                          title={`${cs.name} · ${STATUS_LABEL[status] || status}`}
                          onClick={() => toggleStep(p.traceId, cs.opcStage, cs.name)}
                        >
                          <span className="fac-node-icon" aria-hidden="true">
                            {status === "done" ? (
                              <svg viewBox="0 0 16 16" width="12" height="12">
                                <path d="M2.5 8.5 6 12l7.5-8" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
                              </svg>
                            ) : status === "failed" ? (
                              <svg viewBox="0 0 16 16" width="12" height="12">
                                <path d="M3 3l10 10M13 3 3 13" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
                              </svg>
                            ) : status === "running" ? (
                              <svg viewBox="0 0 16 16" width="12" height="12" className="fac-spin">
                                <circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" strokeWidth="2" strokeDasharray="9 5" />
                              </svg>
                            ) : (
                              <span className="fac-node-num">{idx + 1}</span>
                            )}
                          </span>
                          <span className="fac-node-name">{cs.name}</span>
                          {cs.omStage && <span className="fac-node-om">OM·{cs.omStage}</span>}
                        </button>
                      );
                    })}
                  </div>
                </div>

                {/* 分镜工作台：逐镜改提示词、按渠道并发制作、启停重试、三环节手工启动 */}
                {wsOpen?.traceId === p.traceId && (
                  <FactoryShotsPanel
                    traceId={p.traceId}
                    itemId={p.itemId}
                    isBoss={isBoss}
                    onClose={() => setWsOpen(null)}
                  />
                )}

                {/* 工位详情内嵌展示 */}
                {stepOpen?.traceId === p.traceId && (
                  <div className="fac-step-inline">
                    <div className="fac-step-inline-head">
                      <h4>{stepOpen.name} · 处理过程</h4>
                      <button type="button" className="btn btn-ghost fac-btn" onClick={() => setStepOpen(null)}>
                        收起
                      </button>
                    </div>
                    {stepLoading && <div className="fac-empty">加载中…</div>}
                    {!stepLoading && stepDetail && !stepDetail.ok && (
                      <div className="fac-error">{stepDetail.error || "详情加载失败"}</div>
                    )}
                    {!stepLoading && stepDetail?.ok && (
                      <div className={`fac-step-body${stepMedia ? "" : " no-media"}`}>
                        {/* 左：文字（工位信息 + 文案/分镜等文本成果 + 事件流） */}
                        <div className="fac-step-left">
                          <div className="fac-step-info">
                            <span className={`fac-run s-${stepDetail.step?.status}`}>
                              {STATUS_LABEL[stepDetail.step?.status || ""] || stepDetail.step?.status}
                            </span>
                            <span className="muted">
                              开工 {shortTime(stepDetail.step?.started_at)} · 完工{" "}
                              {shortTime(stepDetail.step?.finished_at) || "进行中"}
                              {stepDetail.step?.detail?.items != null && ` · 涉及内容单 ${stepDetail.step.detail.items} 条`}
                              {stepDetail.step?.om_stage && ` · OpenMontage 阶段 ${stepDetail.step.om_stage}`}
                            </span>
                          </div>

                          {stepTexts.length > 0 && <h5 className="fac-artifacts-title">阶段成果</h5>}
                          {stepTexts.length === 0 && !stepMedia && (
                            <div className="fac-empty">
                              该工位暂无落盘成果（交付目录未生成，或此环节不产出文件）。
                            </div>
                          )}
                          {stepTexts.map((a) => (
                            <div key={a.url} className="fac-artifact">
                              <div className="fac-artifact-head">
                                <b>{a.label}</b>
                                <span className="muted">
                                  {a.name} · {fmtSize(a.size)} · {shortTime(a.at)}
                                </span>
                                <a href={a.url} target="_blank" rel="noopener noreferrer">
                                  新窗口打开 ↗
                                </a>
                              </div>
                              {a.text && (
                                <div className="fac-artifact-md">
                                  <Suspense fallback={<span className="muted">正文渲染中…</span>}>
                                    <MarkdownBody text={a.text} />
                                  </Suspense>
                                </div>
                              )}
                            </div>
                          ))}

                          <h5 className="fac-artifacts-title">处理事件</h5>
                          <div className="fac-events fac-events-scroll">
                            {(() => {
                              const all = stepDetail.events ?? [];
                              if (all.length === 0) return <div className="fac-empty">该工位暂无事件记录</div>;
                              const tail = all.slice(-80);
                              return (
                                <>
                                  {all.length > tail.length && (
                                    <div className="muted fac-event-more">
                                      共 {all.length} 条事件，展示最近 {tail.length} 条
                                    </div>
                                  )}
                                  {tail.map((ev) => (
                                    <div key={ev.id} className="fac-event">
                                      <span className="fac-event-kind">{ev.kind}</span>
                                      <span className="fac-event-at">{shortTime(ev.at)}</span>
                                      <code className="fac-event-data">
                                        {JSON.stringify(ev.data).slice(0, 260)}
                                      </code>
                                    </div>
                                  ))}
                                </>
                              );
                            })()}
                          </div>
                        </div>

                        {/* 右：手机外壳包裹的图片/视频 + 模拟作者信息 */}
                        {stepMedia && (
                          <aside className="fac-step-right">
                            <div className="fac-phone">
                              <div className="fac-phone-screen">
                                {stepMedia.kind === "video" ? (
                                  <>
                                    <video
                                      ref={phoneVideoRef}
                                      className="fac-phone-media"
                                      preload="metadata"
                                      playsInline
                                      src={stepMedia.url}
                                      onPlay={() => setPhonePlaying(true)}
                                      onPause={() => setPhonePlaying(false)}
                                    />
                                    {!phonePlaying && (
                                      <button
                                        type="button"
                                        className="fac-phone-play"
                                        onClick={togglePhonePlay}
                                        aria-label="播放"
                                      >
                                        <svg viewBox="0 0 24 24" width="22" height="22">
                                          <path d="M8 5.5 19 12 8 18.5Z" fill="currentColor" />
                                        </svg>
                                      </button>
                                    )}
                                  </>
                                ) : (
                                  <img className="fac-phone-media" src={stepMedia.url} alt={stepMedia.label} />
                                )}
                                <span className="fac-phone-notch" aria-hidden="true" />
                                <div className="fac-phone-overlay" aria-hidden="true">
                                  <div className="fac-phone-actions">
                                    <svg viewBox="0 0 24 24" width="17" height="17">
                                      <path
                                        d="M12 20s-7-4.2-7-9A4.2 4.2 0 0 1 12 8.4 4.2 4.2 0 0 1 19 11c0 4.8-7 9-7 9Z"
                                        fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round"
                                      />
                                    </svg>
                                    <svg viewBox="0 0 24 24" width="17" height="17">
                                      <path
                                        d="M20 12a7 7 0 0 1-7 7H8l-4 3v-4.6A7 7 0 1 1 20 12Z"
                                        fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round"
                                      />
                                    </svg>
                                    <svg viewBox="0 0 24 24" width="17" height="17">
                                      <path
                                        d="M12 19V6M6 11l6-6 6 6"
                                        fill="none" stroke="currentColor" strokeWidth="1.7"
                                        strokeLinecap="round" strokeLinejoin="round"
                                      />
                                    </svg>
                                  </div>
                                  <div className="fac-phone-author">
                                    <img className="fac-phone-avatar" src={CCO_AVATAR} alt="" />
                                    <span className="fac-phone-author-meta">
                                      <b>{(p.decidedBy || "cco").toUpperCase()} 出品</b>
                                      <em>{p.serialNo || p.traceId} · {p.craftName}</em>
                                    </span>
                                  </div>
                                  <p className="fac-phone-caption">{p.title}</p>
                                  <p className="fac-phone-tags">
                                    #{p.workshopNo}号车间 · #{stepMedia.label}
                                  </p>
                                </div>
                              </div>
                              <span className="fac-phone-side is-power" aria-hidden="true" />
                              <span className="fac-phone-side is-vol" aria-hidden="true" />
                            </div>
                            <p className="muted fac-phone-meta">
                              {stepMedia.label} · {fmtSize(stepMedia.size)} · {shortTime(stepMedia.at)}
                            </p>
                            <a
                              className="fac-phone-open"
                              href={stepMedia.url}
                              target="_blank"
                              rel="noopener noreferrer"
                            >
                              新窗口打开 ↗
                            </a>
                          </aside>
                        )}
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>

      {/* 历史：流水已结束的产品（出厂 / 完工未回填 / 受阻终止），只在这里可查 */}
      {historyProducts.length > 0 && (
        <div className="fac-monitors">
          <div className="fac-section-head">
            <h2>
              历史产品
              <span className="fac-section-tag">{historyProducts.length} 件</span>
            </h2>
            <div className="fac-section-ops">
              <button
                type="button"
                className="btn btn-ghost fac-btn"
                onClick={() => setShowHistory((v) => !v)}
              >
                {showHistory ? "收起" : "展开"}
              </button>
            </div>
          </div>
          {showHistory && (
            <div className="card">
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>流水号</th>
                      <th>名称</th>
                      <th>车间 / 工艺</th>
                      <th>进厂</th>
                      <th>出厂 / 结束</th>
                      <th>trace</th>
                    </tr>
                  </thead>
                  <tbody>
                    {historyProducts.map((p) => (
                      <tr key={`his-${p.itemId || p.traceId}`}>
                        <td className="nowrap mono">{p.serialNo}</td>
                        <td>
                          <a href={`/app/works/${p.traceId}__${p.itemId}`} className="fac-work-link">
                            {p.title}
                          </a>
                        </td>
                        <td className="nowrap">
                          {p.workshopNo ? `${p.workshopNo}号车间 · ${p.craftName}` : "-"}
                        </td>
                        <td className="nowrap">{shortTime(p.decidedAt)}</td>
                        <td className="nowrap">
                          {p.shippedAt
                            ? shortTime(p.shippedAt)
                            : `${RUN_LABEL[p.run?.status] || p.run?.status || "已结束"} · ${shortTime(p.run?.closedAt)}`}
                        </td>
                        <td className="nowrap mono">{p.traceId}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}

      {/* 底部：车间清单（横排列表） */}
      <div className="fac-list" role="list" aria-label="车间清单">
        <div className="fac-row fac-row-head" aria-hidden="true">
          <span>车间</span>
          <span>工艺</span>
          <span>产品</span>
          <span>工艺说明</span>
          <span>流水线</span>
          <span>状态</span>
        </div>
        {workshops.map((w) => {
          const items = products.filter((p) => p.workshopNo === w.no);
          const busy = items.some((p) => !p.shippedAt && p.run.status === "running");
          const done = items.filter((p) => !!p.shippedAt).length;
          const isActive = selectedNo === w.no;
          return (
            <button
              key={w.id}
              type="button"
              role="listitem"
              className={`fac-row${isActive ? " is-active" : ""}${busy ? " is-busy" : ""}`}
              onClick={() => setSelectedNo(isActive ? "" : w.no)}
              title={`点击${isActive ? "显示全部车间" : `只看 ${w.no} 号车间的流水线`}`}
            >
              <span className="fac-row-no">{w.no}号车间</span>
              <span className="fac-row-name">{w.name}</span>
              <span className="fac-row-product">{w.product}</span>
              <span className="fac-row-desc">{w.desc}</span>
              <span className="fac-row-count">
                <i className={`fac-dot${busy ? " blink" : ""}`} aria-hidden="true" />
                {items.length
                  ? `${items.filter((p) => !p.shippedAt).length} 在制 · ${done} 已出厂`
                  : "空闲"}
              </span>
              <span className="fac-row-state">
                <span className={`fac-gear${busy ? " spin" : ""}`} aria-hidden="true">
                  <svg viewBox="0 0 24 24" width="15" height="15">
                    <path
                      fill="currentColor"
                      d="M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8Zm0 2.4a1.6 1.6 0 1 1 0 3.2 1.6 1.6 0 0 1 0-3.2ZM10.6 2h2.8l.4 2.4c.6.2 1.2.5 1.7.9l2.3-.9 1.4 2.4-1.8 1.6c.1.6.1 1.2 0 1.8l1.8 1.6-1.4 2.4-2.3-.9c-.5.4-1.1.7-1.7.9l-.4 2.4h-2.8l-.4-2.4a6 6 0 0 1-1.7-.9l-2.3.9-1.4-2.4 1.8-1.6a6 6 0 0 1 0-1.8L4.8 6.8l1.4-2.4 2.3.9c.5-.4 1.1-.7 1.7-.9L10.6 2Z"
                    />
                  </svg>
                </span>
                {busy ? "加工中" : items.length ? "已出厂" : "空闲"}
              </span>
            </button>
          );
        })}
      </div>
        </>
      ) : (
        <FactoryLinePanel line={LINE_BY_KEY[activeLine]} products={products} />
      )}
    </section>
  );
}
