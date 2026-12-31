import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SUBMISSION = ROOT / 'src' / 'se02' / 'examples' / 'cses1643_v1.py'


class AcmReviewTests(unittest.TestCase):
    def run_review(self, source, output_dir):
        process = subprocess.run(
            [sys.executable, '-X', 'utf8', '-m', 'se02', 'acm-review',
             '--source', str(source), '--output-dir', str(output_dir), '--json', '--quiet'],
            capture_output=True, encoding='utf-8',
        )
        self.assertEqual(process.stderr, '')
        return process.returncode, json.loads(process.stdout)

    def test_review_fix_rereview_and_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            status, report = self.run_review(SUBMISSION, tmp)
            self.assertEqual(status, 0, report)
            run = Path(report['run_dir'])
            self.assertEqual(report['state']['status'], 'succeeded')
            self.assertEqual(report['state']['repair_count'], 1)
            self.assertEqual((run / 'code/v1.py').read_text(encoding='utf-8'),
                             SUBMISSION.read_text(encoding='utf-8'))
            verdicts = [json.loads(p.read_text(encoding='utf-8')) for p in sorted((run / 'reviews').glob('*.json'))]
            self.assertEqual([(r['artifact_version'], r['verdict']) for r in verdicts], [(1, 'fail'), (2, 'pass')])
            self.assertIn('-3', verdicts[0]['issues'][0]['description'])
            events = [json.loads(line) for line in (run / 'events.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertEqual([e['node'] for e in events if e['status'] == 'completed'],
                             ['upload', 'review_0', 'repair_1', 'review_1'])
            fixed = run / report['final_code_ref']
            self.assertNotIn('intentionally incorrect', fixed.read_text(encoding='utf-8'))
            for values, expected in [([-8, -3, -5], -3), ([10**25, -1, 10**25], 2 * 10**25 - 1), ([-2, 4, -1, 3], 6)]:
                data = f'{len(values)}\n' + ' '.join(map(str, values)) + '\n'
                check = subprocess.run([sys.executable, '-I', str(fixed)], input=data, capture_output=True, text=True)
                self.assertEqual(check.returncode, 0, check.stderr)
                self.assertEqual(check.stdout.strip(), str(expected))
            status, acknowledged = self.run_review(fixed, tmp)
            self.assertEqual(status, 0, acknowledged)
            self.assertEqual(acknowledged['state']['repair_count'], 0)

    def test_preserves_other_module_documentation(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'labeled.py'
            custom = 'Source for course exercise 4.'
            source.write_text(SUBMISSION.read_text(encoding='utf-8').replace(
                'Classroom submission v1 for CSES 1643 (intentionally incorrect).', custom), encoding='utf-8')
            status, report = self.run_review(source, tmp)
            self.assertEqual(status, 0, report)
            fixed = Path(report['run_dir']) / report['final_code_ref']
            self.assertIn(custom, fixed.read_text(encoding='utf-8'))

    def test_unknown_submission_is_preserved_and_never_executed(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'other.py'
            candidate = 'raise RuntimeError("do not run me")\n'
            source.write_text(candidate, encoding='utf-8')
            status, report = self.run_review(source, tmp)
            self.assertNotEqual(status, 0)
            self.assertEqual(source.read_text(encoding='utf-8'), candidate)
            self.assertFalse(list(Path(tmp).rglob('v2.py')))
            self.assertIn('限于', report['state']['error'])
