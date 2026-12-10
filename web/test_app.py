import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from http.server import ThreadingHTTPServer
from unittest import mock

import web.app as app
import seasonarchive as archive
import seasoncodec as codec

VECTORS = None  # unused
CHAIN = app.CHAIN_ID
PRODUCER = app.PRODUCER


def meta(epoch=1, status='pruned', count=1, root=None, manifest_digest=None):
    # use real fixture values for epoch 1/2
    if epoch == 1:
        root = root or 'a00708d6b25b93c7471ed612658581085026ff264a0fd5f89ab4cc5dc9ce2261'
        manifest_digest = manifest_digest or 'e2444943964b6396b76b66f568a752f7e0cab916ad2ebe77179201fa3d2ee69e'
        sealed_height, prune_after, pruned_height = 1711847, 1711967, 1711971
    elif epoch == 2:
        root = root or '860b6f8b3fd5847f718e0250723d79b803c93539bb60bd3b38c900c2776dd17a'
        manifest_digest = manifest_digest or '74c33e6fc48722c0d65a0575e1b74944395f851665a4b06a31999dfddab8f8c5'
        sealed_height, prune_after, pruned_height = 1713072, 1713192, 1713198
    else:
        root = root or ('00' * 32)
        manifest_digest = manifest_digest or ('11' * 32)
        sealed_height, prune_after, pruned_height = 10, 20, 21
    return {
        'epoch': str(epoch),
        'status': status,
        'count': count,
        'root': root,
        'sealed_height': str(sealed_height),
        'prune_after': str(prune_after),
        'manifest_digest': manifest_digest,
        'pruned_height': str(pruned_height) if status == 'pruned' else '0',
    }


class FakeRpc:
    def __init__(self, meta_obj, network=CHAIN):
        self.meta_obj = meta_obj
        self.network_value = network
    def network(self):
        return self.network_value
    def query_string(self, expression):
        if '.EpochJSON(' in expression:
            return json.dumps(self.meta_obj)
        raise AssertionError('unexpected query: ' + expression)


def fake_archive(meta_obj, network=CHAIN):
    a = archive.Archive(archive.RpcClient('http://127.0.0.1:1'), CHAIN, PRODUCER)
    a.client = FakeRpc(meta_obj, network=network)
    return a


class ReadSpy(io.BytesIO):
    """File-like object that records the size of each read request."""

    def __init__(self, data):
        super().__init__(data)
        self.read_sizes = []

    def read(self, size=-1):
        self.read_sizes.append(size)
        return super().read(size)


class PortalUnitTests(unittest.TestCase):
    def test_round_payload_pruned_epoch1_has_records_from_trusted_manifest(self):
        with mock.patch.object(app, '_client', return_value=fake_archive(meta(1, 'pruned'))):
            payload = app.round_payload(1)
        self.assertEqual(payload['status'], 'ok')
        self.assertEqual(payload['round']['status'], 'pruned')
        self.assertEqual(payload['round']['root'], 'a00708d6b25b93c7471ed612658581085026ff264a0fd5f89ab4cc5dc9ce2261')
        self.assertEqual(payload['archive']['status'], 'available')
        self.assertEqual(payload['records'][0]['match_id'], 'smoke-01')
        self.assertEqual(payload['records'][0]['ordinal'], 0)

    def test_round_payload_pruned_epoch2_has_backup(self):
        with mock.patch.object(app, '_client', return_value=fake_archive(meta(2, 'pruned'))):
            payload = app.round_payload(2)
        self.assertEqual(payload['records'][0]['match_id'], 'backup-01')

    def test_round_payload_digest_mismatch_disables_archive(self):
        bad = meta(1, 'pruned', manifest_digest='00' * 32)
        with mock.patch.object(app, '_client', return_value=fake_archive(bad)):
            payload = app.round_payload(1)
        self.assertEqual(payload['archive']['status'], 'archive_unavailable')
        self.assertEqual(payload['records'], [])

    def test_round_payload_root_mismatch_disables_archive(self):
        bad = meta(1, 'pruned', root='11' * 32)
        with mock.patch.object(app, '_client', return_value=fake_archive(bad)):
            payload = app.round_payload(1)
        self.assertEqual(payload['archive']['status'], 'archive_unavailable')

    def test_round_payload_no_trusted_copy(self):
        # epoch 99 has no manifest mapping
        m = meta(99, 'pruned')
        with mock.patch.object(app, '_client', return_value=fake_archive(m)):
            payload = app.round_payload(99)
        self.assertEqual(payload['archive']['status'], 'archive_unavailable')
        self.assertIn('not available', payload['archive']['message'].lower())

    def test_manifest_read_is_bounded_before_size_check(self):
        spy = ReadSpy(b'x' * (codec.MANIFEST_MAX_BYTES + 100))
        parsed = archive.parse_epoch_meta(1, meta(1, 'pruned'))
        with mock.patch('builtins.open', return_value=spy):
            with self.assertRaises(app.PortalError) as ctx:
                app._load_trusted_manifest(1, parsed)
        self.assertEqual(ctx.exception.status, 'archive_unavailable')
        self.assertEqual(spy.read_sizes, [codec.MANIFEST_MAX_BYTES + 1])

    def test_manifest_oversized_file_is_rejected(self):
        parsed = archive.parse_epoch_meta(1, meta(1, 'pruned'))
        with tempfile.NamedTemporaryFile() as tmp:
            tmp.write(b'x' * (codec.MANIFEST_MAX_BYTES + 1))
            tmp.flush()
            with mock.patch.dict(app.ROUND_MANIFESTS, {1: Path(tmp.name)}):
                with self.assertRaises(app.PortalError) as ctx:
                    app._load_trusted_manifest(1, parsed)
        self.assertEqual(ctx.exception.status, 'archive_unavailable')
        self.assertIn('size limit', ctx.exception.message)

    def test_manifest_read_error_degrades_to_archive_unavailable(self):
        parsed = archive.parse_epoch_meta(1, meta(1, 'pruned'))
        with mock.patch('builtins.open', side_effect=OSError('denied')):
            with self.assertRaises(app.PortalError) as ctx:
                app._load_trusted_manifest(1, parsed)
        self.assertEqual(ctx.exception.status, 'archive_unavailable')

    def test_manifest_read_error_does_not_block_receipt_verification(self):
        receipt = Path('fixtures/onyx/epoch-1/receipt-0.json').read_text(encoding='utf-8')
        missing = Path('/nonexistent/seasonledger-manifest.json')
        with mock.patch.dict(app.ROUND_MANIFESTS, {1: missing}), \
             mock.patch.object(app, '_client', return_value=fake_archive(meta(1, 'pruned'))):
            payload = app.round_payload(1)
            result = app.verify_receipt_text(receipt)
        self.assertEqual(payload['archive']['status'], 'archive_unavailable')
        self.assertEqual(result['status'], 'valid')

    def test_receipt_payload_builds_from_real_ordinal(self):
        with mock.patch.object(app, '_client', return_value=fake_archive(meta(1, 'pruned'))):
            info, receipt_bytes = app.receipt_payload(1, 0)
        receipt = archive.parse_receipt_text(receipt_bytes.decode('utf-8'))
        self.assertEqual(receipt['ordinal'], 0)
        self.assertEqual(receipt['epoch'], 1)
        self.assertEqual(receipt['_record'].match_id, 'smoke-01')
        # same as fixture
        fixture = json.loads(Path('fixtures/onyx/epoch-1/receipt-0.json').read_text(encoding='utf-8'))
        self.assertEqual(receipt['record'], fixture['record'])
        self.assertEqual(receipt['proof'], fixture['proof'])

    def test_receipt_payload_refuses_when_digest_mismatch(self):
        bad = meta(1, 'pruned', manifest_digest='00' * 32)
        with mock.patch.object(app, '_client', return_value=fake_archive(bad)):
            with self.assertRaises(app.PortalError) as ctx:
                app.receipt_payload(1, 0)
        self.assertEqual(ctx.exception.status, 'archive_unavailable')

    def test_verify_valid_receipt_pruned(self):
        receipt = Path('fixtures/onyx/epoch-1/receipt-0.json').read_text(encoding='utf-8')
        with mock.patch.object(app, '_client', return_value=fake_archive(meta(1, 'pruned'))):
            result = app.verify_receipt_text(receipt)
        self.assertEqual(result['status'], 'valid')
        self.assertEqual(result['verified_epoch'], '1')
        self.assertEqual(result['epoch_status'], 'pruned')
        self.assertEqual(result['match_id'], 'smoke-01')

    def test_verify_mutated_receipt_invalid(self):
        receipt = Path('fixtures/onyx/epoch-1/receipt-mutated.json').read_text(encoding='utf-8')
        with mock.patch.object(app, '_client', return_value=fake_archive(meta(1, 'pruned'))):
            result = app.verify_receipt_text(receipt)
        self.assertEqual(result['status'], 'invalid')
        self.assertEqual(result['verified_epoch'], '1')

    def test_verify_wrong_domain_receipt(self):
        receipt = json.loads(Path('fixtures/onyx/epoch-1/receipt-0.json').read_text(encoding='utf-8'))
        receipt['chain_id'] = 'other'
        with mock.patch.object(app, '_client') as c:
            result = app.verify_receipt_text(json.dumps(receipt))
        self.assertEqual(result['status'], 'invalid')
        c.assert_not_called()

    def test_verify_wrong_producer_receipt(self):
        receipt = json.loads(Path('fixtures/onyx/epoch-1/receipt-0.json').read_text(encoding='utf-8'))
        receipt['producer'] = 'gno.land/r/demo/other/v1'
        with mock.patch.object(app, '_client') as c:
            result = app.verify_receipt_text(json.dumps(receipt))
        self.assertEqual(result['status'], 'invalid')
        c.assert_not_called()

    def test_verify_rpc_unavailable(self):
        receipt = Path('fixtures/onyx/epoch-1/receipt-0.json').read_text(encoding='utf-8')
        class Bad(archive.Archive):
            def __init__(self):
                pass
            def verify(self, *a, **k):
                raise archive.RpcUnavailable('nope')
        with mock.patch.object(app, '_client', return_value=Bad()):
            result = app.verify_receipt_text(receipt)
        self.assertEqual(result['status'], 'rpc_unavailable')
        self.assertEqual(result['verified_epoch'], '1')

    def test_verify_epoch_missing(self):
        receipt = Path('fixtures/onyx/epoch-1/receipt-0.json').read_text(encoding='utf-8')
        class Bad(archive.Archive):
            def __init__(self):
                pass
            def verify(self, *a, **k):
                raise archive.EpochMissing('epoch 1 does not exist')
        with mock.patch.object(app, '_client', return_value=Bad()):
            result = app.verify_receipt_text(receipt)
        self.assertEqual(result['status'], 'epoch_missing')

    def test_verify_not_sealed(self):
        receipt = Path('fixtures/onyx/epoch-1/receipt-0.json').read_text(encoding='utf-8')
        class Bad(archive.Archive):
            def __init__(self):
                pass
            def verify(self, *a, **k):
                raise archive.EpochNotSealed('epoch 1 is open, not verifiable')
        with mock.patch.object(app, '_client', return_value=Bad()):
            result = app.verify_receipt_text(receipt)
        self.assertEqual(result['status'], 'not_verifiable')

    def test_verify_malformed_receipt(self):
        result = app.verify_receipt_text('{nope')
        self.assertEqual(result['status'], 'invalid')

    def test_verify_oversized_receipt(self):
        result = app.verify_receipt_text('{' + ' ' * (codec.RECEIPT_MAX_BYTES + 10) + '}')
        self.assertEqual(result['status'], 'invalid')
        self.assertIn('4', result['message'])

    def test_verify_trailing_garbage_rejected(self):
        receipt = Path('fixtures/onyx/epoch-1/receipt-0.json').read_text(encoding='utf-8')
        # add unknown field via string manipulation would break parse; use object
        obj = json.loads(receipt)
        obj['extra'] = 'x'
        result = app.verify_receipt_text(json.dumps(obj))
        self.assertEqual(result['status'], 'invalid')

    def test_verify_empty_proof_single_leaf_valid(self):
        # epoch 1 receipt has empty proof and is single leaf - valid case
        receipt = Path('fixtures/onyx/epoch-1/receipt-0.json').read_text(encoding='utf-8')
        r = json.loads(receipt)
        self.assertEqual(r['proof'], '')
        with mock.patch.object(app, '_client', return_value=fake_archive(meta(1, 'pruned'))):
            result = app.verify_receipt_text(receipt)
        self.assertEqual(result['status'], 'valid')


class PortalHTTPTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), app.PortalHandler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def get(self, path):
        import urllib.request
        req = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}')
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.headers.get('Content-Type'), r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers.get('Content-Type'), e.read()

    def post_json(self, path, obj):
        import urllib.request
        body = json.dumps(obj).encode('utf-8')
        req = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', data=body, headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def post_raw(self, path, body):
        import urllib.request
        if isinstance(body, str):
            body = body.encode('utf-8')
        req = urllib.request.Request(
            f'http://127.0.0.1:{self.port}{path}',
            data=body,
            headers={'Content-Type': 'application/json; charset=utf-8'},
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_index(self):
        status, ctype, body = self.get('/round/1')
        self.assertEqual(status, 200)
        self.assertIn('text/html', ctype)
        self.assertIn(b'Season Ledger', body)

    def test_config(self):
        status, ctype, body = self.get('/api/config')
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data['chain_id'], CHAIN)
        self.assertEqual(data['producer'], PRODUCER)

    def test_round_api(self):
        with mock.patch.object(app, '_client', return_value=fake_archive(meta(1, 'pruned'))):
            status, ctype, body = self.get('/api/round/1')
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data['records'][0]['match_id'], 'smoke-01')

    def test_round_api_rejects_invalid_route_ids(self):
        for path in ('/api/round/0', '/api/round/abc', '/api/round/9223372036854775808', '/api/round/%D9%A1'):
            status, ctype, body = self.get(path)
            self.assertEqual(status, 400, path)
            self.assertEqual(json.loads(body)['status'], 'invalid', path)

    def test_route_uint_rejects_non_ascii_digits_before_conversion(self):
        with self.assertRaises(app.PortalError) as ctx:
            app._parse_route_uint('١٢', 'Round id', 1, codec.MAX_EPOCH)
        self.assertEqual(ctx.exception.status, 'invalid')

    def test_round_api_accepts_int64_max_as_decimal_string(self):
        epoch = codec.MAX_EPOCH
        with mock.patch.object(app, '_client', return_value=fake_archive(meta(epoch, 'pruned'))):
            status, ctype, body = self.get(f'/api/round/{epoch}')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['round']['epoch'], str(epoch))

    def test_download_rejects_invalid_route_ids(self):
        for path in ('/api/round/0/receipt/0/download', '/api/round/1/receipt/32/download'):
            status, ctype, body = self.get(path)
            self.assertEqual(status, 400, path)
            self.assertEqual(json.loads(body)['status'], 'invalid', path)

    def test_download_receipt(self):
        with mock.patch.object(app, '_client', return_value=fake_archive(meta(1, 'pruned'))):
            status, ctype, body = self.get('/api/round/1/receipt/0/download')
        self.assertEqual(status, 200)
        self.assertIn('application/json', ctype)
        receipt = json.loads(body)
        self.assertEqual(receipt['format'], 'seasonledger-receipt-v1')
        self.assertEqual(receipt['ordinal'], 0)

    def test_download_blocked_on_digest_mismatch(self):
        with mock.patch.object(app, '_client', return_value=fake_archive(meta(1, 'pruned', manifest_digest='00'*32))):
            status, ctype, body = self.get('/api/round/1/receipt/0/download')
        self.assertEqual(status, 409)
        data = json.loads(body)
        self.assertEqual(data['status'], 'archive_unavailable')

    def test_verify_endpoint_valid(self):
        receipt = Path('fixtures/onyx/epoch-1/receipt-0.json').read_text(encoding='utf-8')
        with mock.patch.object(app, '_client', return_value=fake_archive(meta(1, 'pruned'))):
            status, data = self.post_raw('/api/verify', receipt)
        self.assertEqual(status, 200)
        self.assertEqual(data['status'], 'valid')
        self.assertEqual(data['verified_epoch'], '1')

    def test_verify_endpoint_accepts_4096_byte_raw_receipt(self):
        receipt = Path('fixtures/onyx/epoch-1/receipt-0.json').read_text(encoding='utf-8')
        padded = receipt + ' ' * (codec.RECEIPT_MAX_BYTES - len(receipt.encode('utf-8')))
        self.assertEqual(len(padded.encode('utf-8')), codec.RECEIPT_MAX_BYTES)
        with mock.patch.object(app, '_client', return_value=fake_archive(meta(1, 'pruned'))):
            status, data = self.post_raw('/api/verify', padded)
        self.assertEqual(status, 200)
        self.assertEqual(data['status'], 'valid')

    def test_verify_endpoint_rejects_oversized_raw_receipt(self):
        receipt = Path('fixtures/onyx/epoch-1/receipt-0.json').read_text(encoding='utf-8')
        too_big = receipt + ' ' * (codec.RECEIPT_MAX_BYTES + 1 - len(receipt.encode('utf-8')))
        with mock.patch.object(app, '_client', return_value=fake_archive(meta(1, 'pruned'))):
            status, data = self.post_raw('/api/verify', too_big)
        self.assertEqual(status, 413)
        self.assertEqual(data['status'], 'invalid')

    def test_verify_endpoint_rejects_non_utf8_body(self):
        status, data = self.post_raw('/api/verify', b'\xff\xfe')
        self.assertEqual(status, 400)
        self.assertEqual(data['status'], 'invalid')

    def test_verify_endpoint_mutated(self):
        receipt = Path('fixtures/onyx/epoch-1/receipt-mutated.json').read_text(encoding='utf-8')
        with mock.patch.object(app, '_client', return_value=fake_archive(meta(1, 'pruned'))):
            status, data = self.post_raw('/api/verify', receipt)
        self.assertEqual(status, 200)
        self.assertEqual(data['status'], 'invalid')

    def test_verify_endpoint_rpc_unavailable(self):
        receipt = Path('fixtures/onyx/epoch-1/receipt-0.json').read_text(encoding='utf-8')
        class Bad(archive.Archive):
            def __init__(self): pass
            def verify(self, *a, **k): raise archive.RpcUnavailable('down')
        with mock.patch.object(app, '_client', return_value=Bad()):
            status, data = self.post_raw('/api/verify', receipt)
        self.assertEqual(status, 200)
        self.assertEqual(data['status'], 'rpc_unavailable')

    def test_example_verify_endpoint(self):
        with mock.patch.object(app, '_client', return_value=fake_archive(meta(1, 'pruned'))):
            status, data = self.post_json('/api/example/valid-r1-ordinal-0/verify', {})
        # POST endpoint uses path parsing; body not required
        self.assertEqual(status, 200)
        self.assertEqual(data['status'], 'valid')

    def test_examples_list(self):
        status, ctype, body = self.get('/api/examples')
        data = json.loads(body)
        names = [e['name'] for e in data['examples']]
        self.assertIn('valid-r1-ordinal-0', names)
        self.assertIn('mutated-r1-ordinal-0', names)


if __name__ == '__main__':
    unittest.main()
