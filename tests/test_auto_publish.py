import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from auto_publish import build_record


class AutoPublishTests(unittest.TestCase):
    def setUp(self):
        self.source = {'id': 'sample', 'institution': 'Example University', 'hosts': ['example.edu'],
                       'country': '美国'}
        def f(text):
            return {'value': text, 'evidence': text}
        self.item = {'source_id': 'sample', 'source_url': 'https://example.edu/ai',
                     'category': 'world-university', 'related_record_ids': [],
                     'first_seen_at': '2026-01-01T00:00:00+08:00',
                     'versions': [{'publication_date': '2026-01-01', 'ai_analysis': {
                         'relevant': True, 'fields': {'title': f('AI access'),
                         'institution': f('Example University'), 'target_group': f('students'),
                         'instrument_type': f('AI credits'), 'support_method': f('free AI credits'),
                         'token_quota': {'value': '100 million', 'evidence': '50 million tokens'}}}}]}

    def test_rejects_unsupported_numbers_and_duplicate_url(self):
        row = build_record(self.item, {'sample': self.source}, [])
        self.assertIsNotNone(row)
        self.assertIsNone(row['token_quota'])
        self.assertEqual(row['verification_status'], '自动提取')
        self.assertIsNone(build_record(self.item, {'sample': self.source}, [row]))

    def test_repost_is_duplicate_but_related_document_is_independent(self):
        sources = {'sample': self.source}
        fields = self.item['versions'][0]['ai_analysis']['fields']
        title = 'University AI compute credits application rules for qualifying research groups'
        fields['title'] = {'value': title, 'evidence': title}
        row = build_record(self.item, sources, [])
        related = copy.deepcopy(self.item)
        related['source_url'] += '/details'
        row['reference_urls'] = [related['source_url']]
        related['related_record_ids'] = [row['record_id']]
        self.assertIsNone(build_record(related, sources, [row]))

        revised_title = title + ' supplementary notice'
        related['versions'][0]['ai_analysis']['fields']['title'] = {
            'value': revised_title, 'evidence': revised_title,
        }
        result = build_record(related, sources, [row])
        self.assertIsNotNone(result)
        self.assertNotEqual(result['record_id'], row['record_id'])

    def test_rejects_cross_program_amounts_and_umbrella_scope(self):
        fields = self.item['versions'][-1]['ai_analysis']['fields']
        fields['budget'] = {'value': '$2 billion', 'evidence': 'The national budget allocated $2 billion.'}
        self.assertIsNone(build_record(self.item, {'sample': self.source}, [])['budget'])
        fields['instrument_type'] = {'value': 'Strategy', 'evidence': 'National Strategy'}
        self.assertIsNone(build_record(self.item, {'sample': self.source}, []))

    def test_requires_core_literal_evidence_and_known_source(self):
        item = copy.deepcopy(self.item)
        item['versions'][-1]['ai_analysis']['fields']['target_group']['evidence'] = 'teachers'
        self.assertIsNone(build_record(item, {'sample': self.source}, [])['target_group'])
        item['versions'][0]['ai_analysis']['fields']['support_method']['evidence'] = 'unrelated'
        self.assertIsNone(build_record(item, {'sample': self.source}, []))
        self.assertIsNone(build_record(self.item, {}, []))

    def test_project_progress_without_target_or_date(self):
        v = self.item['versions'][0]
        v['publication_date'] = None
        f = v['ai_analysis']['fields']
        for name in ('support_method', 'target_group', 'instrument_type'):
            del f[name]
        f['policy_status'] = {'value':'筹建', 'evidence':'学校筹建公共算力平台'}
        row = build_record(self.item, {'sample': self.source}, [])
        self.assertEqual(row['policy_status'], '筹建')
        self.assertIsNone(row['publication_date'])
        self.assertIsNone(row['target_group'])
        self.assertEqual(row['evidence_excerpt'], '学校筹建公共算力平台')

    def test_attributed_reprint_and_filing_number(self):
        self.item.update(source_id='global-discovery', category='cn-government')
        values = dict(title='关于印发算力券办法的通知', institution='示例市人民政府',
                      document_number='示政〔2026〕12号', signature='示例市人民政府现将办法印发，请遵照执行',
                      instrument_type='算力券', support_method='提供算力券')
        fields = {k:dict(value=v, evidence=v) for k,v in values.items()}
        self.item['versions'][0]['ai_analysis']['fields'] = fields
        row = build_record(self.item, {}, [])
        self.assertEqual(row['source_type'], '全文转发')
        self.item['source_url'] += '/copy'
        fields['title'] = dict(value='算力券办法印发通知', evidence='算力券办法印发通知')
        self.assertIsNone(build_record(self.item, {}, [row]))
        del fields['signature']
        self.assertIsNone(build_record(self.item, {}, []))


class TriageTests(unittest.TestCase):
    def setUp(self):
        AutoPublishTests.setUp(self)
        from db import digest, records
        from triage import classify
        self.route = classify
        self.rows = records()
        self.sources = {'sample': self.source}
        self.item['versions'][0].update(title='AI access', excerpt='free AI credits', format='HTML',
                                        attachments=[], content_sha256=digest('test content'),
                                        fingerprint=digest('test 1'), observed_at=self.item['first_seen_at'])
        self.item['source_id'] = 'global-discovery'
        self.source['category'] = self.item['category']
        self.state = {'candidates': {digest(self.item['source_url'])[:24]: self.item}}

    def test_read_only_proposal_and_replay(self):
        from db import digest
        alias = self.item['source_url'] + '/'
        self.state['search_hits'] = {digest(alias)[:24]: {'url': alias, 'publisher_domain': 'example.edu',
                                                        'title': 'AI access'}}
        original = copy.deepcopy(self.state)
        report = self.route(self.state, self.rows, self.sources)
        self.assertEqual(self.state, original)
        self.assertEqual(report['monitored'], 1)
        self.assertEqual(report['counts']['拟入库'], 1)
        self.assertEqual(report['decisions'][0]['alternate_urls'], [alias])
        replay = self.route(self.state, self.rows + report['proposals'], self.sources)
        self.assertEqual(replay['counts']['关联存档'], 1)
        self.assertFalse(replay['proposals'])

    def test_linked_change_does_not_create_record(self):
        old = self.item['versions'][0]
        old['ai_analysis']['fields']['token_quota'] = dict(value='1亿Token', evidence='个人每周最高1亿Token')
        self.item['related_record_ids'] = [self.rows[0]['record_id']]
        new = copy.deepcopy(old)
        self.item['versions'].append(new)
        new['ai_analysis']['fields']['token_quota'] = dict(value='个人每周最高1亿Token', evidence='个人每周最高1亿Token')
        self.assertEqual(self.route(self.state, self.rows, self.sources)['counts']['关联存档'], 1)
        new['ai_analysis']['fields']['token_quota'] = dict(value='2亿Token', evidence='个人每周最高2亿Token')
        report = self.route(self.state, self.rows, self.sources)
        self.assertEqual(report['counts']['条款变化'], 1)
        self.assertFalse(report['proposals'])

    def test_untrusted_and_missing_evidence_never_promote(self):
        report = self.route(self.state, self.rows, {})
        self.assertFalse(report['proposals'])
        self.item['versions'][0]['ai_analysis']['relevant'] = False
        report = self.route(self.state, self.rows, self.sources)
        self.assertEqual(report['counts']['不相关'], 1)
        self.assertEqual(report['counts']['待人工复核'], 0)
        self.assertTrue(report['decisions'][0]['reason'])


if __name__ == '__main__':
    unittest.main()
