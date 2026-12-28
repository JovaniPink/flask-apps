from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import pytest
from kombu.exceptions import OperationalError
from sqlalchemy.exc import OperationalError as SQLAlchemyOperationalError

import api as api_module
import app as app_module
import config as config_module
from app import create_app
from models import User, db
from scripts import check_worker


def test_health_and_database_contract():
    app = create_app()

    with app.app_context():
        db.create_all()
        db.session.add(User(username='tester', email='tester@example.com'))
        db.session.commit()
        assert db.session.scalar(db.select(User.username)) == 'tester'

    client = app.test_client()
    assert client.get('/').text == 'Hello, World!'
    response = client.get('/healthz')
    assert response.status_code == 200
    assert response.get_json() == {'status': 'ok'}


def test_healthz_fails_closed_when_database_is_unavailable():
    app = create_app()
    client = app.test_client()

    with patch.object(
        db.session,
        'execute',
        side_effect=SQLAlchemyOperationalError('SELECT 1', {}, Exception('db down')),
    ):
        response = client.get('/healthz')

    assert response.status_code == 503
    payload = response.get_json()
    assert payload['status'] == 'error'
    assert payload['checks']['database'] == 'error'


def test_healthz_fails_closed_when_worker_task_is_unregistered():
    app = create_app()
    client = app.test_client()
    fake_celery = SimpleNamespace(
        tasks={},
        conf=SimpleNamespace(
            task_always_eager=True,
            result_backend='cache+memory://',
            broker_url='memory://',
            control_queue_exclusive=True,
            event_queue_exclusive=True,
        ),
    )

    with patch.object(app_module, 'celery', fake_celery):
        response = client.get('/healthz')

    assert response.status_code == 503
    payload = response.get_json()
    assert payload['status'] == 'error'
    assert payload['checks']['tasks'] == 'error'


@pytest.mark.parametrize(
    ('conf_overrides', 'expected_failed_check'),
    [
        ({'result_backend': 'rpc://'}, 'result_backend'),
        ({'control_queue_exclusive': False}, 'broker'),
        ({'event_queue_exclusive': False}, 'broker'),
    ],
)
def test_healthz_rejects_broken_non_eager_celery_configuration(
    conf_overrides, expected_failed_check
):
    app = create_app()
    client = app.test_client()
    conf_values = {
        'task_always_eager': False,
        'result_backend': 'db+postgresql+psycopg://u:p@db:5432/app',
        'broker_url': 'pyamqp://u:p@broker//',
        'control_queue_exclusive': True,
        'event_queue_exclusive': True,
        **conf_overrides,
    }
    connection_cm = MagicMock()
    connection_cm.__enter__.return_value = MagicMock()
    fake_celery = SimpleNamespace(
        tasks={'api.process_data': object()},
        conf=SimpleNamespace(**conf_values),
        connection_for_write=Mock(return_value=connection_cm),
    )

    with patch.object(app_module, 'celery', fake_celery):
        response = client.get('/healthz')

    assert response.status_code == 503
    payload = response.get_json()
    assert payload['status'] == 'error'
    assert payload['checks'][expected_failed_check] == 'error'


def test_healthz_fails_closed_when_non_eager_broker_is_unreachable():
    app = create_app()
    client = app.test_client()
    connection = MagicMock()
    connection.ensure_connection.side_effect = OperationalError('broker unreachable')
    connection_cm = MagicMock()
    connection_cm.__enter__.return_value = connection
    fake_celery = SimpleNamespace(
        tasks={'api.process_data': object()},
        conf=SimpleNamespace(
            task_always_eager=False,
            result_backend='db+postgresql+psycopg://u:p@db:5432/app',
            broker_url='pyamqp://u:p@broker//',
            control_queue_exclusive=True,
            event_queue_exclusive=True,
        ),
        connection_for_write=Mock(return_value=connection_cm),
    )

    with patch.object(app_module, 'celery', fake_celery):
        response = client.get('/healthz')

    assert response.status_code == 503
    payload = response.get_json()
    assert payload['status'] == 'error'
    assert payload['checks']['broker'] == 'error'
    connection.ensure_connection.assert_called_once_with(max_retries=0)


def test_celery_task_runs_eagerly():
    app = create_app()
    response = app.test_client().post('/api/process_data')

    assert response.status_code == 200
    task_id = response.get_json()['task_id']
    status_response = app.test_client().get(f'/api/tasks/{task_id}')
    assert status_response.status_code == 200
    assert status_response.get_json() == {'status': 'processed'}


def test_process_data_returns_503_when_broker_is_unavailable():
    app = create_app()
    client = app.test_client()

    with patch.object(
        api_module.process_data,
        'delay',
        side_effect=OperationalError('transient_nonexcl_queues disabled'),
    ):
        response = client.post('/api/process_data')

    assert response.status_code == 503
    assert response.get_json() == {
        'status': 'error',
        'error': 'Task broker unavailable',
    }


def test_task_status_serializes_failed_task_exception_as_json():
    app = create_app()
    client = app.test_client()
    failed = Mock(state='FAILURE', result=RuntimeError('worker crashed'))

    with patch.object(api_module.celery, 'AsyncResult', return_value=failed):
        response = client.get('/api/tasks/task-failed-1')

    assert response.status_code == 500
    assert response.get_json() == {
        'status': 'failed',
        'state': 'FAILURE',
        'error': 'worker crashed',
    }


def test_task_status_returns_202_for_pending_task():
    app = create_app()
    client = app.test_client()
    pending = Mock(state='PENDING', result=None)

    with patch.object(api_module.celery, 'AsyncResult', return_value=pending):
        response = client.get('/api/tasks/task-pending-1')

    assert response.status_code == 202
    assert response.get_json() == {'status': 'pending', 'state': 'PENDING'}


def test_task_status_returns_503_when_result_backend_fails():
    app = create_app()
    client = app.test_client()

    with patch.object(
        api_module.celery,
        'AsyncResult',
        side_effect=SQLAlchemyOperationalError('SELECT', {}, Exception('pg down')),
    ):
        response = client.get('/api/tasks/task-err-1')

    assert response.status_code == 503
    assert response.get_json() == {
        'status': 'error',
        'error': 'Task result backend unavailable',
    }


def test_task_status_rejects_blank_task_id():
    app = create_app()
    response = app.test_client().get('/api/tasks/%20%20')

    assert response.status_code == 400
    assert response.get_json() == {'status': 'error', 'error': 'Invalid task_id'}


def test_config_coerces_booleans_validates_env_and_exposes_clean_dict():
    cfg = config_module.load_config(
        {
            'APP_ENV': 'Production',
            'DEBUG': 'false',
            'CELERY_TASK_ALWAYS_EAGER': '0',
            'SQLALCHEMY_DATABASE_URI': 'postgresql+psycopg://u:p@custom-db:5432/app',
        }
    )
    assert cfg['DEBUG'] is False
    assert cfg['CELERY_TASK_ALWAYS_EAGER'] is False
    assert cfg['CELERY_RESULT_BACKEND'] == 'db+postgresql+psycopg://u:p@custom-db:5432/app'

    with pytest.raises(ValueError, match='Invalid boolean value'):
        config_module.load_config({'APP_ENV': 'Test', 'TESTING': 'not-a-bool'})

    with pytest.raises(ValueError, match='Unknown APP_ENV'):
        config_module.load_config({'APP_ENV': 'NonExistent'})

    exported = config_module.as_dict()
    assert exported['APP_ENV'] == 'Test'
    assert 'os' not in exported
    assert 'sys' not in exported
    assert 'as_dict' not in exported


def test_check_worker_polls_until_processed_and_fails_fast_on_failure(capsys):
    responses = iter([
        {'task_id': 'abc-123'},
        {'status': 'pending', 'state': 'PENDING'},
        {'status': 'processed'},
    ])
    with patch.object(check_worker, 'read_json', side_effect=lambda *a, **kw: next(responses)):
        check_worker.main(['--base-url', 'http://127.0.0.1:5000', '--attempts', '3', '--poll-interval', '0'])
    assert 'Worker executed the sample task' in capsys.readouterr().out

    calls = 0

    def fail_immediately(url, *, post=False):
        nonlocal calls
        calls += 1
        if post:
            return {'task_id': 'bad-123'}
        return {'status': 'failed', 'state': 'FAILURE', 'error': 'boom'}

    with patch.object(check_worker, 'read_json', side_effect=fail_immediately):
        with pytest.raises(RuntimeError, match='Worker task failed'):
            check_worker.main(['--attempts', '5', '--poll-interval', '0'])
    assert calls == 2


def test_check_worker_end_to_end_over_loopback_http(capsys):
    import threading
    from wsgiref.simple_server import make_server

    app = create_app()
    server = make_server('127.0.0.1', 0, app)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f'http://127.0.0.1:{port}'
        check_worker.main(['--base-url', base_url, '--attempts', '3', '--poll-interval', '0'])
        assert 'Worker executed the sample task' in capsys.readouterr().out

        with patch.object(
            api_module.process_data,
            'delay',
            side_effect=OperationalError('broker down'),
        ):
            with pytest.raises(RuntimeError, match='HTTP 503.*Task broker unavailable'):
                check_worker.main(['--base-url', base_url, '--attempts', '1', '--poll-interval', '0'])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_worker_loads_the_task_without_web_process_imports():
    import os
    import subprocess
    import sys

    subprocess.run(
        [sys.executable, '-c',
         'from tasks import celery; celery.loader.import_default_modules(); '
         'assert "api.process_data" in celery.tasks'],
        env={**os.environ, 'APP_ENV': 'Test'},
        check=True,
        timeout=30,
    )
