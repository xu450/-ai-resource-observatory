# 人工智能资源普惠政策与实践观察平台

AI Resource Accessibility Observatory 追踪政府与高校对公共算力、模型、Token 和其他 AI 资源的供给。使用 Python 和可版本控制的 JSON 数据库构建静态网站，部署目标是现有 GitHub Pages 仓库。网站运行和定时更新无需本地 Mac 在线。

- [目标仓库](https://github.com/xu450/-ai-resource-observatory)
- [正式网站](https://xu450.github.io/-ai-resource-observatory/)
- [云端运行历史](https://github.com/xu450/-ai-resource-observatory/actions)

## 本地预览与检查

在项目目录运行：

```sh
python3 -m venv .local/venv
source .local/venv/bin/activate
python -m pip install -r requirements.txt
python scripts/validate.py
python -m unittest discover -s tests -v
python scripts/build.py
python -m http.server 8765 --bind 127.0.0.1 --directory dist
```

访问 [本地总览](http://127.0.0.1:8765/)。相对链接兼容 GitHub Pages 项目子路径。浏览器验收脚本可针对本机预览，参数为网站地址，需另用安装了 Playwright 和 Chromium 的 Python 运行。

```sh
python tests/browser_qa.py http://127.0.0.1:8765/
```

## 正式数据与本地原资料

| 文件 | 用途 |
| --- | --- |
| `data/policies.json` | 国内外政府支持文件 |
| `data/practices.json` | 国内外高校与教育科研组织实践 |
| `data/pending.json` | 公开监测线索、原文观察历史及内容哈希 |
| `data/dictionary.csv` | 核心与扩展字段的名称、类型与口径 |
| `sources/sources.json` | 栏目、订阅、站点地图或原文的监测配置 |
| `sources/keywords.json` | 中英文词组识别和排除词组 |

原始第三方 HTML 及私人研究材料留在本地。运行 `python scripts/import_seed.py` 解析原始 HTML 的 95 行数据，在 `.local/seed-audit.json` 生成逐行编号、覆盖情况、URL 重用及正式记录映射。可为命令传入另一个合法的本地原文件路径。85 行是政策线索，10 行是覆盖记录。保留原数据文件，运行 `python scripts/import_seed.py --publish` 可重复执行公开事实的增量导入。已关联事实按编号去重，导入的条目单独标记来源与核验状态。覆盖记录仅用于数据下载与方法说明。原版金额合计缺少一致的口径和逐项证据，本站只使用独立核验的分项金额。

以 `record_id` 标识的独立资料为统计单位，首页、专题、筛选结果、统计图和导出使用同一口径。政策原文、实施细则、申报通知、补充说明和正式修订各计一次。`policy_id` 仅用于关联。自动入库按文件来源及文件身份识别重复。工具和对象允许多选，每份资料在每个适用类别内计一次，类别数不能相加作为资料总数。覆盖率是样本覆盖率。原文没有披露的值留空。区分币种、周期和资助基数，避免将经费的计划额度或不同币种相加。

## 手动抓取及维护来源

```sh
python scripts/crawl.py
python scripts/crawl.py --source wuhan-notices --probe --report .local/source-probe.json
python scripts/validate.py
python scripts/build.py
```

来源可配置为 `html`、`feed`（RSS/Atom）、`sitemap` 或 `document`。增加来源前确认公开页面及所属机构，核实 `hosts`、`category`、地区和入口。带页面选择器时，配置 `selector`。先用 `--source <来源编号> --probe` 查看解析结果。来源失效可设置 `"enabled": false` 保留旧线索。RSS、站点地图和动态栏目可发现增量，范围以网站的运行报告为准。

完整运行包含三层。开放发现向免费 GDELT DOC 2.0 发送一组轮换的资源可及性检索词，检索覆盖其机器翻译新闻索引，查询不限定域名。GDELT 访问失败时，降级为 Algolia 的 Hacker News 公开链接索引。备用索引偏向英语技术社区，能返回跨域链接，但其政策覆盖较窄。[备用检索接口](https://hn.algolia.com/api)

词表支持中文、英文、德语、法语、日语、韩语、西班牙语和葡萄牙语页面识别。固定监测检查已经配置的官方栏目、订阅源或原文。历史轮查分批检查已有公开链接，记录页面指纹及额度、资金、支持对象等条款线索。

索引返回的标题、链接和来源地属于待复核线索。新机构域名在有公网页面、相关正文及独立可解析的相关栏目或订阅源时可进入自动监测，其他结果保留为候选。媒体来源地与政策实施地可能不同。来源或解析失败单列。索引覆盖和各站点访问条件限制发现范围。[GDELT 接口说明](https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/)

如确需扩展索引，可为 `scripts/discovery.py` 的检索入口添加同一结构的可选搜索适配器。Brave Search API 可覆盖网页及新闻，官方 Search 计划列出每 1,000 次 5 美元和每月 5 美元抵扣额。每日一查询约 30 或 31 次每月，按标价约 0.15 或 0.155 美元，低于该档抵扣额。开通仍需持卡人操作，并须按服务条款确认可留存的元数据。项目当前只运行免费公开索引模式。[Brave Search 价格及额度](https://brave.com/search/api/)

抓取程序遵守来源 robots 指示，限制频率和文件体积，不使用登录态。超时、拒绝访问、附件提取失败等异常写入报告。PDF 使用文字层，动态页面、扫描件或访问受限页面需要人工核对。全部来源失败时本地命令返回失败并保持有效数据。云端会保留已有数据库和最后一次成功时间，仍可刷新故障报告。按需检查 `.local/crawl-report.json` 的原因，修订来源配置或暂缓该入口。确认新报告时可用 `--report` 保留上一份结果。

## 核验、改版与恢复

打开待核验条目的官方链接，验证标题、发布单位、日期、文件类型和条款。确认政策、适用资格、补贴基数、比例、币种、周期和资金性质。原文短摘需能定位关键事实。以现有记录与字典为模板，将核验结果保存为 `.local/reviewed.json`。每批分别处理政府或高校记录。

```sh
python scripts/review.py .local/reviewed.json
python scripts/validate.py
python -m unittest discover -s tests -v
python scripts/build.py
```

校订保留首次发现日期。新文件或替代版本用新记录编号并建立关联，旧版可标记为历史政策。对确认的替代关系，在新版本的 `supersedes` 列出旧编号。有同源正式记录时，构建阶段将监测条目与它连结。来源不可达留在运行报告，正式记录保留最近确认的事实。

本地变更前的快照在 `.local/backups/`。恢复时，先保留当前文件副本，再从对应快照复制到 `data/` 并运行完整校验和构建。已推送变更通过 Git 历史追溯，使用纠正提交恢复受影响的文件。部署失败可在 Actions 检查失败步骤；发布产物始终由 `dist/` 重建。

## 云端部署及定时运行

首次公开前核对 Git 暂存清单，并由仓库所有者确认。向现有仓库的 `main` 分支推送已通过检查的文件。在仓库 **Settings → Pages → Build and deployment → Source** 选择 **GitHub Actions**。在 **Actions → 观测数据更新与 Pages 发布 → Run workflow** 选择 `main`，保持“执行真实联网抓取”勾选。查看抓取、数据校验、持久化、构建及部署步骤，并打开部署输出的 HTTPS 地址核对静态资源。

工作流计划每六小时执行，即北京时间 02:15、08:15、14:15、20:15。手动运行可仅部署。本站核验记录由人工核对更新，云端在发现真实增量时提交监测条目、开放检索结果、来源候选及版本，同一工作流内部署以避免依赖令牌触发第二次运行。完整捕获和部分成功的报告会保留在 Actions 产物中。失败运行可在日志定位抓取、校验、构建、推送和部署步骤。GitHub 的计划任务可能延迟，公开仓库长期不活跃时计划任务可能停用。

本项目使用公开来源和 GitHub Pages、Actions 的公开仓库服务，无付费搜索 API、数据库服务或单独服务器。首次手动完成与首次实际定时运行应分别核查。[GitHub Pages 工作流说明](https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages)


## AI 辅助识别

定时和手动抓取后，DeepSeek 优先分析来源明确、政策特征明显的公开正文，分析时间预算约 8 分钟，每轮最多尝试 24 次；其余候选留待后续。相同正文复用以往分析。字段证据须能定位至原文，符合条件的记录标记为“自动提取”，人工核验状态由人工校订。已有 OAIRoute 兼容接口仅在高相关资料的核心字段不足、复杂材料或 DeepSeek 处理失败时调用 Gemini，每轮最多 4 次；失败后保留 DeepSeek 可用结果。模型调用由仓库 Secrets 和 Variables 配置。计划每 6 小时更新，备用触发依据最近有效抓取时间去重；手动联网更新可直接运行。

常规 Tavily 检索按四专题执行 7 天窗口，周一和每月首日的首轮分别追加 30 天与 90 天补检（重合时执行 90 天）。手动运行可勾选“同时补检最近90天”。链接先筛选去重，模型优先处理已确认来源和带额度信号的资料，相同正文复用已有分析。新域名可进入候选处理；正式自动收录需要明确来源身份和关键字段原文依据。

### AI 复核与分流归档

运行 `python scripts/triage.py` 可在本地只读查看分流结果。定时流程在提取后调用 `scripts/auto_publish.py`，共用相同的来源校验、归档、文号和正文去重逻辑。自动收录须有可追溯的机构及资源供给、支持措施或建设进度。未披露的金额、对象、额度或日期留空。筹建、已发布、开放申领、拟立项和已兑付按证据分别标记。可追溯的全文转发单独标注来源，已收录文件的转载仅关联。新文件可通过上位文号匹配政策组，仍独立计数。

首页的监测线索按链接归并，含存档及已收录来源。人工复核仅处理正文错配、主体不明和关键条款冲突。收录依据不足的搜索命中留给自动补查。下载监测 JSON 中的 `routing` 是当前分流结果。已处理线索的 `resolution` 保存关联编号、理由及正文哈希。正文变更后重新判断，历史证据保留。
