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


def duplicate_record(existing, url, claimed, title, published):
    for row in existing:
        if row['source_url'] and url == normalize_url(row['source_url']):
            return row
        # An ancillary link can point to a different, independently published file.
        # Recognize reposts by issuer and exact normalized title, allowing distinct dated editions.
        previous_date = row.get('publication_date')
        if (compact(row['institution'] or '') == claimed and compact(row['title']) == compact(title)
                and (not published or not previous_date or published == previous_date)):
            return row
    return None


def stage(evidence):
    for label, pattern in (
        ('拟立项', r'拟立项|拟支持项目公示'),
        ('筹建', r'筹建|计划.{0,24}(?:运行|投产|上线)|under construction|planned to launch'),
        ('已兑付', r'已(?:完成)?兑付|已拨付|have been disbursed'),
        ('申报已截止', r'已截止|申报结束|applications? closed'),
        ('开放申领', r'开放申领|即日起受理|开始申报|applications? (?:are )?open'),
        ('已开放', r'已开放|现已上线|now available'),
        ('已发布', r'现予公布|现将.{1,90}印发|已发布|has released'),
    ):
        if re.search(pattern, evidence, re.I):
            return label
    return None


def build_record(item, sources, existing):
    host = urlsplit(item['source_url']).hostname
    source = sources.get(item['source_id'])
    version = item['versions'][-1]
    analysis = version.get('ai_analysis') or {}
    if analysis.get('relevant') is not True:
        return None
    fields = analysis.get('fields', {})
    institution = literal(fields, 'institution')
    number = literal(fields, 'document_number')
    title = literal(fields, 'title') or version.get('title')
    if not title or not institution or '版权所有' in fields['institution']['evidence']:
        return None
    source_type = '官方原文'
    if item['source_id'] in {'global-discovery', 'history-rotation'}:
        source = next((row for row in sources.values() if host in row['hosts']
                       and row['category'] == item['category']), None)
        if not source:
            verified = {
                (row['institution'], row['country'], row.get('province'))
                for row in existing
                if row['category'] == item['category'] and row['source_url']
                and row['source_type'] in {'官方原文', '机构公告'} and row['institution']
                and row['verification_status'] == VERIFIED
                and urlsplit(row['source_url']).hostname == host
            }
            if len(verified) == 1:
                provider, country, province = next(iter(verified))
                source = {'institution': provider, 'country': country, 'province': province, 'hosts': [host]}
            elif item['category'] == 'cn-government' and re.search(r'政府|委员会|厅$|局$|部$|办公室$', institution):
                if not host.endswith('.gov.cn'):
                    # Require an attributed decision, document number and issuing formula, not a news mention.
                    signature = literal(fields, 'signature')
                    if not (signature and institution in signature and number and '印发' in title
                            and re.search(r'〔20[0-9]{2}〕[0-9]+号', number)
                            and re.search(r'现将|遵照执行', fields['signature']['evidence'])):
                        return None
                    source_type = '全文转发'
                source = {'institution': institution, 'country': '中国', 'hosts': [host]}
            else:
                return None
    if not source or host not in source['hosts'] or source.get('category', item['category']) != item['category']:
        return None
    target = literal(fields, 'target_group')
    method = literal(fields, 'support_method')
    instrument = literal(fields, 'instrument_type')
    if not method and not fields.get('support_method', {}).get('value'):
        method = literal(fields, 'policy_status')
    if not method:
        return None
    registered = compact(source.get('institution') or '')
    claimed = compact(institution)
    if not registered or not claimed or not (claimed == registered or (len(claimed) >= 4 and claimed in registered)):
        return None
    resource = r'算力|智算|模型|词元|tokens?\b|\bai\b|artificial intelligence|compute|credits?|ChatGPT|KI-Inferenz'
    provision = (r'提供|开放|支持|发放|补贴|资助|免[费收]|配额|获得|赠送|可申领|可申请|建设|筹建|拟立项|兑付|拨付|启动|投运|construction|launch|'
                 r'provid(?:e|es|ing)|offer|grant|access|free|fund|subsid|allocat|eligible|available|bereitgestellt')
    method_evidence = fields['support_method' if literal(fields, 'support_method') else 'policy_status']['evidence']
    if not instrument:
        match = re.search(r'算力券|模型券|词元券|AI credits|API credits|算力|大模型|tokens?|compute', method_evidence + ' ' + title, re.I)
        if not match:
            return None
        instrument = match[0]
    if not re.search(resource, instrument + ' ' + method_evidence, re.I) or not re.search(provision, method_evidence, re.I):
        return None
    umbrella = r'\b(?:strategy|action plan|roadmap)\b|战略|行动计划|总体规划'
    if re.fullmatch(umbrella, instrument, re.I) and not re.search(umbrella, method_evidence, re.I):
        return None
    url = normalize_url(item['source_url'])
    published = version.get('publication_date') if source_type != '全文转发' else None
    if number and any(r.get('document_number') and compact(r['document_number']) == compact(number) for r in existing):
        return None
    if duplicate_record(existing, url, claimed, title, published):
        return None
    key = 'auto-' + digest(url)[:20]
    stamp = now()[:10]
    values = {'record_id': key, 'policy_id': key, 'title': title, 'institution': institution,
              'institution_type': '政府' if item['category'].endswith('government') else '高校',
              'category': item['category'], 'country': source['country'], 'province': source.get('province'),
              'level': '未判定', 'document_type': '公开资料', 'publication_date': published,
              'instrument_type': [instrument], 'target_group': [target] if target else None, 'support_method': method,
              'summary': method,
              'evidence_excerpt': method_evidence, 'source_url': url,
              'source_type': source_type if item['category'].endswith('government') else '机构公告', 'verification_status': '自动提取',
              'first_seen_at': item['first_seen_at'][:10], 'last_checked_at': stamp}
    if source_type == '全文转发':
        values['source_date_note'] = literal(fields, 'publication_date')
    values['policy_status'] = stage(literal(fields, 'policy_status') or method_evidence)
    values['document_number'] = number
    parent = literal(fields, 'parent_document_number')
    if parent:
        parents = [r for r in existing if r.get('document_number') == parent and r['category'] == item['category']]
        if len(parents) == 1:
            values.update(policy_id=parents[0]['policy_id'], related_record_ids=[parents[0]['record_id']])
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
        from triage import preview
        policies, practices = (read(DATA / name) for name in ('policies.json', 'practices.json'))
        all_rows = records()
        added = []
        routing = preview(state, all_rows)
        for row in routing['proposals']:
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
