"""Conservatively publish evidence-backed observations from configured official sources."""
import re
from urllib.parse import urlsplit

from db import DATA, ROOT, digest, normalize_url, now, ordered_record, read, records, update_lock, write, VERIFIED
from validate import validate


def literal(fields, name):
    item = fields.get(name, {})
    value, evidence = item.get('value'), item.get('evidence', '')
    if not isinstance(value, str) or not value.strip() or value not in evidence:
        return None
    return value.strip()


def compact(value):
    return re.sub(r'[^\w\u4e00-\u9fff]', '', value.casefold())


def build_record(item, sources, existing):
    host = urlsplit(item['source_url']).hostname
    source = sources.get(item['source_id'])
    if item['source_id'] in {'global-discovery', 'history-rotation'}:
        source = next((row for row in sources.values() if host in row['hosts']
                       and row['category'] == item['category']), None)
        if not source:
            verified = {
                (row['institution'], row['country'], row.get('province'))
                for row in existing
                if row['category'] == item['category'] and row['source_url']
                and row['source_type'] == '官方原文' and row['institution']
                and row['verification_status'] == VERIFIED
                and urlsplit(row['source_url']).hostname == host
            }
            if len(verified) != 1:
                return None
            institution, country, province = next(iter(verified))
            source = {'institution': institution, 'country': country,
                      'province': province, 'hosts': [host]}
    if not source or host not in source['hosts'] or source.get('category', item['category']) != item['category']:
        return None
    version = item['versions'][-1]
    analysis = version.get('ai_analysis') or {}
    if analysis.get('relevant') is not True:
        return None
    fields = analysis.get('fields', {})
    title = literal(fields, 'title')
    institution = literal(fields, 'institution')
    target = literal(fields, 'target_group')
    method = literal(fields, 'support_method')
    instrument = literal(fields, 'instrument_type')
    if not all((title, institution, target, method, instrument)):
        return None
    registered = compact(source['institution'])
    claimed = compact(institution)
    if not registered or not claimed or not (claimed == registered or (len(claimed) >= 4 and claimed in registered)):
        return None
    resource = r'算力|智算|模型|词元|tokens?\b|\bai\b|artificial intelligence|compute|credits?'
    provision = (r'提供|开放|支持|发放|补贴|资助|免[费收]|配额|获得|赠送|可申领|可申请|'
                 r'provid(?:e|es|ing)|offer|grant|access|free|fund|subsid|allocat|eligible|available')
    method_evidence = fields['support_method']['evidence']
    if not re.search(resource, instrument + ' ' + method_evidence, re.I) or not re.search(provision, method_evidence, re.I):
        return None
    umbrella = r'\b(?:strategy|action plan|roadmap)\b|战略|行动计划|总体规划'
    if re.fullmatch(umbrella, instrument, re.I) and not re.search(umbrella, method_evidence, re.I):
        return None
    url = normalize_url(item['source_url'])
    published = version.get('publication_date')
    for row in existing:
        if row['source_url'] and url == normalize_url(row['source_url']):
            return None
        # An ancillary link can point to a different, independently published file.
        # Recognize reposts by issuer and exact normalized title, allowing distinct dated editions.
        previous_date = row.get('publication_date')
        if (compact(row['institution'] or '') == claimed and compact(row['title']) == compact(title)
                and (not published or not previous_date or published == previous_date)):
            return None
    key = 'auto-' + digest(url)[:20]
    stamp = now()[:10]
    values = {'record_id': key, 'policy_id': key, 'title': title, 'institution': institution,
              'institution_type': '政府' if item['category'].endswith('government') else '高校',
              'category': item['category'], 'country': source['country'], 'province': source.get('province'),
              'level': '未判定', 'document_type': '公开资料', 'publication_date': version.get('publication_date'),
              'instrument_type': [instrument], 'target_group': [target], 'support_method': method,
              'summary': method,
              'evidence_excerpt': fields['support_method']['evidence'], 'source_url': url,
              'source_type': '官方原文', 'verification_status': '自动提取',
              'first_seen_at': item['first_seen_at'][:10], 'last_checked_at': stamp}
    # Amounts must retain their own units and an explicit context in the supporting sentence.
    money = r'(?:[￥¥$€£]\s*\d|\d[\d,.]*\s*(?:万|亿)?元|\d[\d,.]*\s*(?:USD|EUR|GBP|CNY|dollars?|euros?)\b)'
    checks = {
        'subsidy_ratio': (r'\d[\d., ]*[%％]', r'补贴|资助|报销|subsid|reimburse|eligible costs'),
        'subsidy_cap': (money, r'上限|最高|不超过|up to|cap|maximum'),
        'budget': (money, r'预算|资金总额|总预算|budget|total funding'),
        'token_quota': (r'\d[\d,. ]*\s*(?:万|亿|million|billion)?\s*(?:tokens?\b|词元)', r'额度|配额|每|免费|quota|limit|per |free'),
        'quota_period': (r'每(?:日|天|周|月|季|年)|per (?:day|week|month|quarter|year)|(?:daily|weekly|monthly|annual)', r'额度|配额|词元|token|quota|credit'),
        'funding_source': (r'.', r'经费来源|预算来源|由.{1,35}(?:出资|资助)|funded by|funding from'),
    }
    for field, (unit, context) in checks.items():
        value = literal(fields, field)
        evidence = fields.get(field, {}).get('evidence', '')
        same_scope = field == 'funding_source' or method in evidence or (value and value in method_evidence)
        if value and same_scope and re.search(unit, value, re.I) and re.search(context, evidence, re.I):
            values[field] = value
    return ordered_record(values)


def main():
    with update_lock():
        validate()
        state = read(DATA / 'pending.json')
        sources = {row['id']: row for row in read(ROOT / 'sources' / 'sources.json') if row.get('enabled', True)}
        policies, practices = (read(DATA / name) for name in ('policies.json', 'practices.json'))
        all_rows = records()
        added = []
        for item in state['candidates'].values():
            row = build_record(item, sources, all_rows)
            if row:
                (policies if row['category'].endswith('government') else practices).append(row)
                all_rows.append(row)
                added.append(row['record_id'])
        if added:
            validate(official=all_rows, pending=state)
            write(DATA / 'policies.json', policies)
            write(DATA / 'practices.json', practices)
        print('自动入库', len(added), *added)


if __name__ == '__main__':
    main()
