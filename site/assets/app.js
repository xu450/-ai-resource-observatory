import { download } from "./export.js";

const main = document.querySelector("main");
const dialog = document.querySelector("#detail");
const safe = value => String(value ?? "").replace(/[&<>"']/g, char => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[char]);
const pretty = value => Array.isArray(value) ? value.join("、") : value ?? "—";
const url = value => /^https?:\/\//i.test(value ?? "") ? safe(value) : "#";
const source = (value, text = "官方原文") => `<a href="${url(value)}" target="_blank" rel="noopener noreferrer">${safe(text)}</a>`;
const tag = (value, type = "") => `<span class="tag ${type}">${safe(value)}</span>`;
const tags = values => (values ?? []).map(v => tag(v)).join("");
const statuses = { ok: "抓取成功", partial: "抓取部分成功", all_failed: "全部来源不可用", validation_failed: "数据校验失败" };
const bjt = new Intl.DateTimeFormat("sv-SE", { timeZone:"Asia/Shanghai", year:"numeric", month:"2-digit", day:"2-digit" });
const today = () => bjt.format(new Date());
const isoDate = value => value?.slice(0, 10) || null;
const formatTime = value => value ? value.slice(0, 19).replace("T", " ") : "暂无记录";
const uniq = values => [...new Set(values.filter(Boolean))];
const compare = (a, b) => String(a).localeCompare(String(b), "zh-Hans", {numeric:true});
const allGroups = rows => new Set(rows.map(row => row.policy_id)).size;
const count = (rows, value) => {
  const totals = new Map();
  for (const row of rows) for (const key of uniq([value(row)].flat())) totals.set(key, (totals.get(key) ?? 0) + 1);
  return [...totals].sort(([a, x], [b, y]) => y - x || compare(a, b));
};
let db, filtered = [], sortField = "publication_date", sortDirection = -1;
const descriptions = {
  "cn-government":"查阅各级政府的算力、模型、词元与其他资源支持文件。",
  "cn-university":"查看高校如何分配算力、模型服务及 API 额度。",
  "world-government":"比较各国公共算力、科研基础设施及资源支持计划。",
  "world-university":"查阅海外大学与教育科研组织的模型访问及资源供给实践。"
};

function status(row) {
  if (row.verification_status === "已核验" && row.expiry_date && row.expiry_date < today()) return "历史政策";
  return row.verification_status;
}

function dated(rows) {
  return [...rows].sort((a,b) => compare(b.publication_date ?? "", a.publication_date ?? "") || compare(a.title, b.title));
}

function bars(title, note, pairs) {
  const max = Math.max(1, ...pairs.map(([, value]) => value));
  return `<section class="panel"><h2>${safe(title)}</h2><p class="meta">${safe(note)}</p>${pairs.length ?
    `<ol class="bars">${pairs.map(([name, value]) => `<li><span>${safe(name)}</span><span class="track" aria-hidden="true"><span class="fill" style="width:${value/max*100}%"></span></span><span class="value">${value}</span></li>`).join("")}</ol>` :
    '<p class="empty">暂无符合该口径的记录。</p>'}</section>`;
}

function groupCounts(rows, label) {
  const seen = new Set();
  const pairs = [];
  for (const row of rows) for (const name of uniq([label(row)].flat())) {
    const key = JSON.stringify([row.policy_id, name]);
    if (seen.has(key)) continue;
    seen.add(key);
    pairs.push(name);
  }
  return count(pairs, name => name);
}

function overview() {
  const rows = db.records, governments = rows.filter(row => row.category === "cn-government");
  const universities = rows.filter(row => row.category.endsWith("-university") && row.institution_type === "高校");
  const from = new Date(Date.now() - 6 * 86400000);
  const last = db.report;
  const coverage = uniq(rows.map(row => row.country)).length;
  const todayCount = rows.filter(row => row.publication_date === today()).length;
  const seven = rows.filter(row => row.publication_date && row.publication_date >= bjt.format(from) && row.publication_date <= today()).length;
  const metrics = [
    ["政策与实践记录", rows.length, `${rows.filter(row=>row.last_checked_at).length} 份本站核验 · ${allGroups(rows)} 组`],
    ["国内政府政策", allGroups(governments), `${governments.length} 份关联文件`],
    ["国内外高校", uniq(universities.map(row => row.institution)).length, "按高校去重"],
    ["国家及地区", coverage, `今日发布 ${todayCount} · 近 7 日发布 ${seven}`]
  ];
  const additions = [...rows].sort((a,b) => compare(b.first_seen_at,a.first_seen_at) || compare(b.publication_date ?? "",a.publication_date ?? "")).slice(0,6);
  return `<section class="hero"><div><div class="eyebrow">政策数据库与公共资源观察</div>
    <h1>人工智能资源普惠<br>政策与实践观察平台</h1>
    <p>追踪政府与高校如何提供算力、模型和 Token，降低人工智能资源的使用门槛。</p>
    <div class="actions" style="margin-top:16px"><a class="primary" href="#cn-government">查阅政策</a><a class="button" href="#methods">查看研究方法</a></div></div>
    <div class="hero-aside"><span class="meta">数据库最近更新（北京时间）</span><strong>${safe(formatTime(db.last_database_update))}</strong><small>最近抓取 · ${safe(last ? statuses[last.status] ?? last.status : "暂无记录")}</small><br><a class="meta" href="#updates">查看运行与来源</a></div></section>
    <div class="metrics">${metrics.map(([title,value,caption]) => `<section class="metric"><span>${safe(title)}</span><strong>${value}</strong><small>${safe(caption)}</small></section>`).join("")}</div>
    <div class="grid">${bars("政策工具分布", "按政策组去重，同一组可使用多种工具。", groupCounts(rows, row => row.instrument_type).slice(0,8))}
    ${bars("发布年度趋势", "按记录中明确到日的资料发布日期统计。", count(rows, row => row.publication_date?.slice(0,4)).sort(([a],[b])=>compare(a,b)))}</div>
    <section class="panel"><div class="section-head"><h2>最近收录</h2><a href="#updates">查询更新记录</a></div>${recordList(additions)}</section>`;
}

function recordList(rows) {
  return rows.length ? `<ul class="list">${rows.map(row => `<li><button class="text-button" data-record="${safe(row.record_id)}">${safe(row.title)}</button>
    <div class="meta">${safe(db.categories[row.category])} · ${safe(row.institution ?? row.city ?? row.province)} · ${safe(row.publication_date ?? row.source_date_note ?? "发布日期未披露")} · ${safe(status(row))}</div></li>`).join("")}</ul>` : '<p class="empty">暂无正式记录。</p>';
}

function selectField(name, label, options) {
  return `<label>${label}<select name="${name}"><option value="">全部</option>${options.map(value=>`<option>${safe(value)}</option>`).join("")}</select></label>`;
}

function topic(category) {
  const rows = db.records.filter(row=>row.category===category);
  const options = fn => uniq(rows.flatMap(fn)).sort(compare);
  const geography = row => row.province || row.country;
  const groupChoice = category==="cn-government" ? '<label><input type="checkbox" name="group" form="filters"> 按省份分组</label>' : "";
  main.innerHTML = `<header class="intro"><h1>${safe(db.categories[category])}</h1><p>${descriptions[category]}</p></header>
   <section class="panel"><form class="filters" id="filters" aria-label="政策筛选">
    <label class="search">全文搜索<input type="search" name="q" placeholder="名称、机构、工具、原文依据"></label>
    ${selectField("region","地区",options(geography))}
    ${selectField("institution","机构",options(row=>row.institution))}
    ${selectField("instrument","政策工具",options(row=>row.instrument_type))}
    ${selectField("target","支持对象",options(row=>row.target_group))}
    ${selectField("level","行政或机构层级",options(row=>row.level))}
    ${selectField("verified","核验状态",options(status))}
    ${selectField("sourceType","来源类型",options(row=>row.source_type))}
    <label>发布起日<input type="date" name="from"></label><label>发布止日<input type="date" name="to"></label>
   </form><div class="toolbar"><div class="actions">${groupChoice}<button class="button" type="reset" form="filters">清空筛选</button></div>
    <div class="actions" aria-label="导出筛选结果"><button class="button" data-export="csv">导出 CSV</button><button class="button" data-export="xlsx">导出 Excel</button><button class="button" data-export="json">导出 JSON</button></div></div>
   <p class="meta" id="result-count" role="status"></p><div id="results"></div></section>`;
  const form = document.querySelector("#filters");
  sortField = "publication_date";
  sortDirection = -1;
  const refresh = () => {
    const f = new FormData(form);
    const words = f.get("q").trim().toLowerCase().split(/\s+/).filter(Boolean);
    filtered = rows.filter(row => (!f.get("region") || f.get("region") === geography(row)) &&
      (!f.get("level") || f.get("level") === row.level) &&
      (!f.get("institution") || f.get("institution") === row.institution) &&
      (!f.get("instrument") || row.instrument_type.includes(f.get("instrument"))) &&
      (!f.get("target") || row.target_group?.includes(f.get("target"))) &&
      (!f.get("verified") || status(row) === f.get("verified")) &&
      (!f.get("sourceType") || row.source_type === f.get("sourceType")) &&
      (!f.get("from") || (row.publication_date && row.publication_date >= f.get("from"))) &&
      (!f.get("to") || (row.publication_date && row.publication_date <= f.get("to"))) &&
      (!words.length || words.every(word => JSON.stringify(row).toLowerCase().includes(word))));
    const sort = (a,b) => {
      if (!a[sortField] || !b[sortField]) return Number(!a[sortField]) - Number(!b[sortField]);
      return sortDirection * compare(a[sortField], b[sortField]) || compare(a.title,b.title);
    };
    filtered.sort(f.get("group") ? (a,b) => compare(geography(a),geography(b)) || sort(a,b) : sort);
    document.querySelector("#result-count").textContent = `${filtered.length} 份记录 · ${allGroups(filtered)} 个政策或实践`;
    document.querySelector("#results").innerHTML = filtered.length ? renderTables(filtered, Boolean(f.get("group")), geography, category.endsWith("-government")) :
      '<p class="empty">没有符合筛选条件的记录。</p>';
  };
  form.addEventListener("submit", event=>event.preventDefault());
  form.addEventListener("input", refresh);
  form.elements.group?.addEventListener("input", refresh);
  form.addEventListener("reset", ()=>setTimeout(refresh));
  document.querySelector("#results").addEventListener("click", event => {
    const which = event.target.closest("[data-sort]")?.dataset.sort;
    if (!which) return;
    sortDirection = which === sortField ? -sortDirection : 1;
    sortField = which;
    refresh();
    document.querySelector(`[data-sort="${which}"]`)?.focus();
  });
  refresh();
}

function renderTables(rows, grouped, geography, government) {
  const regions = grouped ? uniq(rows.map(geography)) : [null];
  const th = (key, label) => `<th scope="col"${key===sortField ? ` aria-sort="${sortDirection===1?"ascending":"descending"}"` : ""}><button data-sort="${key}">${label}</button></th>`;
  return regions.map(region => `<section class="group">${region? `<h3>${safe(region)}</h3>` : ""}<div class="scroll" tabindex="0" role="region" aria-label="${safe(region ?? "政策与实践表格")}">
   <table><thead><tr>${th("title","政策或实践")}${th("institution","机构")}${th("province","地区")}
   <th scope="col">政策工具</th><th scope="col">${government?"补贴与资金":"额度与周期"}</th><th scope="col">支持对象</th>
   ${th("publication_date","发布日期")}<th scope="col">核验状态</th><th scope="col">来源</th></tr></thead>
   <tbody>${rows.filter(row => !region || geography(row)===region).map(row=>`<tr>
    <td class="titletd"><button class="text-button" data-record="${safe(row.record_id)}">${safe(row.title)}</button><br><small>${safe(row.document_type)}</small></td>
    <td>${safe(pretty(row.institution))}</td><td class="geotd">${safe(uniq([row.country==="中国"?null:row.country,row.province,row.city]).join(" · ") || row.country)}<br><small>${safe(row.level)}</small></td>
    <td>${tags(row.instrument_type)}</td><td class="rightstd">${(government ? [row.subsidy_ratio,row.subsidy_cap,row.budget,row.application_method,row.validity_note ?? row.expiry_date] : [row.token_quota,row.quota_period,pretty(row.available_models)]).filter(value=>value && value!=="—").map(value=>safe(value)).join("<br>") || "—"}</td><td>${safe(pretty(row.target_group))}</td>
    <td>${safe(pretty(row.publication_date ?? row.source_date_note))}</td><td>${tag(status(row),status(row)==="已核验"?"verified":"")}</td><td>${row.source_url ? source(row.source_url,row.source_type) : safe(row.source_type)}</td></tr>`).join("")}</tbody>
   </table></div></section>`).join("");
}

function openRecord(key) {
  const row = db.records.find(record => record.record_id === key);
  if (!row) return;
  const hide = new Set(["title","summary","source_url","evidence_excerpt","related_record_ids","supersedes","verification_status","reference_urls"]);
  const fields = db.dictionary.filter(item=>!hide.has(item.field) && row[item.field] != null);
  const relation = uniq(db.records.filter(record=>record.policy_id===row.policy_id && record.record_id!==key).map(record=>record.record_id));
  const displayValue = value => Array.isArray(value) && typeof value[0] === "object"
    ? `<ul>${value.map(item=>`<li>${safe(Object.entries(item).map(([label,v])=>`${({instrument:"工具",ratio_pct:"比例（%）",basis:"基数",budget_amount:"计划金额",cap_amount:"单主体上限",currency:"币种",budget_type:"类型",period:"周期",unit:"单位",amount:"额度",target:"对象"})[label] ?? label} ${v}`).join(" · "))}</li>`).join("")}</ul>`
    : safe(pretty(value));
  dialog.querySelector("#detail-body").innerHTML = `<h2 id="detail-title">${safe(row.title)}</h2>
    <p class="meta">${safe(row.institution ?? row.city ?? row.province)} · ${tag(status(row),row.last_checked_at ? "verified" : "pending")} · ${row.source_url ? source(row.source_url,row.source_type) : safe(row.source_type)}</p><p>${safe(row.summary)}</p>
    ${row.evidence_excerpt ? `<h3>原文依据</h3><blockquote>${safe(row.evidence_excerpt)}</blockquote>` : ""}
    ${row.reference_urls?.length ? `<p>汇编附链接，关联条款待核 · ${row.reference_urls.map(link=>source(link,"查看链接")).join(" · ")}</p>` : ""}
    <dl class="details">${fields.map(field=>`<dt>${safe(field.label)}</dt><dd>${displayValue(row[field.field])}</dd>`).join("")}</dl>
    <h3>同一政策的文件与版本</h3>${recordList(relation.map(other=>db.records.find(item=>item.record_id===other)))}
    ${row.supersedes ? `<p>替代记录 · ${safe(row.supersedes.join("、"))}</p>` : ""}`;
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
  dialog.querySelector("button").focus();
}

function stats() {
  const rows = db.records;
  const cn = rows.filter(row=>row.category==="cn-government");
  const universities = rows.filter(row=>row.category.endsWith("-university"));
  const byLevel = groupCounts(cn, row=>row.instrument_type.map(value=>`${row.level} · ${value}`));
  const categories = Object.values(db.categories).map(name=>[name,allGroups(rows.filter(row=>db.categories[row.category]===name))]);
  const unknownDates = rows.filter(row=>!row.publication_date).length;
  return `<header class="intro"><h1>统计分析</h1><p>使用正式数据库，按实际收录范围计算。</p></header>
    <div class="grid">
    ${bars("发布年度趋势", `按文件发布日期统计，${unknownDates} 份未公布日期的记录未分配年度。`, count(rows, row=>row.publication_date?.slice(0,4)).sort(([a],[b])=>compare(a,b)))}
    ${bars("政策工具结构", "按政策组及工具去重。一组可使用多种工具。", groupCounts(rows,row=>row.instrument_type))}
    ${bars("省际政策覆盖", "仅展示正式收录的省区市，按政策组去重。", groupCounts(cn,row=>row.province))}
    ${bars("行政层级与工具", "国内政府政策按层级与工具组合计数。", byLevel)}
    ${bars("支持对象", "按政策组和受益对象去重，允许多选。", groupCounts(rows,row=>row.target_group))}
    ${bars("高校资源供给模式", "包括高校与教育科研组织，按实践组去重。", groupCounts(universities,row=>row.support_method))}
    ${bars("四大专题", "按独立政策或实践组计数。", categories)}
    ${bars("来源与核验状态", "按正式记录计数。监测线索见最新动态。", count(rows,row=>`${row.source_type} · ${status(row)}`))}
    </div><p class="note">资金规模、单主体上限、实际兑付和词元额度各保留原始单位、适用对象和周期。现有资料没有统一的财政汇总口径。</p>`;
}

function candidateStatus(item) {
  if (!item.related_record_ids.length) return "待核验";
  const official = item.related_record_ids.map(id=>db.records.find(row=>row.record_id===id)).filter(Boolean);
  const reviewed = official.some(row=>row.last_checked_at >= isoDate(item.versions.at(-1).observed_at));
  return item.versions.length === 1 || reviewed ? "原文监测" : "版本变动待核验";
}

function updates() {
  const last = db.report;
  const results = new Map((last?.sources ?? []).map(item=>[item.id,item]));
  const candidates = [...db.pending].sort((a,b)=>compare(b.versions.at(-1).observed_at,a.versions.at(-1).observed_at));
  const sourceStatus = {ok:"验证可用",partial:"部分内容访问失败",failed:"来源异常"};
  const newest = dated(db.records)[0]?.publication_date;
  const successful = last && !last.probe && ["ok","partial"].includes(last.status);
  const active = db.sources.filter(item=>item.enabled!==false).length;
  const discovery = last?.discovery;
  const history = last?.history ?? [];
  const searchHits = [...(db.search_hits ?? [])].sort((a,b)=>compare(b.first_seen_at,a.first_seen_at));
  const dynamic = db.sources.filter(item=>item.activated_at || item.added_at).sort((a,b)=>compare(b.activated_at ?? b.added_at,a.activated_at ?? a.added_at));
  return `<header class="intro"><h1>最新动态</h1><p>查询正式记录、监测线索和最近一次运行情况。</p></header>
    <div class="grid"><section class="panel"><h2>数据库与网站</h2><dl class="details">
    <dt>最新资料发布日期</dt><dd>${safe(newest ?? "暂无记录")}</dd>
    <dt>数据库最近更新</dt><dd>${safe(formatTime(db.last_database_update))}</dd>
    <dt>网站构建时间</dt><dd>${safe(formatTime(db.built_at))}（北京时间）</dd>
    <dt>部署运行</dt><dd>${db.run_url ? source(db.run_url,"GitHub Actions 运行与部署状态") : "本地构建"}</dd></dl></section>
    <section class="panel"><h2>自动抓取</h2><dl class="details">
    <dt>最近运行</dt><dd>${safe(last ? statuses[last.status] ?? last.status : "暂无记录")}${last?.probe ? " · 只读测试" : ""}</dd>
    <dt>最近成功抓取</dt><dd>${safe(formatTime(successful ? last.finished_at : last?.last_success_at))}</dd>
    <dt>计划时间</dt><dd>每天 08:15（北京时间），以 GitHub 实际触发为准</dd>
    <dt>此次增量</dt><dd>${last && "new_candidates" in last ? `${last.new_candidates} 个新观察链接，${last.changed_versions} 个观察版本` : "暂无记录"}</dd></dl></section></div>
    <section class="panel full"><h2>开放发现与历史轮查</h2><dl class="details">
    <dt>开放检索</dt><dd>${discovery ? `${safe(discovery.provider)} · ${safe(statuses[discovery.status] ?? (discovery.status==="failed" ? "检索失败" : discovery.status))} · 返回 ${discovery.results} 条 · 新线索 ${discovery.new} 条 · 新启用 ${discovery.activated} 个来源` : "暂无运行记录"}</dd>
    <dt>历史轮查</dt><dd>${history.length ? `检查 ${history.length} 个历史入口，可访问 ${history.filter(item=>item.status!=="failed").length} 个` : "暂无运行记录"}</dd>
    <dt>最近加入入口</dt><dd>${dynamic.length ? dynamic.slice(0,5).map(item=>source(item.url,item.name)).join(" · ") : "暂无新增监测入口"}</dd></dl>
    ${discovery?.errors?.length || history.some(item=>item.errors?.length) ? `<details><summary>查看开放检索及历史轮查异常</summary><ul>${[...(discovery?.errors ?? []), ...history.flatMap(item=>item.errors ?? [])].map(e=>`<li>${source(e.url,"入口")} · ${safe(e.type)} · ${safe(e.type ?? "")} ${safe(e.reason)}</li>`).join("")}</ul></details>` : ""}
    ${searchHits.length ? `<details><summary>查看最近的开放索引线索</summary><ul class="list">${searchHits.slice(0,15).map(hit=>`<li>${source(hit.url,hit.title)} <small>${safe(hit.publisher_domain)} · ${safe(hit.publisher_country ?? "媒体来源地未标注")}</small></li>`).join("")}</ul></details>` : ""}</section>
    <section class="panel"><h2>近期发布的政策与实践</h2>${recordList(dated(db.records.filter(row=>row.publication_date)).slice(0,10))}</section>
    <section class="panel full"><h2>历史资料补录</h2>${recordList(dated(db.records.filter(row=>row.verification_status==="已有资料导入")).slice(0,5))}<p><a href="#cn-government">查看全部导入资料</a></p></section>
    <section class="panel full"><h2>监测线索与版本</h2>
    <p class="meta">待核验 ${candidates.filter(item=>candidateStatus(item).includes("待核验")).length} 条。自动发现和原文版本监测独立于正式统计。</p>
    ${candidates.length ? `<ul class="list">${candidates.map(item=>{
      const newestVersion = item.versions.at(-1);
      return `<li>${tag(candidateStatus(item),"pending")} ${source(item.source_url,newestVersion.title)}
      <div class="meta">${safe(item.institution)} · 首次发现 ${safe(formatTime(item.first_seen_at))} · ${item.versions.length} 个观察版本</div>
      <details><summary>核对依据与观察历史</summary>${[...item.versions].reverse().map(version=>`<p class="meta">${safe(formatTime(version.observed_at))} · ${safe(version.format)} · ${safe(version.publication_date ?? "原文发布日期未识别")}</p>
        <blockquote>${safe(version.excerpt)}</blockquote>${tags(version.keywords)}
        ${version.ai_analysis ? `<p class="meta">AI提取 · ${safe(version.ai_analysis.model)} · ${safe(version.ai_analysis.status)} · ${version.ai_analysis.relevant ? "识别为相关" : "识别为不相关"}</p>
        <dl class="details">${Object.entries(version.ai_analysis.fields).map(([name, field])=>`<dt>${safe(name)}</dt><dd>${safe(pretty(field.value))}<br><small>依据 · ${safe(field.evidence)}</small></dd>`).join("")}</dl>` : ""}
        ${Object.entries(version.field_signals ?? {}).map(([name, items])=>`<p class="meta">${safe(name)}（待核） · ${safe(items.join(" · "))}</p>`).join("")}${version.attachments.map(file=>`<p>${source(file.url,file.title)}</p>`).join("")}`).join("")}
        ${item.related_record_ids.map(id=>`<button class="text-button" data-record="${safe(id)}">查看关联正式记录</button>`).join("")}</details></li>`;
    }).join("")}</ul>` : '<p class="empty">暂无持久化监测线索。</p>'}</section>
    <section class="panel full"><h2>监测范围与来源状态</h2>
    <p class="meta">${active} 个启用入口。最近一次报告覆盖 ${results.size} 个，其中 ${[...results.values()].filter(r=>r.status!=="failed").length} 个可解析。</p>
    <div class="scroll" tabindex="0" role="region" aria-label="监测来源状态表"><table><thead><tr><th scope="col">来源</th><th scope="col">监测方式</th><th scope="col">地区</th><th scope="col">最近结果</th></tr></thead>
    <tbody>${db.sources.map(item=>{
      const result = results.get(item.id);
      return `<tr><td>${source(item.url,item.name)}</td><td>${safe(item.mode)}</td><td>${safe(uniq([item.country,item.province]).join(" · "))}</td><td>
      ${safe(item.enabled===false ? item.note ?? "候选来源，尚未启用" : result ? sourceStatus[result.status] : "尚无运行记录")}
      ${result?.errors?.length ? `<details><summary>${result.errors.length} 条异常</summary><ul>${result.errors.map(e=>`<li>${source(e.url,"来源链接")} · ${safe(e.type ?? "")} ${safe(e.reason)}</li>`).join("")}</ul></details>` : ""}</td></tr>`;
    }).join("")}</tbody></table></div></section>`;
}

function downloads() {
  const formats = [["csv","CSV","UTF-8 带 BOM，可用于常用统计工具。"],["xlsx","Excel","包含政策与实践工作表及数据字典。"],["json","JSON","保留空值、数值类型、数组和分项明细。"]];
  return `<header class="intro"><h1>数据下载</h1><p>当前数据库包含 ${db.records.length} 份政策与实践记录。</p></header>
   <div class="grid">${formats.map(([ext,label,caption])=>`<section class="panel"><h2>${label}</h2><p>${caption}</p><p><a class="button" href="./downloads/records.${ext}" download>下载 ${label}</a></p></section>`).join("")}
   <section class="panel"><h2>数据字典</h2><p>字段定义、类型与统计口径。</p><p><a class="button" href="./downloads/dictionary.csv" download>下载数据字典</a></p></section></div>
   <section class="panel"><h2>地区覆盖记录</h2><p>原汇编中单独保存的 ${db.coverage.length} 条检索覆盖记录。</p><p><a class="button" href="./downloads/coverage.json" download>下载覆盖记录 JSON</a></p></section>
   <section class="panel"><h2>自动监测记录</h2><p>包含观测版本、开放索引线索和候选监测来源。</p><p><a class="button" href="./downloads/monitoring.json" download>下载监测记录 JSON</a></p></section>
   <section class="panel full"><h2>使用筛选结果</h2><p>各专题可按地区、机构、政策工具和期间筛选并导出。引用记录时，可附记录编号、来源和核验状态。</p></section>`;
}

function methods() {
  const countries = uniq(db.records.map(row=>row.country)).length;
  const government = uniq(db.records.filter(row=>row.institution_type==="政府").map(row=>row.institution)).length;
  const universities = uniq(db.records.filter(row=>row.institution_type==="高校").map(row=>row.institution)).length;
  const monitor = count(db.sources.filter(row=>row.enabled!==false), row=>db.categories[row.category]);
  return `<header class="intro"><h1>关于平台与研究方法</h1><p>AI Resource Accessibility Observatory</p></header>
    <div class="docs">
    <section class="panel"><h2>收录范围</h2><p>收录国内外政府、高校和教育科研组织降低算力、模型和词元使用成本的政策与实践。一般课程发布、商业产品宣传及缺少直接资源供给内容的新闻不计入。</p><p>数据库覆盖 ${countries} 个国家和地区，已具名政府机构 ${government} 家、高校 ${universities} 所。监测入口分布为 ${safe(monitor.map(([label,n])=>`${label} ${n}`).join(" · "))}。</p></section>
    <section class="panel"><h2>如何核验</h2><p>以政府正式文件、公告和机构服务说明为依据核查政策实际提供的资源。原文未披露的字段保留为空。财务额度保留币种、周期及预算性质。已明示失效、替代的记录保留历史状态。</p><p>自动抓取只生成待核验线索和版本观察。只出现关键词、官方域名或可访问链接，尚不足以确认资料中的政策事实。</p></section>
    <section class="panel"><h2>统计口径</h2><p>文件与政策组使用独立编号。年度申报和实施通知与原政策并列保存，同组政策在政策数量中去重。工具和对象可多选，类别之和可能超过政策组数。</p>
    <p>发布日期、首次收录日期、数据更新时间和网站构建时间分别记录。今日及近 7 日发布指标使用明确到日的资料发布日期。历史资料补录日期单列。</p></section>
    <section class="panel"><h2>原始材料审计</h2><p>第三方原始汇编有 95 行，覆盖 31 个省区市。其中 85 行是政策线索，10 行用于记录原汇编的检索覆盖。全部政策线索可追溯到记录编号。专题同时展示已有资料导入和本站核验记录。导入资料的来源类型基于汇编链接，关键条款仍可复核。</p><p>原汇编综合金额缺乏一致的财政基数和可复算明细。本站保留来源中的年度预算、计划发放额度、资金性质及其他金额口径。</p></section>
    <section class="panel"><h2>监测与更新</h2><p>每天同时检索未限定域名的全球新闻索引、复查已配置的官方栏目或订阅源，并分批轮查历史公开链接。开放索引覆盖取决于收录与语言处理。GDELT 不可用时使用偏英语技术社区的备用索引。官方来源候选需有可访问且相关的栏目或订阅源才自动启用。抓取状态见最新动态。GitHub Actions 定时可能延迟，故障时保留历史库。</p>
    <p>${source("https://github.com/xu450/-ai-resource-observatory","项目仓库")} · ${source("https://github.com/xu450/-ai-resource-observatory/actions","运行历史")}</p></section></div>`;
}

function render() {
  const known = {home:overview,updates,statistics:stats,downloads,methods};
  const raw = location.hash.slice(1);
  if (raw==="main") return;
  const page = Object.hasOwn(db.categories,raw) || Object.hasOwn(known,raw) ? raw : "home";
  document.querySelectorAll(".nav a,.mast-action").forEach(link=>{
    if (link.hash===`#${page}`) link.setAttribute("aria-current","page");
    else link.removeAttribute("aria-current");
  });
  if (Object.hasOwn(db.categories,page)) topic(page);
  else main.innerHTML = known[page]();
  document.title = `${db.categories[page] ?? ({home:"总览",updates:"最新动态",statistics:"统计分析",downloads:"数据下载",methods:"研究方法"})[page]} · AI Resource Accessibility Observatory`;
}
document.addEventListener("click", event=>{
  const trigger = event.target.closest("[data-record]");
  if (trigger) openRecord(trigger.dataset.record);
  const format = event.target.closest("[data-export]")?.dataset.export;
  if (format) download(filtered,db.dictionary.map(field=>field.field),format);
});
window.addEventListener("hashchange", ()=>{
  if (!db || location.hash==="#main") return;
  if (dialog.open) dialog.close();
  render();
  main.focus({preventScroll:true});
  window.scrollTo(0,0);
});
try {
  const response = await fetch("./observatory.json");
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  db = await response.json();
  if (location.hash==="#main") history.replaceState(null,"","#home");
  render();
} catch (error) {
  main.innerHTML = '<p class="empty" role="alert">数据库加载失败。请刷新页面后重试。</p>';
  console.error(error);
} finally {
  main.removeAttribute("aria-busy");
}
