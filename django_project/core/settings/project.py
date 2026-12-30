# coding=utf-8

"""Project level settings.

Adjust these values as needed but don't commit passwords etc. to any public
repository!
"""

import os  # noqa

import ast

from django.utils.translation import gettext_lazy as _

from .contrib import *  # noqa
from .utils import code_release_version, code_commit_release_version

ALLOWED_HOSTS = ['*']
# People who receive error emails, as a list of (name, email).
# Use [] to send none.
ADMINS = ast.literal_eval(
    os.environ.get('ADMINS') or "[('danang', 'danang@kartoza.com')]"
)
DATABASES = {
    'default': {
        'ENGINE': 'django.contrib.gis.db.backends.postgis',
        'NAME': os.environ['DATABASE_NAME'],
        'USER': os.environ['DATABASE_USERNAME'],
        'PASSWORD': os.environ['DATABASE_PASSWORD'],
        'HOST': os.environ['DATABASE_HOST'],
        'PORT': 5432,
        'TEST_NAME': 'unittests',
    }
}

# Due to profile page does not available,
# this will redirect to home page after login
LOGIN_REDIRECT_URL = '/'

# How many versions to list in each project box
PROJECT_VERSION_LIST_SIZE = 10

# Set debug to false for production
DEBUG = TEMPLATE_DEBUG = False

SOUTH_TESTS_MIGRATE = False

# Set languages which want to be translated
LANGUAGES = (
    ('en', _('English')),
)

# Set storage path for the translation files
LOCALE_PATHS = (absolute_path('locale'),)

# Extra installed apps
INSTALLED_APPS = INSTALLED_APPS + (
    'health',
    'azure_auth',
    'core',
    'georepo',
    'dashboard',
    'modules',
    'docs',
)

# Management commands that can be run through CommandExecution, each with the
# exact argument lists that it accepts. Keyword arguments are never accepted.
# Anything that is not listed here is refused by the celery task.
# Do not add commands that call sys.exit(), it is not handled by the task.
ALLOWED_EXECUTION_COMMANDS = {
    'supervisor': [
        ['status'],
        ['restart', 'celery-worker'],
        ['restart', 'celery-tile'],
        ['restart', 'celery-exporter'],
        ['restart', 'celery-validator'],
        ['restart', 'all'],
    ],
    'prune_static_versions': [[]],
    'check_view_queries': [[]],
}

EXPORT_FOLDER_OUTPUT = os.path.join(
    MEDIA_ROOT,
    'export_data'
)

if not os.path.exists(EXPORT_FOLDER_OUTPUT):
    os.makedirs(EXPORT_FOLDER_OUTPUT)

# use custom filter to hide other sensitive informations
DEFAULT_EXCEPTION_REPORTER_FILTER = (
    'core.settings.filter.ExtendSafeExceptionReporterFilter'
)

# empty config will be not using azure
AZURE_AUTH = {}
USE_AZURE = False

USE_AZURE = os.environ.get('AZURE_B2C_CLIENT_ID', '') != ''
if USE_AZURE:
    LOGIN_URL = 'login'
    # redirect when user is not within Unicef group and
    # does not have GeoRepo account
    USER_NO_ACCESS_URL = ''
    LOGOUT_REDIRECT_URL = '/login/?logged_out=true'
    AZURE_AUTH = {
        'CLIENT_ID': os.environ.get('AZURE_B2C_CLIENT_ID'),
        'CLIENT_SECRET': os.environ.get('AZURE_B2C_CLIENT_SECRET'),
        'TENANT_NAME': os.environ.get('AZURE_B2C_TENANT_NAME'),
        'POLICY_NAME': os.environ.get('AZURE_B2C_POLICY_NAME'),
        'RENAME_ATTRIBUTES': [
            ('given_name', 'first_name'),
            ('family_name', 'last_name'),
            ('email', 'email')
        ],
        'SAVE_ID_TOKEN_CLAIMS': False,
        # request access token
        'SCOPES': [os.environ.get('AZURE_B2C_CLIENT_ID')],
        'PUBLIC_URLS': [
            'schema-swagger-ui',
            'dataset-allowed-api'
        ],
    }
    AUTHENTICATION_BACKENDS = [
        'azure_auth.backends.AzureAuthBackend'
    ] + AUTHENTICATION_BACKENDS
    REST_FRAMEWORK['DEFAULT_AUTHENTICATION_CLASSES'] = (
        REST_FRAMEWORK['DEFAULT_AUTHENTICATION_CLASSES'] +
        ['azure_auth.backends.JWTAccessTokenAuthentication']
    )
    # add azure templates
    TEMPLATES[0]['DIRS'] += [
        absolute_path('azure_auth', 'templates')
    ]
    # override logout url in swagger ui
    SWAGGER_SETTINGS['LOGIN_URL'] = '/azure-auth/login'
    SWAGGER_SETTINGS['LOGOUT_URL'] = '/azure-auth/logout'
    # Azure blob storage
    AZURE_STORAGE = os.environ.get('AZURE_STORAGE')
    AZURE_STORAGE_CONTAINER = os.environ.get('AZURE_STORAGE_CONTAINER')
    # django azure storage settings
    DEFAULT_FILE_STORAGE = 'storages.backends.azure_storage.AzureStorage'
    AZURE_CONNECTION_STRING = AZURE_STORAGE
    AZURE_CONTAINER = AZURE_STORAGE_CONTAINER
    # 100MB
    AZURE_BLOB_MAX_MEMORY_SIZE = 100*1024*1024
    AZURE_OVERWRITE_FILES = False
    AZURE_LOCATION = 'media'
    # set temp directory to azure disk
    FILE_UPLOAD_TEMP_DIR = os.getenv('AZURE_TEMP_DIRECTORY',
                                     '/home/web/media/tmp')
    if not os.path.exists(FILE_UPLOAD_TEMP_DIR):
        os.makedirs(FILE_UPLOAD_TEMP_DIR)

CODE_COMMIT_HASH = code_commit_release_version()
EXPORT_DATA_EXPIRY_IN_HOURS = int(os.environ.get(
    'EXPORT_DATA_EXPIRY_IN_HOURS', '48'
))

# LOGS Directory
LOGS_DIRECTORY = os.environ.get(
    'LOGS_DIRECTORY', '/home/web/logs'
)

# Flower basic auth credentials
FLOWER_USER = os.environ.get('FLOWER_USER', '')
FLOWER_PASSWORD = os.environ.get('FLOWER_PASSWORD', '')
