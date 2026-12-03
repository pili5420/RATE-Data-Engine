"""Generated tiny fixtures only; no private exchange originals in repository."""
import csv
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.four_source_csv import (SOURCES, Capture, MockTransport, acquisition_plan,
    collect_mock, collect_local, report_factory_input, validate_capture, write_local_handoff)

DAY = '2026-12-04'
NOW = '2026-12-04T11:35:00+00:00'
ROWS = {
 '11549': ['1151204','2330','TEST FIXTURE','100','1100','10','12','9','11','1','5'],
 '11370': ['1151204','6488','TEST FIXTURE','11','1','10','12','9','10.5','100','1100','5','10','11','1000','11','12','9'],
 '11672': ['1151204','100','1100','5','100','1'],
 '11369': ['1151204','10','100','200','100','100','100','1','6','1','2','0','1','1'],
}


def capture(source_id, rows=None, fields=None):
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    writer.writerow(fields or SOURCES[source_id].fields)
    writer.writerows(rows if rows is not None else [ROWS[source_id]])
    raw = stream.getvalue().encode('utf-8')
    return Capture(raw, 'fixture_' + source_id + '.csv', SOURCES[source_id].url,
                   hashlib.sha256(raw).hexdigest(), source_url_evidence='GENERATED_TEST_FIXTURE')


class FourSourceTests(unittest.TestCase):
    def collect(self, changes=None):
        responses = {k:capture(k) for k in SOURCES}
        responses.update(changes or {})
        transport = MockTransport(responses)
        with patch('socket.socket', side_effect=AssertionError('NETWORK_FORBIDDEN')):
            result = collect_mock(transport=transport, target_date=DAY, evaluated_at=NOW)
        self.assertEqual(len(transport.calls), 4)
        return result

    def fail(self, source_id, bad, reason):
        result = self.collect({source_id:bad})
        row = next(s for s in result['sources'] if s['dataset_id'] == source_id)
        self.assertEqual(row['reason'], reason)
        self.assertEqual(len(result['classification']['valid_current']), 3)
        self.assertNotIn(source_id, [r['dataset_id'] for r in result['current_observations']])

    def test_four_valid_and_ten_chapters_without_decisions(self):
        result = self.collect()
        self.assertEqual(len(result['current_observations']), 4)
        self.assertTrue(result['synthetic'])
        self.assertEqual(result['data_kind'], 'TEST_FIXTURE')
        factory = report_factory_input(result)
        self.assertEqual(len(factory['sections']), 10)
        self.assertEqual(factory['section_completeness']['rendered'], 0)
        self.assertEqual(factory['sections'][0]['status'], 'TEST_FIXTURE_ONLY')
        self.assertTrue(all(s['status']=='UNAVAILABLE' for s in factory['sections'][1:]))
        self.assertIsNone(factory['report_delivery_time'])
        self.assertFalse(factory['state_write_authorized'])
        self.assertNotIn('本日總成交值', result['current_observations'][-1]['values'])

    def test_missing_source_does_not_block_other_three(self):
        result = self.collect({'11549':FileNotFoundError('private path')})
        self.assertEqual(result['classification']['missing'], ['11549'])
        self.assertEqual(len(result['current_observations']), 3)
        self.assertNotIn('private path', json.dumps(result))

    def test_transport_failure_is_sanitized(self):
        self.fail('11549', RuntimeError('SECRET RAW PAYLOAD'), 'INPUT_READ_OR_VALIDATION_FAILED')
        self.assertNotIn('SECRET', json.dumps(self.collect({'11549':RuntimeError('SECRET')})))

    def test_all_missing(self):
        result = collect_mock(transport=MockTransport({}), target_date=DAY, evaluated_at=NOW)
        self.assertEqual(result['status'], 'DATA_UNAVAILABLE')
        self.assertEqual(result['current_observations'], [])

    def test_hash_tampering(self):
        self.fail('11549', replace(capture('11549'), body=capture('11549').body+b' '), 'SHA256_MISMATCH')

    def test_source_substitution_and_redirect_urls(self):
        for url in ('https://evil.example/csv', SOURCES['11370'].url, SOURCES['11549'].url+'&redirect=evil'):
            with self.subTest(url=url):
                self.fail('11549', replace(capture('11549'), source_url=url), 'SOURCE_IDENTITY_MISMATCH')

    def test_tracking_parameter_allowed(self):
        result = self.collect({'11549':replace(capture('11549'),source_url=SOURCES['11549'].url+'&utm_source=chatgpt.com')})
        self.assertEqual(len(result['classification']['valid_current']),4)

    def test_encoding_schema_and_width(self):
        bad = b'\xff\xfe'
        self.fail('11549', replace(capture('11549'),body=bad,expected_sha256=hashlib.sha256(bad).hexdigest()), 'CSV_ENCODING_OR_SYNTAX')
        self.fail('11549',capture('11549',fields=['wrong']), 'SCHEMA_MISMATCH_OR_EMPTY')
        self.fail('11549',capture('11549',rows=[ROWS['11549'][:-1]]), 'ROW_WIDTH_MISMATCH')

    def test_duplicate_key(self):
        self.fail('11549',capture('11549',rows=[ROWS['11549'],ROWS['11549']]), 'DUPLICATE_KEY')

    def test_stale_never_promoted_by_filename(self):
        row = ROWS['11549'].copy();row[0]='1151203'
        result = self.collect({'11549':capture('11549',rows=[row])})
        self.assertEqual(result['classification']['stale'],['11549'])
        self.assertEqual(len(result['current_observations']),3)

    def test_future_and_invalid_dates(self):
        for value, reason in [('1151205','FUTURE_SOURCE_DATE'),('1151304','INVALID_SOURCE_DATE'),('20261204','INVALID_SOURCE_DATE')]:
            row=ROWS['11549'].copy();row[0]=value
            self.fail('11549',capture('11549',rows=[row]),reason)

    def test_null_and_ex_dividend_preserved(self):
        row=ROWS['11370'].copy();row[4]='除息'
        result=self.collect({'11370':capture('11370',rows=[row])})
        self.assertIsNone(result['current_observations'][1]['values']['漲跌'])
        row[3]='---'
        result=self.collect({'11370':capture('11370',rows=[row])})
        self.assertEqual(len(result['classification']['valid_current']),4)
        self.assertEqual(len(result['current_observations']),3)

    def test_bad_numeric_values(self):
        for field,value,reason in [(3,'NaN','INVALID_NUMERIC_TOKEN'),(3,'Infinity','INVALID_NUMERIC_TOKEN'),(3,'-1','NEGATIVE_UNSIGNED_VALUE'),(3,'1.5','NON_INTEGER_COUNT'),(3,'除息','SPECIAL_VALUE_IN_WRONG_FIELD'),(8,'20','OHLC_INVALID')]:
            row=ROWS['11549'].copy();row[field]=value
            self.fail('11549',capture('11549',rows=[row]),reason)

    def test_index_and_breadth_arithmetic(self):
        prior=ROWS['11672'].copy();prior[0]='1151203';prior[4]='98'
        self.fail('11672',capture('11672',rows=[prior,ROWS['11672']]),'INDEX_CHANGE_MISMATCH')
        row=ROWS['11369'].copy();row[8]='5'
        self.fail('11369',capture('11369',rows=[row]),'BREADTH_MISMATCH')

    def test_publication_time_never_invented(self):
        result=self.collect()
        for source in result['sources']:
            self.assertIsNone(source['published_at'])
            self.assertIsNone(source['acquired_at'])
        self.fail('11549',replace(capture('11549'),acquired_at='2026-12-05T00:00:00Z'),'ACQUISITION_IN_FUTURE')

    def test_registry_retention_and_no_live_transport(self):
        plan=acquisition_plan(DAY)
        self.assertEqual(len(plan['requests']),4)
        self.assertFalse(plan['http_enabled'])
        self.assertFalse(plan['raw_persistence_enabled'])
        for days in (0,91,True):
            with self.assertRaises(ValueError):acquisition_plan(DAY,retention_days=days)
        with self.assertRaises(ValueError):MockTransport({'unknown':capture('11549')})
        with self.assertRaises(ValueError):collect_mock(transport=object(),target_date=DAY,evaluated_at=NOW)

    def test_real_local_entrypoint_and_private_outbox(self):
        # Generated temporary files exercise the real-local boundary; never claim
        # these fixtures are official or use them as real market evidence.
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)/'raw';root.mkdir();outbox=Path(temp)/'out';outbox.mkdir()
            files={}
            for key in SOURCES:
                c=capture(key);files[key]=c.filename
                (root/c.filename).write_bytes(c.body)
                Path(str(root/c.filename)+':Zone.Identifier').write_text('[ZoneTransfer]\nHostUrl='+c.source_url,encoding='utf-8')
            with patch('socket.socket',side_effect=AssertionError('NETWORK_FORBIDDEN')):
                result=collect_local(source_root=root,files=files,target_date=DAY,evaluated_at=NOW)
                path=write_local_handoff(source_root=root,files=files,target_date=DAY,evaluated_at=NOW,outbox=outbox)
            self.assertFalse(result['synthetic'])
            self.assertEqual(result['data_kind'],'REAL_LOCAL')
            saved=json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(len(saved['current_observations']),4)
            self.assertFalse(saved['work_delivery_performed'])
            self.assertNotIn('body',saved)
            with self.assertRaises(FileExistsError):write_local_handoff(source_root=root,files=files,target_date=DAY,evaluated_at=NOW,outbox=outbox)
            files['11549']='../outside.csv'
            denied=collect_local(source_root=root,files=files,target_date=DAY,evaluated_at=NOW)
            self.assertEqual(len(denied['classification']['valid_current']),3)
            self.assertEqual(denied['sources'][0]['reason'],'PATH_OUTSIDE_PRIVATE_ROOT')
            for key in SOURCES:self.assertEqual((root/capture(key).filename).read_bytes(),capture(key).body)

    def test_repository_storage_rejected(self):
        with self.assertRaises(ValueError):collect_local(source_root=Path(__file__).resolve().parents[1],files={},target_date=DAY,evaluated_at=NOW)

    def test_byte_limit_and_empty_capture(self):
        self.fail('11549',replace(capture('11549'),body=b'',expected_sha256=hashlib.sha256(b'').hexdigest()),'INVALID_BYTE_SIZE')
        with patch('src.four_source_csv.MAX_BYTES',1):
            result=self.collect()
        self.assertEqual(len(result['classification']['unverifiable_sources']),4)

    def test_missing_source_metadata_isolated(self):
        with tempfile.TemporaryDirectory() as temp:
            c=capture('11549');(Path(temp)/c.filename).write_bytes(c.body)
            result=collect_local(source_root=temp,files={'11549':c.filename},target_date=DAY,evaluated_at=NOW)
            self.assertEqual(result['sources'][0]['reason'],'SOURCE_URL_EVIDENCE_MISSING')
            self.assertEqual(len(result['classification']['missing']),3)

    def test_monthly_old_rows_excluded_from_current_projection(self):
        prior=ROWS['11672'].copy();prior[0]='1151203';prior[4]='99'
        result=self.collect({'11672':capture('11672',rows=[prior,ROWS['11672']])})
        index=next(s for s in result['sources'] if s['dataset_id']=='11672')
        self.assertEqual(index['data_rows'],2)
        self.assertEqual(len(index['current_observations']),1)
        self.assertEqual(index['current_observations'][0]['date'],DAY)

    def test_invalid_summary_never_exports_partial_values(self):
        row=ROWS['11369'].copy();row[6]=''
        self.fail('11369',capture('11369',rows=[row]),'INDEX_OR_SUMMARY_VALUE_MISSING')
        row=ROWS['11369'].copy();row[9]='7'
        self.fail('11369',capture('11369',rows=[row]),'BREADTH_SUBSET_INVALID')


if __name__ == '__main__':
    unittest.main()
