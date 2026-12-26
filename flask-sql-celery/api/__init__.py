import logging

from celery.exceptions import CeleryError
from flask import jsonify
from flask_restful import Api, Resource
from kombu.exceptions import KombuError
from sqlalchemy.exc import SQLAlchemyError

from tasks import celery
import config

logger = logging.getLogger(__name__)

api = Api(prefix=config.API_PREFIX)


class TaskStatusAPI(Resource):
    def get(self, task_id):
        cleaned_task_id = task_id.strip()
        if not cleaned_task_id:
            return {'status': 'error', 'error': 'Invalid task_id'}, 400

        try:
            task = celery.AsyncResult(cleaned_task_id)
            state = task.state
            result = task.result
        except (CeleryError, KombuError, SQLAlchemyError, OSError):
            logger.exception('Failed to fetch status for task %s', cleaned_task_id)
            return {'status': 'error', 'error': 'Task result backend unavailable'}, 503

        if state in ('FAILURE', 'REVOKED') or isinstance(result, BaseException):
            error_message = str(result) if result is not None else state
            return {'status': 'failed', 'state': state, 'error': error_message}, 500

        if state == 'SUCCESS':
            return jsonify(result)

        return {'status': 'pending', 'state': state}, 202


class DataProcessingAPI(Resource):
    def post(self):
        try:
            task = process_data.delay()
        except (CeleryError, KombuError, OSError) as exc:
            logger.exception('Failed to enqueue process_data task: %s', exc)
            return {'status': 'error', 'error': 'Task broker unavailable'}, 503

        task_id = getattr(task, 'id', None)
        if not isinstance(task_id, str) or not task_id.strip():
            return {
                'status': 'error',
                'error': 'Task submission did not return an identifier',
            }, 502

        return {'task_id': task_id}, 200


@celery.task()
def process_data():
    return {'status': 'processed'}


# data processing endpoint
api.add_resource(DataProcessingAPI, '/process_data')

# task status endpoint
api.add_resource(TaskStatusAPI, '/tasks/<string:task_id>')
