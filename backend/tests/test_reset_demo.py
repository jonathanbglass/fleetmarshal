"""Demo reset must use the connection ExternalId and only explicit isDemo rows."""
import json
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[2]


def test_find_demo_connections_ignores_name(monkeypatch):
    import reset_demo

    table = MagicMock()
    table.scan.return_value = {'Items': [
        {'id': 'named', 'name': 'demo lab', 'isDemo': False, 'roleArn': 'arn:aws:iam::123456789012:role/FleetMarshalRole'},
        {'id': 'flagged', 'name': 'Prod', 'isDemo': True, 'roleArn': 'arn:aws:iam::123456789012:role/FleetMarshalRole'},
    ]}
    monkeypatch.setattr(reset_demo, 'dynamodb', MagicMock(Table=lambda name: table))

    found = reset_demo._find_demo_connections()
    assert [item['id'] for item in found] == ['flagged']


def test_assume_mgmt_role_passes_external_id(monkeypatch):
    import reset_demo

    seen = {}

    class FakeSTS:
        def assume_role(self, **kwargs):
            seen.update(kwargs)
            return {'Credentials': {
                'AccessKeyId': 'AKIAIOSFODNN7EXAMPLE',
                'SecretAccessKey': 'secret',
                'SessionToken': 'token',
            }}

    monkeypatch.setattr(reset_demo.boto3, 'client', lambda *args, **kwargs: FakeSTS())
    session = reset_demo._assume_mgmt_role(
        'arn:aws:iam::123456789012:role/FleetMarshalRole',
        'ext-123',
    )
    assert seen['ExternalId'] == 'ext-123'
    assert seen['RoleArn'].endswith(':role/FleetMarshalRole')
    assert session is not None


def test_assume_mgmt_role_omits_external_id_when_unset(monkeypatch):
    import reset_demo

    seen = {}

    class FakeSTS:
        def assume_role(self, **kwargs):
            seen.update(kwargs)
            return {'Credentials': {
                'AccessKeyId': 'AKIAIOSFODNN7EXAMPLE',
                'SecretAccessKey': 'secret',
                'SessionToken': 'token',
            }}

    monkeypatch.setattr(reset_demo.boto3, 'client', lambda *args, **kwargs: FakeSTS())
    reset_demo._assume_mgmt_role('arn:aws:iam::123456789012:role/FleetMarshalRole')
    assert 'ExternalId' not in seen


def test_handler_passes_the_connection_external_id(monkeypatch):
    import reset_demo

    seen = {}

    def fake_assume(role_arn, external_id=None):
        seen['role_arn'] = role_arn
        seen['external_id'] = external_id
        raise RuntimeError('stop after assume')

    monkeypatch.setattr(reset_demo, '_find_demo_connections', lambda: [{
        'id': 'c1',
        'name': 'Demo',
        'roleArn': 'arn:aws:iam::123456789012:role/FleetMarshalRole',
        'externalId': 'ext-abc',
        'tenantId': 't1',
        'isDemo': True,
    }])
    monkeypatch.setattr(reset_demo, '_assume_mgmt_role', fake_assume)

    result = reset_demo.handler({}, None)
    assert seen['external_id'] == 'ext-abc'
    assert json.loads(result['body'])['results'] == []


def test_reset_demo_does_not_share_scheduled_revert_minute():
    catalog = json.loads((ROOT / 'infra' / 'catalog.json').read_text())
    revert = catalog['scheduledRevert']['schedule']['expression']
    reset = catalog['resetDemo']['schedule']['expression']
    assert revert == 'cron(0 5 * * ? *)'
    assert reset == 'cron(30 5 * * ? *)'
    assert revert != reset
