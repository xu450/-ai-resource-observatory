"""Conservatively publish evidence-backed observations from configured official sources."""
import re
from difflib import SequenceMatcher
from urllib.parse import urlsplit

from db import DATA, ROOT, digest, normalize_url, now, ordered_record, read, records, update_lock, write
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
    if item['related_record_ids']:
        return None
    host = urlsplit(item['source_url']).hostname
    source = sources.get(item['source_id'])
    if item['source_id'] == 'global-discovery':
        source = next((row for row in sources.values() if host in row['hosts']
                       and row['category'] == item['category']), None)
    if not source or host not in source['hosts']:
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
    if source['institution'] == host:
        return None
    if compact(institution) not in compact(source['institution']) and compact(source['institution']) not in compact(institution):
        return None
    if not re.search(r'算力|智算|模型|词元|token|\bai\b|artificial intelligence|compute|credit', instrument + ' ' + method, re.I):
        return None
    url = normalize_url(item['source_url'])
    for row in existing:
        links = [row['source_url'], *(row['reference_urls'] or [])]
        if url in [normalize_url(link) for link in links if link]:
            return None
        if compact(row['institution'] or '') == compact(institution) and SequenceMatcher(None, compact(row['title']), compact(title)).ratio() >= .80:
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
    # Amounts and dates are not inferred or normalized by the model.
    for field in ('subsidy_ratio', 'subsidy_cap', 'budget', 'token_quota', 'quota_period', 'funding_source'):
        values[field] = literal(fields, field)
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
