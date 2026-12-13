"""Evidence-based routing of latest observations. No network or database writes."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
import re
from urllib.parse import urlsplit

from auto_publish import build_record, compact, duplicate_record, literal
from db import DATA, LOCAL, ROOT, normalize_url, read, write
from validate import validate

ROUTES = ('拟入库', '关联存档', '条款变化', '二手报道', '不相关', '待人工复核', '待自动处理')
RESOURCE = re.compile(r'算力|智算|词元|模型券|语料券|Token|大模型|ChatGPT|Claude|AI Credits|compute access|AI tools|KI-Inferenz', re.I)
NOTICE = re.compile(r'关于印发|申报通知|实施方案|管理办法|补充说明|申请指南|申领通知')
NOISE = re.compile(r'选型|怎么用|用法|省预算|测评|定价|计费|换算|折扣|优秀级语料库|书展|价格|student discount|pricing|best AI|free tier|market size|readme\.md', re.I)
MEDIA = re.compile(r'报道|记者|解读|观察|新闻|[！!]|意味着什么|如何|为何|能干什么|会改变什么|为什么|[？?]|日报|新华社|中新网')
TERMS = ('token_quota', 'quota_period', 'subsidy_ratio', 'subsidy_cap', 'budget', 'target_group', 'support_method')
# Exact service hosts independently checked for service attribution. No domain suffix trust.
SERVICES = {'its.hku.hk': ('HKU', '中国香港'), 'itcc.uni-koeln.de': ('Universität zu Köln', '德国'),
            'it.rutgers.edu': ('Rutgers', '美国')}


def changes(versions):
    fields = [v.get('ai_analysis', {}).get('fields', {}) for v in versions]
    current = fields[-1]
    before = fields[-2] if len(fields) > 1 else {}
    changes = {}
    for key in TERMS:
        old, new = literal(before, key), literal(current, key)
        if not old or not new or compact(old) == compact(new):
            continue
        if key in ('target_group', 'support_method'):
            # Wording and different text windows alone are not substantive changes.
            if not re.search('改为|调整为|扩大至|不再|仅限|no longer|now limited|expanded to',
                             current[key]['evidence'], re.I):
                continue
        else:
            pattern = r'\d+(?:\.\d+)?|万|亿|每[年月周日]|monthly|weekly|daily|annual|[%％]|[$€£]'
            def terms(field):
                return re.findall(pattern, field['evidence'].lower().replace(',', ''))
            if terms(before[key]) == terms(current[key]):
                continue
        changes[key] = [before[key]['evidence'], current[key]['evidence']]
    quota = current.get('token_quota', {}).get('evidence', '')
    period = current.get('quota_period', {}).get('evidence', '')
    if re.search('之初|原为|此前', quota) and re.search('调整到|调整为|改为', period):
        changes['quota_period'] = [quota, period]
    return changes


def service_evidence(item):
    """Recover only literal first-party service statements, never inferred quantities."""
    host = urlsplit(item['source_url']).hostname
    if item['category'] != 'world-university' or host not in {*SERVICES, 'uit.stanford.edu'}:
        return None
    v = item['versions'][-1]
    a = v.get('ai_analysis', {})
    fields = a.get('fields', {})
    target = literal(fields, 'target_group')
    if not target:
        evidence = fields.get('target_group', {}).get('evidence', '')
        target = evidence.partition(' have free access')[0] if ' have free access' in evidence else None
    if not a.get('relevant') or not target:
        return None
    institution, country = SERVICES.get(host, ('Stanford', '美国'))
    quotes = [fields.get(k, {}).get('evidence', '') for k in ('target_group', 'support_method')]
    method = next((q for q in quotes if re.search(
        r'remain available to all|will be available to|have free access|at no additional cost|receive free monthly|werden .*bereitgestellt', q, re.I)), '')
    if re.search(r'no longer|not available|not eligible|will not|nicht bereitgestellt', method, re.I):
        return None
    if not method or not any(institution in s for s in [v['title'], *quotes]):
        return None
    if not re.search(r'staff|faculty|students|Beschäftigte', target, re.I):
        return None
    # Keep the entitlement and its restrictions in context.
    def quote(value, evidence=None):
        return {'value': value, 'evidence': evidence or value}
    instrument = next((m for s in [method, v['title']]
                       if (m := re.search(r'ChatGPT Edu|AI Credits|KI-Inferenz\.nrw|Artificial Intelligence|AI Tools', s, re.I))), None)
    if not instrument:
        return None
    recovered = dict(title=quote(v['title']), institution=quote(institution, next(
        s for s in [v['title'], *quotes] if institution in s)),
        target_group=quote(target, quotes[0]), support_method=quote(method),
        instrument_type=quote(instrument.group(), instrument.string))
    source = dict(institution=institution, hosts=[host], country=country, category=item['category'])
    candidate = dict(item, source_id='service', versions=[dict(v, ai_analysis=dict(a, fields=recovered))])
    row = build_record(candidate, {'service': source}, [])
    if row and not literal(fields, 'publication_date'):
        row['publication_date'] = None
    return row


def identity(url):
    parts = urlsplit(normalize_url(url))
    return parts._replace(path=parts.path.rstrip('/') or '/').geturl()


def classify(state, rows, sources):
    primary, related, titles, bodies = (defaultdict(set) for _ in range(4))
    by_id = {r['record_id']: r for r in rows}
    def index(r):
        rid = r['record_id']
        if r['source_url']:
            primary[identity(r['source_url'])].add(rid)
        for link in r['reference_urls'] or []:
            related[identity(link)].add(rid)
        titles[compact(r['title'])].add(rid)
    for row in rows:
        index(row)
    candidates = state['candidates']
    for i in candidates.values():
        url = identity(i['source_url'])
        for v in i['versions']:
            bodies[v['content_sha256']].update(primary[url])
    # A referenced article may be syndicated on other domains.
    syndicated = defaultdict(set)
    for item in candidates.values():
        title = compact(re.split(r'[_｜]', item['versions'][-1]['title'])[0])
        if len(title) >= 16:
            syndicated[title].update(item['related_record_ids'])
    manual = {}
    decisions, proposals = [], []
    hits = state.get('search_hits', {})
    seen = {}
    for key in dict.fromkeys([*candidates, *hits]):
        item = candidates.get(key)
        hit = hits.get(key, {})
        version = item['versions'][-1] if item else hit
        title = version['title']
        url = normalize_url(item['source_url'] if item else hit['url'])
        ai = version.get('ai_analysis', {})
        fields = ai.get('fields', {})
        text = title + ' ' + version.get('excerpt', '')
        canonical = identity(url)
        if not item and canonical in seen:
            seen[canonical].setdefault('alternate_urls', []).append(url)
            continue
        ids = set(primary[canonical])
        refs = set(related[canonical]) | set(item['related_record_ids'] if item else [])
        if item:
            ids.update(bodies[version['content_sha256']])
        name = compact(re.split(r'[_｜]', title)[0])
        refs.update(syndicated.get(name, ()))
        if not ids:
            for t, matches in titles.items():
                if len(t) >= 12 and (name == t or name.endswith('印发' + t + '的通知')
                                     or name.replace('高新技术产业开发区','高新区').endswith('印发'+t+'的通知')):
                    ids.update(rid for rid in matches if not version.get('publication_date')
                               or not by_id[rid]['publication_date']
                               or version['publication_date'] == by_id[rid]['publication_date'])
        display = (literal(fields, 'title') or title) if title.rstrip('：') == '最新公告' else title
        result = dict(title=display, url=url, has_body=bool(item), model=ai.get('model'))
        decisions.append(result)
        seen[canonical] = result
        def route(kind, reason, linked=()):
            result.update(route=kind, reason=reason, record_ids=sorted(linked))
        if item:
            result['hash'] = version['content_sha256']
        if item and (ids or refs) and (diff := changes(item['versions'])):
            result['changes'] = diff
            route('条款变化', '关联资料中的条款有差异，单列核对，不更新正式记录', ids | refs)
            continue
        resolution = (item or hit).get('resolution')
        if resolution and resolution.get('hash') == version.get('content_sha256'):
            route('关联存档', resolution['reason'], [resolution['record_id']])
            continue
        number = literal(fields, 'document_number')
        if number:
            ids.update(r['record_id'] for r in by_id.values()
                       if r.get('document_number') and compact(r['document_number']) == compact(number))
        if ids:
            route('关联存档', '原文链接、正文或文件标题与已有资料一致', ids | refs)
            continue
        issuer, document = literal(fields, 'institution'), literal(fields, 'title')
        existing = rows + proposals
        if issuer and document and not refs:
            match = duplicate_record(existing, url, compact(issuer), document, version.get('publication_date'))
            if match:
                route('关联存档', '同机构、同标题且无不同日期依据', [match['record_id']])
                continue
        if ai.get('relevant') and literal(fields, 'support_method'):
            evidence = fields['support_method']['evidence']
            if re.search(r'上一篇[：:]|下一篇[：:]|相关文章[：:]', evidence):
                route('待人工复核', '供给条款命中导航或相邻文章，正文可能错配')
                continue
            if literal(fields, 'conflict'):
                route('待人工复核', '同一主体同一适用范围的条款冲突')
                result['evidence'] = fields['conflict']['evidence']
                continue
        row = build_record(item, sources, existing) if item else None
        if not row and item:
            row = service_evidence(item)
            if row:
                match = duplicate_record(existing, url, compact(row['institution']), row['title'], row['publication_date'])
                if match:
                    route('关联存档', '同机构、同标题且无不同日期依据', [match['record_id']])
                    continue
        if refs and not (row and (NOTICE.search(title) or number or row.get('related_record_ids'))):
            route('关联存档', '已有来源关联，保留参考链接', refs)
        elif row:
            try:
                validate(official=rows + proposals + [row], pending=state)
            except ValueError:
                route('待自动处理', '字段校验未通过，保留待自动补查')
                continue
            proposals.append(row)
            by_id[row['record_id']] = row
            index(row)
            bodies[version['content_sha256']].add(row['record_id'])
            result['evidence'] = row['evidence_excerpt']
            result['proposed_id'] = row['record_id']
            result['original_quotes'] = {k: field['evidence'] for k, field in fields.items()
                                         if k in ('target_group', 'support_method', 'institution', 'publication_date')
                                         and field.get('evidence')}
            route('拟入库', '提供方和资源措施或进度有原文依据，已通过去重及正式字段校验')
        elif '/tag/' in url or 'Hands-On Lab' in title or '提案摘编' in title:
            route('不相关', '标签页、活动或建议，缺少实际供给条款')
        elif not item and not RESOURCE.search(title) and not re.search(
                r'人工智能|智能体|推理|普惠|算法|算力|超算|计算|计算机|人工智慧|智能计算|模型|\bai\b|\bki\b|'
                r'\bia\b|llm|gpu|copilot|gemini|gpt|openai|inference|generativ|comput|rechen|intellig|'
                r'intelig|\bapi\b|\bhpc\b|인공지능|生成|[Ａａ][Ｉｉ]', title, re.I):
            route('不相关', '仅标题初筛，未发现 AI 资源供给信号，保留链接供后续重判')
        elif ai.get('relevant') is False or NOISE.search(title):
            route('不相关', '正文未识别直接资源供给' if ai.get('relevant') is False else '标题指向选购教程、市场资讯等非供给资料')
        elif (ai.get('relevant') and not issuer and literal(fields,'support_method') and RESOURCE.search(text)
              and (item['source_id'] in sources or NOTICE.search(title))):
            route('待人工复核', '供给措施有依据，但未能识别提供机构')
        elif NOTICE.search(title) and RESOURCE.search(text) and not MEDIA.search(title):
            if name in manual:
                result['duplicate_of'] = manual[name]
                route('二手报道', '同一待查文件的转载，保留链接，合并复核')
            else:
                manual[name] = url
                route('待自动处理', '继续查找可追溯的原文')
        elif (ai.get('relevant') and literal(fields, 'target_group') and literal(fields, 'support_method')
              and (item['source_id'] in sources or re.search(r'\.gov\.cn$', urlsplit(url).hostname))
              and re.search(r'算力券|补贴|access to|free |subsid', str(fields), re.I)):
            route('待自动处理', '待补充机构发布依据或核对原文')
        elif item and item['source_id'] in sources:
            route('待自动处理', '机构资料缺少直接供给依据，待补查')
        elif (RESOURCE.search(text) and (MEDIA.search(title) or re.search(
                r'(^|\.)(sohu.com|qq.com|163.com|ifeng.com|36kr.com|sina.com.cn|baijiahao.baidu.com)$',
                urlsplit(url).hostname))) or (ai.get('relevant') and not re.search(
                r'\.(gov|edu|ac)\.|\.edu$|\.gov$|\.canada\.ca$', urlsplit(url).hostname)):
            route('二手报道', '报道或第三方转述，不能作为发放机构原文')
        else:
            route('待自动处理', '正文或模型依据不足，保留自动补查' if item else '只有搜索命中，待获取有效正文')
    counts = Counter(d['route'] for d in decisions)
    return dict(formal=len(rows), monitored=len(decisions), candidates=len(candidates), search_hits=len(hits), counts={k: counts[k] for k in ROUTES},
                proposals=proposals, decisions=decisions)


def preview(state, rows):
    sources = {s['id']: s for s in read(ROOT/'sources'/'sources.json') if s.get('enabled', True)}
    return classify(state, rows, sources)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=DATA)
    folder = parser.parse_args().data
    rows = read(folder/'policies.json') + read(folder/'practices.json')
    state = read(folder/'pending.json')
    validate(official=rows, pending=state)
    report = preview(state, rows)
    write(LOCAL/'triage-preview.json', report)
    print(report['formal'], report['monitored'], report['counts'])
