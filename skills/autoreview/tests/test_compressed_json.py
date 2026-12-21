from __future__ import annotations

import gzip
import hashlib
import json
import runpy
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

from skills.autoreview.tests.test_autoreview_hardening import SCRIPT, git, init_repo


OLD = b'{\n  "retries": 1\n}\n'
NEW = b'{\n  "retries": 2\n}\n'


class CompressedJsonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.helper = runpy.run_path(str(SCRIPT))

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def commit(self, repo, files):
        for path, content in files.items():
            target = repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        git(repo, 'add', '.')
        git(repo, 'commit', '-qm', 'change')
        return git(repo, 'rev-parse', 'HEAD').strip()

    def fixture(self, old=OLD, new=NEW, path='report.json.gz', name='fixture'):
        root = self.root / name
        root.mkdir()
        repo = init_repo(root)
        files = {'source': b'source\n'}
        if old is not None:
            files[path] = gzip.compress(old, mtime=1)
        base = self.commit(repo, files)
        self.commit(repo, {path: gzip.compress(new, mtime=2)})
        return repo, base

    def patched(self, **values):
        return mock.patch.dict(self.helper['branch_bundle'].__globals__, values)

    def test_modification_uses_both_frozen_blobs_and_provenance(self):
        repo, base = self.fixture()
        old_oid = git(repo, 'rev-parse', f'{base}:report.json.gz').strip()
        new_oid = git(repo, 'rev-parse', 'HEAD:report.json.gz').strip()
        (repo / 'report.json.gz').write_bytes(gzip.compress(b'{"source": "WORKTREE_SENTINEL"}\n'))
        bundle = self.helper['branch_bundle'](repo, base)
        self.assertIn('-  "retries": 1\n', bundle.text)
        self.assertIn('+  "retries": 2\n', bundle.text)
        self.assertIn(f'compressed-json before: oid={old_oid} mode=100644 ', bundle.text)
        self.assertIn(f'compressed-json after: oid={new_oid} mode=100644 ', bundle.text)
        self.assertIn(hashlib.sha256(NEW).hexdigest(), bundle.text)
        self.assertIn('report.json.gz', bundle.paths)
        self.assertNotIn('WORKTREE_SENTINEL', bundle.text)
        self.assertNotIn('compressed-sql', bundle.text)

    def test_added_recompressed_and_empty_files_are_reviewed(self):
        for name, old, new, expected in (
            ('added', None, NEW, '+  "retries": 2\n'),
            ('recompressed', NEW, NEW, 'Decoded JSON unchanged'),
            ('empty', None, b'', 'Added empty decoded JSON'),
        ):
            with self.subTest(name):
                repo, base = self.fixture(old, new, name=name)
                bundle = self.helper['branch_bundle'](repo, base)
                self.assertIn('compressed-json after: ', bundle.text)
                self.assertIn(expected, bundle.text)

    def test_malformed_and_nontext_payloads_fail_closed_on_either_side(self):
        valid = gzip.compress(NEW)
        bad_crc = bytearray(valid)
        bad_crc[-8] ^= 1
        for name, payload, message in (
            ('not-gzip', b'\0not gzip', 'invalid gzip'),
            ('truncated', valid[:-1], 'one complete gzip member'),
            ('checksum', bytes(bad_crc), 'invalid gzip'),
            ('trailing', valid + b'junk', 'one complete gzip member'),
            ('members', valid + valid, 'one complete gzip member'),
            ('utf8', gzip.compress(b'{"x": "\xff"}'), 'strict UTF-8'),
            ('nul', gzip.compress(b'{"x": "\0"}'), 'NUL'),
        ):
            for side in ('before', 'after'):
                with self.subTest(name, side=side):
                    root = self.root / f'{name}-{side}'
                    root.mkdir()
                    repo = init_repo(root)
                    payloads = (payload, valid) if side == 'before' else (valid, payload)
                    base = self.commit(repo, {'report.json.gz': payloads[0]})
                    self.commit(repo, {'report.json.gz': payloads[1]})
                    with self.assertRaisesRegex(SystemExit, f'compressed JSON.*{message}'):
                        self.helper['branch_bundle'](repo, base)

    def test_invalid_json_stays_reviewable_text(self):
        repo, base = self.fixture(new=b'{"retries": \n')
        self.assertIn('+{"retries": \n', self.helper['branch_bundle'](repo, base).text)

    def test_object_store_bytes_must_match_the_advertised_blob(self):
        repo, base = self.fixture()
        oid = git(repo, 'rev-parse', 'HEAD:report.json.gz').strip()
        encoded = gzip.compress(b'{"tampered": true}\n')
        object_path = repo / '.git' / 'objects' / oid[:2] / oid[2:]
        object_path.chmod(0o600)
        object_path.write_bytes(zlib.compress(f'blob {len(encoded)}\0'.encode() + encoded))
        with self.assertRaisesRegex(SystemExit, 'compressed JSON.*committed blob'):
            self.helper['branch_bundle'](repo, base)

    def test_json_and_sql_share_aggregate_limits(self):
        repo, base = self.fixture()
        self.commit(repo, {'dump.sql.gz': gzip.compress(b'SELECT 1;\n', mtime=1)})
        text = self.helper['branch_bundle'](repo, base).text
        self.assertIn('compressed-json after: ', text)
        self.assertIn('compressed-sql after: ', text)
        encoded = [git(repo, 'cat-file', '-s', spec).strip() for spec in (
            f'{base}:report.json.gz', 'HEAD:report.json.gz', 'HEAD:dump.sql.gz')]
        for limit, total in (
            ('MAX_REVIEW_GZIP_TOTAL_COMPRESSED_BYTES', sum(map(int, encoded))),
            ('MAX_REVIEW_GZIP_TOTAL_BYTES', len(OLD) + len(NEW) + len(b'SELECT 1;\n')),
            ('MAX_REVIEW_GZIP_TOTAL_LINES', 7),
        ):
            with self.subTest(limit):
                with self.patched(**{limit: total}):
                    self.helper['branch_bundle'](repo, base)
                with self.patched(**{limit: total - 1}), \
                        self.assertRaisesRegex(SystemExit, 'compressed (JSON|SQL) exceeds'):
                    self.helper['branch_bundle'](repo, base)

    def test_encoded_limit_refuses_before_blob_read(self):
        repo, base = self.fixture()
        read = self.helper['git_bytes']

        def sizes_only(repo, *args, **kwargs):
            self.assertNotEqual(args[:2], ('cat-file', 'blob'))
            return read(repo, *args, **kwargs)

        with self.patched(MAX_REVIEW_GZIP_COMPRESSED_BYTES=1, git_bytes=sizes_only), \
                self.assertRaisesRegex(SystemExit, 'compressed JSON exceeds.*encoded limit'):
            self.helper['branch_bundle'](repo, base)

    def test_compression_bomb_is_bounded(self):
        repo, base = self.fixture(new=b'{"x": "' + b'x' * 100_000 + b'"}')
        with self.patched(MAX_REVIEW_GZIP_BYTES=1024), \
                self.assertRaisesRegex(SystemExit, 'compressed JSON exceeds.*decoded'):
            self.helper['branch_bundle'](repo, base)

    def test_credential_named_archives_are_blocked_before_decoding(self):
        for index, path in enumerate((
            '.ssh/report.json.gz', '.docker/config.json.gz', 'db/credentials.json.gz',
            'db/Service-Account.prod.json.gz', 'db/api-key.JSON.gz', 'tokens/store.json.gz',
        )):
            with self.subTest(path):
                repo, base = self.fixture(path=path, name=f'sensitive-{index}')
                decoder = mock.Mock(side_effect=AssertionError('decoded credential archive'))
                with self.patched(decode_compressed_text=decoder), \
                        self.assertRaisesRegex(SystemExit, 'sensitive binary'):
                    self.helper['branch_bundle'](repo, base)
                decoder.assert_not_called()

    def test_compression_does_not_change_json_path_policy(self):
        risk = self.helper['tracked_sensitive_repo_path_risk']
        for path in ('report.json', 'design-tokens.json', 'tokens/design_tokens.json',
                     'tokens/store.json', 'credentials.json', 'secrets/report.json', '.env.json'):
            with self.subTest(path):
                self.assertEqual(risk(path + '.gz'), risk(path))
        self.assertIsNone(risk('design-tokens.json.gz'))
        self.assertEqual(self.helper['sensitive_repo_path_risk']('tokens/store.json.gz'), 'sensitive path')

    def test_partitioned_single_line_json_keeps_both_blob_bindings(self):
        new = json.dumps({'rows': ['é' * 20] * 3000}, ensure_ascii=False).encode()
        repo, base = self.fixture(old=b'{"rows": []}', new=new)
        bundle = self.helper['branch_bundle'](repo, base)
        chunks = self.helper['split_review_bundle'](bundle.text, 20_000)
        self.assertGreater(len(chunks), 3)
        self.assertEqual(''.join(chunk.content for chunk in chunks), bundle.text)
        for chunk in chunks:
            if 'é' in chunk.content:
                evidence = chunk.content + chunk.context
                self.assertIn('compressed-json before:', evidence)
                self.assertIn('compressed-json after:', evidence)
                self.assertIn(hashlib.sha256(new).hexdigest(), evidence)

    def test_other_modes_batches_and_suffix_case_still_refuse(self):
        repo, base = self.fixture()
        bundle = self.helper['branch_bundle'](repo, base)
        with self.assertRaises(SystemExit):
            self.helper['branch_batch_units'](bundle)
        with self.assertRaises(SystemExit):
            self.helper['commit_bundle'](repo, 'HEAD')
        (repo / 'report.json.gz').write_bytes(gzip.compress(b'{"dirty": true}\n'))
        with self.assertRaises(SystemExit):
            self.helper['local_bundle'](repo)
        upper, upper_base = self.fixture(old=None, path='report.JSON.GZ', name='upper')
        with self.assertRaisesRegex(SystemExit, 'unsupported binary'):
            self.helper['branch_bundle'](upper, upper_base)

    def test_plain_text_and_symlink_paths_keep_ordinary_review(self):
        repo = init_repo(self.root)
        base = self.commit(repo, {'source': b'source\n'})
        self.commit(repo, {'plain.json.gz': b'{"plain": true}\n'})
        target = self.root / 'target'
        target.write_text('source')
        oid = git(repo, 'hash-object', '-w', str(target)).strip()
        git(repo, 'update-index', '--add', '--cacheinfo', f'120000,{oid},link.json.gz')
        git(repo, 'commit', '-qm', 'link')
        bundle = self.helper['branch_bundle'](repo, base)
        self.assertIn('+{"plain": true}\n', bundle.text)
        self.assertIn('new file mode 120000', bundle.text)
        self.assertNotIn('compressed-json ', bundle.text)

    def test_deletion_keeps_metadata_review(self):
        repo, _ = self.fixture()
        base = git(repo, 'rev-parse', 'HEAD').strip()
        git(repo, 'rm', '-q', 'report.json.gz')
        git(repo, 'commit', '-qm', 'delete')
        bundle = self.helper['branch_bundle'](repo, base)
        self.assertIn('deleted file mode 100644', bundle.text)
        self.assertNotIn('compressed-json ', bundle.text)

    def test_prompt_applies_projection_rules_to_json(self):
        repo, base = self.fixture()
        bundle = self.helper['branch_bundle'](repo, base)
        prompt = self.helper['render_review_prompt'](
            'candidate', 'branch', base, self.helper['ReviewChunk'](bundle.text), '', '',
        )
        self.assertIn('Compressed JSON projections follow the same line, null source_attribution', prompt)
        self.assertIn('JSON syntax is not validated.', prompt)
