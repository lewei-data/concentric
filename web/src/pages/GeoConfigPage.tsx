import { useEffect, useState } from "react";

// 老板下拉菜单 → GEO 配置：查看当前公开配置、编辑白名单文件、一键部署到静态承载目录。

type GeoFile = {
  key: string;
  label: string;
  deploy: boolean;
  bytes: number;
  sha256: string;
  updated: string;
  content?: string;
  backup?: string;
};

type DeployState = {
  at: string | null;
  ok: boolean | null;
  actor?: string;
  host?: string;
  dir?: string;
  nginxTest?: string;
  files?: Record<string, string>;
  http?: Record<string, number>;
};

type GeoOverview = {
  ok: boolean;
  identity: {
    name?: string;
    alternateName?: string;
    url?: string;
    description?: string;
    sameAs?: string[];
  };
  files: GeoFile[];
  summary: {
    sitemapUrls: string[];
    sitemapCount: number;
    robotsAgents: string[];
    llmsLinks: number;
    ontologyTriples: number;
  };
  deploy: DeployState;
  target: { host: string; dir: string; publicBase: string };
};

const TABS = [
  ["overview", "配置概览"],
  ["editor", "文件编辑"],
  ["deploy", "部署"],
] as const;
type Tab = (typeof TABS)[number][0];

async function api<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, { credentials: "include", ...init });
  const json = (await res.json().catch(() => ({}))) as T & { ok?: boolean; error?: string };
  if (!res.ok || json.ok === false) {
    throw new Error(json.error || `HTTP ${res.status}`);
  }
  return json;
}

function post<T>(url: string, body: unknown) {
  return api<T>(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

function fmtBytes(n: number): string {
  if (n >= 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  if (n >= 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${n} B`;
}

export function GeoConfigPage() {
  const [tab, setTab] = useState<Tab>("overview");
  const [data, setData] = useState<GeoOverview | null>(null);
  const [fileKey, setFileKey] = useState("robots.txt");
  const [content, setContent] = useState("");
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [deployResult, setDeployResult] = useState<DeployState | null>(null);

  const load = async () => {
    try {
      const d = await api<GeoOverview>("/api/geo");
      setData(d);
      setDeployResult(d.deploy || null);
      setErr("");
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  };

  const loadFile = async (key: string) => {
    setFileKey(key);
    setBusy("读取文件…");
    setErr("");
    try {
      const d = await api<GeoFile>(`/api/geo/file?key=${encodeURIComponent(key)}`);
      setContent(d.content || "");
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  };

  useEffect(() => {
    void load();
    void loadFile("robots.txt");
  }, []);

  const save = async () => {
    setBusy("保存中…");
    setErr("");
    setMsg("");
    try {
      const d = await post<GeoFile>("/api/geo/file", { key: fileKey, content });
      setContent(d.content ?? content);
      setMsg(`已保存 ${d.label}；备份 ${d.backup || ""}。点击「部署」后同步到公网。`);
      await load();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  };

  const deploy = async () => {
    setBusy("部署中…");
    setErr("");
    setMsg("");
    try {
      const d = await post<DeployState>("/api/geo/deploy", {});
      setDeployResult(d);
      setMsg(d.ok ? "部署完成，公网 GET 校验全部 200。" : "部署完成但校验未全通过，请查看结果。");
      await load();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  };

  const deployFiles = (data?.files || []).filter((f) => f.deploy);

  return (
    <section className="page">
      <div className="page-head">
        <h1>GEO 配置</h1>
        <div className="tabbar">
          {TABS.map(([key, label]) => (
            <button
              key={key}
              type="button"
              className={`btn ${tab === key ? "" : "btn-ghost"}`}
              onClick={() => setTab(key)}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {err && <p className="error banner">{err}</p>}
      {msg && <p className="banner">{msg}</p>}
      {busy && <p className="banner">{busy}</p>}

      {tab === "overview" && data && (
        <div className="panel-grid">
          <div className="card">
            <h3 className="section-title">站点身份（JSON-LD）</h3>
            <table className="table">
              <tbody>
                <tr><td>主名</td><td>{data.identity.name || "—"}</td></tr>
                <tr><td>副标题</td><td>{data.identity.alternateName || "—"}</td></tr>
                <tr><td>canonical</td><td>{data.identity.url || "—"}</td></tr>
                <tr><td>description</td><td>{data.identity.description || "—"}</td></tr>
                <tr>
                  <td>sameAs</td>
                  <td>
                    {(data.identity.sameAs || []).length
                      ? (data.identity.sameAs || []).map((u) => <div key={u}><a href={u} target="_blank" rel="noopener noreferrer">{u}</a></div>)
                      : "—"}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <div className="card">
            <h3 className="section-title">配置摘要</h3>
            <table className="table">
              <tbody>
                <tr><td>sitemap 公开页</td><td>{data.summary.sitemapCount} 条</td></tr>
                <tr><td>robots UA</td><td>{data.summary.robotsAgents.length} 类</td></tr>
                <tr><td>llms 内部链接</td><td>{data.summary.llmsLinks} 条</td></tr>
                <tr><td>本体三元组（粗计）</td><td>{data.summary.ontologyTriples}</td></tr>
                <tr><td>最近部署</td><td>{data.deploy.at || "尚未部署"}</td></tr>
              </tbody>
            </table>
            <p className="muted" style={{ fontSize: 12, marginTop: 10 }}>
              可公开页 URL：{data.summary.sitemapUrls.join(" · ") || "—"}
            </p>
          </div>

          <div className="card">
            <h3 className="section-title">配置文件（点击查看 / 编辑）</h3>
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr><th>文件</th><th>用途</th><th>大小</th><th>SHA</th><th>更新时间</th><th>部署</th></tr>
                </thead>
                <tbody>
                  {(data.files || []).map((f) => (
                    <tr key={f.key} className="row-active" onClick={() => { setTab("editor"); void loadFile(f.key); }}>
                      <td className="nowrap">{f.key}</td>
                      <td>{f.label}</td>
                      <td className="nowrap">{fmtBytes(f.bytes)}</td>
                      <td className="nowrap"><code>{f.sha256}</code></td>
                      <td className="nowrap">{f.updated}</td>
                      <td>{f.deploy ? "静态承载" : "本地应用侧"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {tab === "editor" && (
        <div className="panel-grid single">
          <div className="card">
            <div className="page-head" style={{ marginBottom: 10 }}>
              <select value={fileKey} onChange={(e) => void loadFile(e.target.value)} style={{ padding: "8px 10px", minWidth: 280 }}>
                {(data?.files || []).map((f) => (
                  <option key={f.key} value={f.key}>{f.label}（{f.key}）</option>
                ))}
              </select>
              <button type="button" className="btn" disabled={!!busy} onClick={() => void save()}>保存修改</button>
            </div>
            <p className="muted" style={{ fontSize: 12 }}>
              保存只改本地文件并留备份；公开正文禁止内部基础设施信息，后端会拦截。保存后请到「部署」页同步公网。
            </p>
            <textarea
              value={content}
              onChange={(e) => setContent(e.target.value)}
              spellCheck={false}
              style={{ width: "100%", minHeight: 480, boxSizing: "border-box", fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace", fontSize: 12, lineHeight: 1.55 }}
            />
          </div>
        </div>
      )}

      {tab === "deploy" && data && (
        <div className="panel-grid single">
          <div className="card">
            <h3 className="section-title">部署目标</h3>
            <table className="table">
              <tbody>
                <tr><td>目标主机</td><td>{data.target.host}</td></tr>
                <tr><td>静态目录</td><td>{data.target.dir}</td></tr>
                <tr><td>公网域名</td><td>{data.target.publicBase}</td></tr>
                <tr><td>待部署文件</td><td>{deployFiles.length} 个（落地页由本地应用侧承载，不上传）</td></tr>
              </tbody>
            </table>
            <button type="button" className="btn" disabled={!!busy} onClick={() => void deploy()} style={{ marginTop: 14 }}>
              检查并部署
            </button>
            <p className="muted" style={{ fontSize: 12, marginTop: 8 }}>
              仅上传白名单文件；部署后自动跑配置校验与公网 GET 检查，不 reload nginx。
            </p>
          </div>

          {deployResult && (
            <div className="card">
              <h3 className="section-title">最近一次部署结果</h3>
              <p>状态：{deployResult.ok ? "通过" : "未通过"} · 时间：{deployResult.at || "—"} · 执行：{deployResult.actor || "—"}</p>
              <p>nginx：{deployResult.nginxTest || "—"}</p>
              <table className="table">
                <thead><tr><th>公开端点</th><th>HTTP</th></tr></thead>
                <tbody>
                  {Object.entries(deployResult.http || {}).map(([path, code]) => (
                    <tr key={path}><td>{path}</td><td>{code}</td></tr>
                  ))}
                </tbody>
              </table>
              <details style={{ marginTop: 10 }}>
                <summary>文件校验值</summary>
                <pre>{JSON.stringify(deployResult.files || {}, null, 2)}</pre>
              </details>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
