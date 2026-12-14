"""
WSGI config for config project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.1/howto/deployment/wsgi/
"""

import logging
import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

application = get_wsgi_application()
app = application

try:
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    _executor = MigrationExecutor(connection)
    _plan = _executor.migration_plan(_executor.loader.graph.leaf_nodes())
    if _plan:
        logging.getLogger('django').warning(
            'Pending database migrations detected (%d unapplied). Run "python manage.py migrate --noinput".',
            len(_plan),
        )
except Exception as _exc:
    logging.getLogger('django').warning('Startup migration check skipped: %s', _exc)
