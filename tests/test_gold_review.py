"""Synthetic tests only: no people, model or business sources are simulated as real evidence."""
import itertools
import json
import tempfile
import unittest
from pathlib import Path

from scripts import gold_review as g


class GoldReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir='.')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.csv = self.root/'source.csv'
        self.csv.write_text('url\n', encoding='utf-8')
        self.cards = self.root/'cards.jsonl'
        self.pairs = self.root/'pairs.jsonl'
        self.original = self.root/'gold.csv'
        self.out = self.root/'review'
        cards = [{'card_id': f'https://example.test/{i}', 'url': f'https://example.test/{i}', 'source': 'test', 'raw': {'name': f'Test {i%5}', 'address': f'улица Марата, {i}', 'own_domain': '2gis.ru' if i < 3 else 'example.test'}, 'norm': {}, 'flags': []} for i in range(18)]
        self.cards.write_text(''.join(json.dumps(c)+'\n' for c in cards), encoding='utf-8')
        keys = list(itertools.combinations(sorted(c['url'] for c in cards), 2))
        self.pairs.write_text(''.join(json.dumps({'left_id': a, 'right_id': b, 'reasons': ['test']})+'\n' for a,b in keys[:45]), encoding='utf-8')
        g.write_csv(self.original, [{'left_id': a,'right_id': b,'expected_label': 'duplicate','reason': 'synthetic original'} for a,b in keys[:15]], ['left_id','right_id','expected_label','reason'])

    def prepare(self):
        return g.build_packets(self.csv,self.cards,self.pairs,self.original,self.out,100,['alice','bob','carol'])

    def fill(self, manifest, conflict=False):
        labels = sorted(g.LABELS)
        all_labels = {r['pair_id']: labels[i%4] for i,r in enumerate(manifest['pairs'])}
        conflict_id = next(r['pair_id'] for r in manifest['pairs'] if r['secondary_annotator'])
        for packet in manifest['packets']:
            path = self.out/'packets'/packet['file']
            rows = g.read_csv(path)
            for row in rows:
                label = all_labels[row['pair_id']]
                if conflict and packet['role']=='secondary' and row['pair_id']==conflict_id:
                    label = next(l for l in labels if l!=label)
                row.update(label=label,reason='SYNTHETIC TEST ONLY',confirmation_source=row['left_url'])
            g.write_csv(path, rows, g.WORK_FIELDS)

    def test_blind_packets_review_quota_and_reconciliation(self):
        m = self.prepare()
        self.assertEqual(len(m['pairs']),100)
        self.assertEqual(len({r['pair_id'] for r in m['pairs']}),100)
        self.assertEqual(sum(r['sampling_group']=='original_gold' for r in m['pairs']),15)
        self.assertEqual(sum(bool(r['secondary_annotator']) for r in m['pairs']),25)
        self.assertTrue(any(not r['candidate_selected'] for r in m['pairs']))
        for packet in m['packets']:
            for row in g.read_csv(self.out/'packets'/packet['file']):
                self.assertEqual(row['label'],'')
                self.assertNotIn('old_label',row)
                self.assertNotIn('candidate_selected',row)
        for r in m['pairs']:
            self.assertNotEqual(r['primary_annotator'],r['secondary_annotator'])
        self.fill(m, conflict=True)
        self.assertEqual(len(g.compare(self.out)),1)
        with self.assertRaises(ValueError):
            g.finalize(self.out)
        rows = g.read_csv(self.out/'disagreements.csv')
        for r in rows:
            r.update(final_label=r['primary_label'], final_reason='SYNTHETIC RESOLUTION', final_source=r['primary_source'], resolved_by='alice+bob')
        g.write_csv(self.out/'disagreements.csv',rows,g.CONFLICT_FIELDS)
        result = g.finalize(self.out)
        self.assertEqual(result['pairs'],100)
        self.assertEqual(result['independent_reviews'],25)
        self.assertEqual(result['disagreements'],1)
        final = g.read_csv(self.out/'gold.csv')
        self.assertEqual({r['expected_label'] for r in final},g.LABELS)
        self.assertEqual(len(g.read_csv(self.out/'annotations_audit.csv')),100)
        self.assertEqual(g.digest(self.original),m['source_sha256']['original_gold.csv'])

    def test_incomplete_packets_and_changed_snapshot_are_rejected(self):
        m = self.prepare()
        with self.assertRaises(ValueError):
            g.compare(self.out)
        self.assertFalse((self.out/'gold.csv').exists())
        self.fill(m)
        (self.out/'snapshot'/'source.csv').write_text('changed')
        with self.assertRaises(ValueError):
            g.finalize(self.out)

    def test_progress_requires_two_complete_answers(self):
        manifest = self.prepare()
        self.fill(manifest)
        self.assertEqual(g.progress(self.out)['independent_pairs'], 25)
        packet = next(item for item in manifest['packets'] if item['role'] == 'secondary')
        path = self.out / 'packets' / packet['file']
        rows = g.read_csv(path)
        rows[0]['confirmation_source'] = ''
        g.write_csv(path, rows, g.WORK_FIELDS)
        before = path.read_bytes()
        result = g.progress(self.out)
        self.assertEqual(result['primary_completed'], 100)
        self.assertEqual(result['secondary_completed'], 24)
        self.assertEqual(result['independent_pairs'], 24)
        self.assertEqual(path.read_bytes(), before)
        with self.assertRaises(ValueError):
            g.compare(self.out)

    def test_replacements_reject_duplicate_destination(self):
        pairs = [('a', 'b'), ('a', 'c')]
        chosen = dict.fromkeys(pairs, 'original_gold')
        path = self.root / 'replacements.csv'
        rows = [dict(left_id=a, right_id=b, pair_id=g.pair_id((a, b)),
                     left_new='b', right_new='c', replacement_id=g.pair_id(('b', 'c')))
                for a, b in pairs]
        g.write_csv(path, rows, list(rows[0]))
        with self.assertRaisesRegex(ValueError, 'повторяется'):
            g.apply_replacements(path, pairs, chosen, set(), {'a', 'b', 'c'})
        self.assertEqual(set(chosen), set(pairs))

    def test_existing_directory_not_overwritten(self):
        self.prepare()
        with self.assertRaises(ValueError):
            self.prepare()


if __name__ == '__main__':
    unittest.main()
