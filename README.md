# 人工智能资源普惠政策与实践观察平台

AI Resource Accessibility Observatory 追踪政府与高校对公共算力、模型、Token 和其他 AI 资源的供给。使用 Python 和可版本控制的 JSON 数据库构建静态网站，部署目标是现有 GitHub Pages 仓库。网站运行和定时更新无需本地 Mac 在线。

- [目标仓库](https://github.com/xu450/-ai-resource-observatory)
- [目标网站](https://xu450.github.io/-ai-resource-observatory/)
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

政策文件用 `record_id` 标识，原文、实施细则和申报批次通过 `policy_id` 归组。覆盖率是样本覆盖率。统计工具、对象和年度时分别使用说明列出的分母。原文没有披露的值留空。区分币种、周期和资助基数，避免将经费的计划额度或不同币种相加。

## 手动抓取及维护来源

```sh
python scripts/crawl.py
python scripts/crawl.py --source wuhan-notices --probe --report .local/source-probe.json
python scripts/validate.py
python scripts/build.py
```

来源可配置为 `html`、`feed`（RSS/Atom）、`sitemap` 或 `document`。增加来源前确认公开页面及所属机构，核实 `hosts`、`category`、地区和入口。带页面选择器时，配置 `selector`。先用 `--source <来源编号> --probe` 查看解析结果。来源失效可设置 `"enabled": false` 保留旧线索。RSS、站点地图和动态栏目可发现增量，范围以网站的运行报告为准。

抓取程序遵守来源 robots 指示，限制频率和文件体积，不使用登录态。超时、拒绝访问、附件提取失败等异常写入报告。PDF 使用文字层，动态页面、扫描件或访问受限页面需要人工核对。全部来源失败时进程返回失败并保持有效数据。按需检查 `.local/crawl-report.json` 的原因，修订来源配置或暂缓该入口。确认新报告时可用 `--report` 保留上一份结果。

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

工作流在每天北京时间 08:15（UTC 00:15）计划执行。手动运行可仅部署。正式记录由人工核验更新，云端在真实增量发生时提交待核验线索与版本，同一工作流内部署以避免依赖令牌触发第二次运行。完整捕获和部分成功的报告会保留在 Actions 产物中。失败运行可在日志定位抓取、校验、构建、推送和部署步骤。GitHub 的计划任务可能延迟，公开仓库长期不活跃时计划任务可能停用。

本项目使用公开来源和 GitHub Pages、Actions 的公开仓库服务，无付费搜索 API、数据库服务或单独服务器。首次手动完成与首次实际定时运行应分别核查。[GitHub Pages 工作流说明](https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages)
