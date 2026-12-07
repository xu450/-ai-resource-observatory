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
        self.assertIsNone(build_record(item, {'sample': self.source}, []))
        self.assertIsNone(build_record(self.item, {}, []))


if __name__ == '__main__':
    unittest.main()
