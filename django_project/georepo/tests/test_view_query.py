from io import StringIO

from django.core.management import call_command
from django.db import DatabaseError, connection
from django.test import TestCase

from core.models import CommandExecution
from core.tasks import execute_django_command
from dashboard.models.entities_user_config import EntitiesUserConfig
from dashboard.serializers.view import DatasetViewDetailSerializer
from dashboard.tools.entity_query import generate_entity_query
from georepo.models import DatasetView
from georepo.tests.model_factories import (
    DatasetF, DatasetViewF, EntityNameF, GeographicalEntityF, UserF
)
from georepo.utils.dataset_view import (
    check_view_exists,
    create_sql_view,
    generate_default_view_adm0_all_versions,
    generate_default_view_adm0_latest,
    generate_default_view_dataset_all_versions,
    generate_default_view_dataset_latest
)
from georepo.utils.view_query import (
    InvalidViewQuery,
    count_view_query,
    read_only_cursor,
    remove_dataset_filter,
    secure_view_query
)

ENTITY = 'georepo_geographicalentity'

REJECTED = [
    '', ';', 'not a query',
    # other statements
    f'DROP TABLE {ENTITY}',
    f'DELETE FROM {ENTITY}',
    f"UPDATE {ENTITY} SET label='x'",
    f'SELECT * FROM {ENTITY}; DROP TABLE {ENTITY}',
    f'SELECT * FROM {ENTITY}; SELECT * FROM {ENTITY}',
    f'WITH x AS (DELETE FROM {ENTITY} RETURNING *) SELECT * FROM x',
    f'SELECT * INTO new_table FROM {ENTITY}',
    f'SELECT * FROM {ENTITY} FOR UPDATE',
    f"COPY {ENTITY} TO '/tmp/x'",
    # other tables
    'SELECT * FROM auth_user',
    'TABLE auth_user',
    'SELECT * FROM public.auth_user',
    f'SELECT * FROM other.{ENTITY}',
    f'SELECT * FROM ONLY {ENTITY}',
    f'SELECT id FROM {ENTITY} UNION SELECT id FROM auth_user',
    f'SELECT * FROM {ENTITY} WHERE id IN (SELECT id FROM auth_user)',
    f'SELECT (SELECT password FROM auth_user LIMIT 1) FROM {ENTITY}',
    f'SELECT * FROM {ENTITY} g JOIN auth_user u ON u.id=g.id',
    f'SELECT * FROM {ENTITY}, auth_user',
    f'SELECT * FROM {ENTITY}, LATERAL (SELECT * FROM auth_user) u',
    'SELECT * FROM (SELECT * FROM auth_user) u',
    'SELECT * FROM/**/auth_user',
    # the name of a CTE does not hide a table outside of its scope
    'WITH auth_user AS (SELECT * FROM auth_user) SELECT * FROM auth_user',
    'SELECT * FROM auth_user WHERE EXISTS '
    '(WITH auth_user AS (SELECT 1) SELECT * FROM auth_user)',
    f'WITH {ENTITY} AS (SELECT 1) SELECT * FROM {ENTITY}',
    # functions
    "SELECT pg_read_file('/etc/passwd')",
    f"SELECT pg_catalog.pg_read_file('/etc/passwd') FROM {ENTITY}",
    "SELECT * FROM pg_ls_dir('/')",
    "SELECT * FROM ROWS FROM (pg_ls_dir('/'))",
    f'SELECT * FROM {ENTITY} WHERE pg_sleep(10) IS NULL',
    f"SELECT set_config('x.y', '1', false) FROM {ENTITY}",
    f"SELECT query_to_xml('select 1', true, true, '') FROM {ENTITY}",
    f"SELECT * FROM {ENTITY} WHERE dblink('', '') IS NULL",
    'SELECT * FROM generate_series(1, 1000000000)',
    f'SELECT current_user FROM {ENTITY}',
    # parameters
    f'SELECT * FROM {ENTITY} WHERE id=%s',
    f'SELECT * FROM {ENTITY} WHERE id=$1',
]

ACCEPTED = [
    'select * from geographicalentity;',
    f'SELECT * FROM {ENTITY}',
    f"SELECT * FROM {ENTITY} WHERE label='a' OR 1=1",
    f"SELECT * FROM {ENTITY} WHERE (label='a' OR level=0) AND is_latest",
    f"SELECT * FROM {ENTITY} WHERE label ILIKE '%a;b%' AND level IN (0, 1)",
    f"SELECT * FROM {ENTITY} gg WHERE gg.start_date >= '2020-01-01'::date",
    f'SELECT gg.* FROM {ENTITY} gg LEFT JOIN {ENTITY} p '
    'ON p.id = gg.parent_id WHERE p.id IS NULL OR p.level = 0',
    f'SELECT gg.* FROM {ENTITY} p RIGHT JOIN {ENTITY} gg '
    'ON p.id = gg.parent_id',
    f'SELECT gg.* FROM {ENTITY} gg JOIN georepo_entityname n '
    "ON n.geographical_entity_id = gg.id WHERE lower(n.name) = 'a' "
    'GROUP BY gg.id',
    'select geographicalentity.* from geographicalentity join entityname '
    'on entityname.geographical_entity_id=geographicalentity.id',
    f'SELECT * FROM {ENTITY} WHERE id IN '
    '(SELECT geographical_entity_id FROM georepo_entityname)',
    f'SELECT id FROM {ENTITY} WHERE level=0 '
    f'UNION SELECT id FROM {ENTITY} WHERE level=1',
    f'WITH x AS (SELECT * FROM {ENTITY}) SELECT * FROM x WHERE level=0',
    f'SELECT * FROM {ENTITY} WHERE st_area(geometry) >= 0 '
    'ORDER BY label LIMIT 5',
]


class TestViewQuery(TestCase):

    def setUp(self):
        self.dataset = DatasetF.create()
        self.other_dataset = DatasetF.create()
        self.entity = self.create_entity(self.dataset)
        self.other_entity = self.create_entity(self.other_dataset)

    def create_entity(self, dataset):
        entity = GeographicalEntityF.create(
            dataset=dataset, label='a', level=0, is_latest=True,
            is_approved=True, unique_code=f'C{dataset.id}'
        )
        EntityNameF.create(geographical_entity=entity, name='a')
        return entity

    def fetch_ids(self, query):
        with connection.cursor() as cursor:
            cursor.execute(
                f'SELECT id FROM ({query}) AS q')
            return {row[0] for row in cursor.fetchall()}

    def test_rejected(self):
        for query in REJECTED:
            with self.subTest(query), self.assertRaises(InvalidViewQuery):
                secure_view_query(query, self.dataset.id)

    def test_accepted_only_returns_the_dataset(self):
        for query in ACCEPTED:
            with self.subTest(query):
                secured = secure_view_query(query, self.dataset.id)
                self.assertLessEqual(
                    self.fetch_ids(secured), {self.entity.id}, secured)

    def test_filter_cannot_be_avoided(self):
        name = 'SELECT geographical_entity_id AS id FROM georepo_entityname'
        for query in [
            f'SELECT id FROM {ENTITY} WHERE 1=1 OR 1=1',
            f'SELECT id FROM {ENTITY} -- dataset_id',
            f'SELECT id, 1 AS dataset_id FROM {ENTITY}',
            f'SELECT id FROM {ENTITY} '
            f'WHERE dataset_id={self.dataset.id} OR 1=1',
            f'SELECT b.id FROM {ENTITY} a, {ENTITY} b',
            f'SELECT b.id FROM {ENTITY} a FULL JOIN {ENTITY} b '
            'ON a.id = b.id',
            f'SELECT id FROM {ENTITY} UNION ALL SELECT id FROM {ENTITY}',
            name
        ]:
            with self.subTest(query):
                secured = secure_view_query(query, self.dataset.id)
                self.assertEqual(self.fetch_ids(secured), {self.entity.id})

    def test_filter_of_another_dataset(self):
        query = secure_view_query(
            f'SELECT * FROM {ENTITY}', self.other_dataset.id)
        secured = secure_view_query(query, self.dataset.id)
        self.assertEqual(self.fetch_ids(secured), set())

    def test_outer_join_keeps_rows(self):
        # the entity has no parent
        secured = secure_view_query(ACCEPTED[6], self.dataset.id)
        self.assertEqual(self.fetch_ids(secured), {self.entity.id})

    def test_save_and_open_is_stable(self):
        for query in ACCEPTED:
            with self.subTest(query):
                secured = secure_view_query(query, self.dataset.id)
                self.assertEqual(
                    secure_view_query(secured, self.dataset.id), secured)
                shown = remove_dataset_filter(secured, self.dataset.id)
                self.assertNotIn('dataset_id', shown)
                self.assertEqual(
                    secure_view_query(shown, self.dataset.id), secured)
                self.assertEqual(
                    remove_dataset_filter(secured, self.dataset.id), shown)

    def test_default_views(self):
        for generate in [
            generate_default_view_dataset_latest,
            generate_default_view_dataset_all_versions,
            generate_default_view_adm0_latest,
            generate_default_view_adm0_all_versions
        ]:
            with self.subTest(generate.__name__):
                views = generate(self.dataset)
                self.assertEqual(len(views), 1)
                view = views[0]
                self.assertTrue(check_view_exists(str(view.uuid), False))
                self.assertEqual(
                    self.fetch_ids(f'SELECT id FROM "{view.uuid}"'),
                    {self.entity.id})
                data = DatasetViewDetailSerializer(
                    view, context={'user': UserF.create()}).data
                self.assertEqual(data['total'], 1)
                self.assertNotIn('dataset_id', data['query_string'])

    def test_create_joined_view(self):
        query = (
            f'SELECT * FROM {ENTITY} gg JOIN georepo_entityname n '
            'ON n.geographical_entity_id = gg.id'
        )
        for is_static in [True, False]:
            view = DatasetViewF.create(
                dataset=self.dataset, is_static=is_static,
                query_string=query)
            self.assertEqual(create_sql_view(view), view.uuid)
            self.assertEqual(
                self.fetch_ids(f'SELECT id FROM "{view.uuid}"'),
                {self.entity.id})

    def test_stored_query_is_checked(self):
        query = 'SELECT id FROM auth_user'
        view = DatasetViewF.create(
            dataset=self.dataset, is_static=False, query_string=query)
        self.assertFalse(create_sql_view(view))
        data = DatasetViewDetailSerializer(
            view, context={'user': UserF.create()}).data
        self.assertEqual(data['total'], 0)
        config = EntitiesUserConfig(
            dataset=self.dataset, query_string=query)
        sql, values = generate_entity_query(self.dataset, config)
        self.assertNotIn('FROM auth_user', sql)
        with connection.cursor() as cursor:
            cursor.execute(sql, values)
            self.assertEqual(cursor.fetchall(), [])

    def test_custom_query_with_percent(self):
        config = EntitiesUserConfig(
            dataset=self.dataset,
            query_string=f"SELECT * FROM {ENTITY} WHERE label LIKE 'a%'")
        sql, values = generate_entity_query(self.dataset, config)
        with connection.cursor() as cursor:
            cursor.execute(sql, values)
            self.assertEqual(
                [row[0] for row in cursor.fetchall()], [self.entity.id])

    def test_count_is_read_only(self):
        self.assertEqual(
            count_view_query(f'SELECT * FROM {ENTITY}', self.dataset.id), 1)
        with self.assertRaises(DatabaseError):
            with read_only_cursor() as cursor:
                cursor.execute(f'DELETE FROM {ENTITY}')
        with read_only_cursor() as cursor:
            cursor.execute('SHOW statement_timeout')
            self.assertEqual(cursor.fetchone()[0], '30s')
        # the surrounding transaction can still write
        self.create_entity(self.dataset)
        with connection.cursor() as cursor:
            cursor.execute('SHOW statement_timeout')
            self.assertNotEqual(cursor.fetchone()[0], '30s')

    def test_check_view_queries(self):
        DatasetView.objects.all().delete()
        DatasetViewF.create(
            dataset=self.dataset, query_string=f'SELECT * FROM {ENTITY}')
        view = DatasetViewF.create(
            dataset=self.dataset, query_string='SELECT * FROM auth_user')
        output = StringIO()
        call_command('check_view_queries', stdout=output)
        self.assertIn(f'View {view.id} ', output.getvalue())
        self.assertIn('1 of 2 view queries rejected', output.getvalue())

    def test_check_view_queries_from_command_execution(self):
        DatasetView.objects.all().delete()
        DatasetViewF.create(
            dataset=self.dataset, query_string='SELECT * FROM auth_user')
        execution = CommandExecution.objects.create(
            command_name='check_view_queries')
        execute_django_command.apply(args=[execution.id])
        execution.refresh_from_db()
        self.assertEqual(execution.status, 'success', execution.error_message)
        self.assertIn('1 of 1 view queries rejected', execution.stdout)
