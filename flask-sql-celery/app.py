import logging
import os
import click
import config
from api import api

from flask import Flask

from models import db
from tasks import celery

logging.basicConfig(level=logging.DEBUG,
                    format='[%(asctime)s]: {} %(levelname)s %(message)s'.format(os.getpid()),
                    datefmt='%Y-%m-%d %H:%M:%S',
                    handlers=[logging.StreamHandler()])

logger = logging.getLogger()

_AMQP_SCHEMES = ('amqp://', 'pyamqp://', 'amqps://')


def check_runtime_health(celery_app=None):
    if celery_app is None:
        celery_app = celery
    checks = {}

    try:
        db.session.execute(db.text('SELECT 1'))
        checks['database'] = 'ok'
    except Exception as exc:
        db.session.rollback()
        logger.warning('Health check database failure: %s', exc)
        checks['database'] = 'error'

    if 'api.process_data' in celery_app.tasks:
        checks['tasks'] = 'ok'
    else:
        logger.warning('Health check missing registered task api.process_data')
        checks['tasks'] = 'error'

    eager = bool(celery_app.conf.task_always_eager)
    backend = str(celery_app.conf.result_backend or '').strip()
    if not backend or (not eager and backend.startswith('rpc://')):
        logger.warning('Health check invalid result backend configuration: %r', backend)
        checks['result_backend'] = 'error'
    else:
        checks['result_backend'] = 'ok'

    broker_url = str(celery_app.conf.broker_url or '').strip()
    if not broker_url:
        checks['broker'] = 'error'
    elif eager:
        checks['broker'] = 'ok'
    elif broker_url.startswith(_AMQP_SCHEMES) and not (
        celery_app.conf.control_queue_exclusive and celery_app.conf.event_queue_exclusive
    ):
        logger.warning('Health check requires exclusive RabbitMQ control/event queues')
        checks['broker'] = 'error'
    else:
        try:
            with celery_app.connection_for_write(connect_timeout=2) as connection:
                connection.ensure_connection(max_retries=0)
            checks['broker'] = 'ok'
        except Exception as exc:
            logger.warning('Health check broker failure: %s', exc)
            checks['broker'] = 'error'

    return all(state == 'ok' for state in checks.values()), checks


def create_app():
    logger.info(f'Starting app in {config.APP_ENV} environment')
    app = Flask(__name__)
    app.config.from_object('config')
    api.init_app(app)

    # initialize SQLAlchemy
    db.init_app(app)

    # define hello world page

    @app.route('/')
    def hello_world():
        return 'Hello, World!'

    @app.get('/healthz')
    def healthcheck():
        healthy, checks = check_runtime_health()
        if not healthy:
            return {'status': 'error', 'checks': checks}, 503
        return {'status': 'ok'}, 200

    @app.cli.command('init-db')
    def init_db():
        """Create the example schema after PostgreSQL is ready."""
        db.create_all()
        click.echo('Database initialized.')

    return app


if __name__ == "__main__":
    app = create_app()
    app.run(host='0.0.0.0', debug=True)
