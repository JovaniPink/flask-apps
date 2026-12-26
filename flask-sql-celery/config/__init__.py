import os
import sys
import config.settings

_TRUE_VALUES = {'1', 'true', 'yes', 'on'}
_FALSE_VALUES = {'0', 'false', 'no', 'off'}


def _parse_bool(name, raw):
    normalized = raw.strip().lower()
    if normalized in _TRUE_VALUES:
        return True
    if normalized in _FALSE_VALUES:
        return False
    raise ValueError(f'Invalid boolean value for {name}: {raw!r}')


def load_config(environ=None):
    env_map = os.environ if environ is None else environ
    app_env = env_map.get('APP_ENV', 'Dev')
    config_cls = getattr(config.settings, '{0}Config'.format(app_env), None)
    if config_cls is None or not isinstance(config_cls, type):
        raise ValueError(f'Unknown APP_ENV: {app_env!r}')

    current = config_cls()
    values = {'APP_ENV': app_env}
    for atr in [f for f in dir(current) if '__' not in f]:
        default = getattr(current, atr)
        if atr in env_map:
            raw = env_map[atr]
            val = _parse_bool(atr, raw) if isinstance(default, bool) else raw
        else:
            val = default
        values[atr] = val

    # Keep DB-backed Celery results aligned when SQLALCHEMY_DATABASE_URI is
    # overridden via environment without an explicit CELERY_RESULT_BACKEND.
    if (
        'CELERY_RESULT_BACKEND' not in env_map
        and getattr(current, 'CELERY_RESULT_BACKEND', None)
        == 'db+' + getattr(current, 'SQLALCHEMY_DATABASE_URI', '')
        and values.get('SQLALCHEMY_DATABASE_URI')
    ):
        values['CELERY_RESULT_BACKEND'] = 'db+' + values['SQLALCHEMY_DATABASE_URI']

    return values


_loaded = load_config()
for _atr, _val in _loaded.items():
    setattr(sys.modules[__name__], _atr, _val)


def as_dict():
    module = sys.modules[__name__]
    return {
        atr: getattr(module, atr)
        for atr in dir(module)
        if atr.isupper() and not atr.startswith('_')
    }
