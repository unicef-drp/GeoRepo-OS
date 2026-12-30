import mock
import os
import json
import toml
from collections import OrderedDict
from django.db import connection
from django.test import TestCase
from django.contrib.gis.geos import GEOSGeometry
from georepo.utils import absolute_path
from georepo.models import (
    DatasetTilingConfig,
    AdminLevelTilingConfig,
    EntitySimplified,
    IdType,
    DatasetView,
    DatasetViewResource
)
from georepo.tests.model_factories import (
    EntityTypeF,
    DatasetF,
    GeographicalEntityF,
    EntityIdF,
    EntityNameF,
    ModuleF
)
from georepo.api_views.tile import TileAPIView
from georepo.utils.vector_tile import (
    create_view_configuration_files,
    generate_view_vector_tiles,
    dataset_view_sql_query,
    set_pending_tile_cache_keys
)
from georepo.utils.dataset_view import (
    generate_default_view_dataset_latest
)
from georepo.utils.dataset_view import (
    init_view_privacy_level
)


SPECIAL_LABELS = [
    "O'Brien",
    'double "quote"',
    'back\\slash',
    '100%s',
    '{bbox_param} {x}',
    '${DATABASE_PASSWORD}',
    '!BBOX! !ZOOM!',
    'emoji \U0001F30D',
    'x" , (SELECT 1) as "y',
    "x' OR '1'='1",
]


class DummyResult:
    def __init__(self):
        self.returncode = 0


def mock_subprocess_run(self, *args, **kwargs):
    return DummyResult()


def mock_shutil_move(src, dst):
    return 'OK'


def mock_generate_geojson(dataset):
    return True


def mock_os_path_exists(path):
    return False


def mocked_cache_get(self, *args, **kwargs):
    return OrderedDict()


def mocked_cache_op(self, *args, **kwargs):
    pass


@mock.patch('django.core.cache.cache.get',
            mock.Mock(side_effect=mocked_cache_get))
@mock.patch('django.core.cache.cache.set',
            mock.Mock(side_effect=mocked_cache_op))
@mock.patch('django.core.cache.cache.delete',
            mock.Mock(side_effect=mocked_cache_op))
class TestVectorTile(TestCase):

    def setUp(self) -> None:
        self.pCode, _ = IdType.objects.get_or_create(name='PCode')
        self.gid, _ = IdType.objects.get_or_create(name='GID')
        self.entity_type = EntityTypeF.create(label='Country')
        self.module = ModuleF.create(
            name='Admin Boundaries'
        )
        self.dataset = DatasetF.create(module=self.module)
        self.view_latest = generate_default_view_dataset_latest(
            self.dataset)[0]
        geojson_0_path = absolute_path(
            'georepo', 'tests',
            'geojson_dataset', 'level_0.geojson')
        with open(geojson_0_path) as geojson:
            data = json.load(geojson)
            geom_str = json.dumps(data['features'][0]['geometry'])
            self.entity_1 = GeographicalEntityF.create(
                revision_number=1,
                level=0,
                dataset=self.dataset,
                geometry=GEOSGeometry(geom_str),
                internal_code='PAK',
                is_approved=True,
                is_latest=True,
                privacy_level=2
            )
            EntityIdF.create(
                code=self.pCode,
                geographical_entity=self.entity_1,
                default=True,
                value=self.entity_1.internal_code
            )
            EntityIdF.create(
                code=self.gid,
                geographical_entity=self.entity_1,
                default=False,
                value=self.entity_1.id
            )
        init_view_privacy_level(self.view_latest)
        self.dataset_tconfig_1 = DatasetTilingConfig.objects.create(
            dataset=self.dataset,
            zoom_level=4
        )
        AdminLevelTilingConfig.objects.create(
            dataset_tiling_config=self.dataset_tconfig_1,
            level=self.entity_1.level
        )

    def test_dataset_view_sql_query(self):
        sql = dataset_view_sql_query(
            self.view_latest,
            0,
            4,
            1
        )
        self.assertIn(
            'ST_AsMVTGeom(GeomTransformMercator('
            'ges.simplified_geometry), !BBOX!)',
            sql
        )
        self.assertIn(f'AND gg.dataset_id={self.dataset.id}', sql)
        sql = dataset_view_sql_query(
            self.view_latest,
            0,
            4,
            0.5,
            1
        )
        self.assertIn(
            'SELECT ST_AsMVTGeom(GeomTransformMercator('
            'ges.simplified_geometry), !BBOX!)',
            sql
        )
        self.assertIn(f'AND gg.dataset_id={self.dataset.id}', sql)

    def test_create_configuration_files(self):
        view_resource = DatasetViewResource.objects.get(
            dataset_view=self.view_latest,
            privacy_level=4
        )
        out_file_path = os.path.join(
            '/',
            'opt',
            'tegola_config',
            f'view-resource-{view_resource.id}-'
            f'{self.dataset_tconfig_1.zoom_level}.toml'
        )
        with mock.patch(
            'georepo.utils.vector_tile.open',
            mock.mock_open()
        ) as mocked_file:
            out_f_paths = create_view_configuration_files(view_resource)
            mocked_file.assert_called_once_with(out_file_path, 'w')
            self.assertEqual(len(out_f_paths), 1)
            self.assertEqual(out_file_path, out_f_paths[0]['config_file'])
            self.assertEqual(
                self.dataset_tconfig_1.zoom_level,
                out_f_paths[0]['zoom'])

    @mock.patch(
        'os.path.exists',
        mock.Mock(side_effect=mock_os_path_exists))
    @mock.patch(
        'shutil.copytree',
        mock.Mock(side_effect=mock_shutil_move))
    def test_generate_vector_tiles(self):
        # only privacy level 2 will be generated
        view_resource = DatasetViewResource.objects.get(
            dataset_view=self.view_latest,
            privacy_level=4
        )
        with mock.patch('subprocess.run') as mo_subprocess, \
            mock.patch(
                'georepo.utils.vector_tile.open',
                mock.mock_open()) as mocked_file:
            mo_subprocess.side_effect = mock_subprocess_run
            generate_view_vector_tiles(view_resource)
            mocked_file.assert_not_called()
            mo_subprocess.assert_not_called()
        view_resource = DatasetViewResource.objects.get(
            dataset_view=self.view_latest,
            privacy_level=3
        )
        with mock.patch('subprocess.run') as mo_subprocess, \
            mock.patch(
                'georepo.utils.vector_tile.open',
                mock.mock_open()) as mocked_file:
            mo_subprocess.side_effect = mock_subprocess_run
            generate_view_vector_tiles(view_resource)
            mocked_file.assert_not_called()
            mo_subprocess.assert_not_called()
        view_resource = DatasetViewResource.objects.get(
            dataset_view=self.view_latest,
            privacy_level=2
        )
        out_file_path = os.path.join(
            '/',
            'opt',
            'tegola_config',
            f'view-resource-{view_resource.id}-'
            f'{self.dataset_tconfig_1.zoom_level}.toml'
        )
        with mock.patch('subprocess.run') as mo_subprocess, \
            mock.patch(
                'georepo.utils.vector_tile.open',
                mock.mock_open()) as mocked_file:
            mo_subprocess.side_effect = mock_subprocess_run
            generate_view_vector_tiles(view_resource)
            mocked_file.assert_called_once_with(out_file_path, 'w')
            mo_subprocess.assert_called_once()
        updated_res = DatasetViewResource.objects.get(id=view_resource.id)
        self.assertEqual(updated_res.status,
                         DatasetView.DatasetViewStatus.DONE)
        self.assertEqual(updated_res.vector_tiles_progress, 100)
        view_resource = DatasetViewResource.objects.get(
            dataset_view=self.view_latest,
            privacy_level=1
        )
        with mock.patch('subprocess.run') as mo_subprocess, \
            mock.patch(
                'georepo.utils.vector_tile.open',
                mock.mock_open()) as mocked_file:
            mo_subprocess.side_effect = mock_subprocess_run
            generate_view_vector_tiles(view_resource)
            mocked_file.assert_not_called()
            mo_subprocess.assert_not_called()

    def _add_name(self, label, idx=0, name='Test name'):
        return EntityNameF.create(
            geographical_entity=self.entity_1,
            name=name,
            label=label,
            idx=idx
        )

    def _add_simplified(self):
        EntitySimplified.objects.create(
            geographical_entity=self.entity_1,
            simplify_tolerance=1,
            simplified_geometry=self.entity_1.geometry
        )

    def _run_sql(self):
        """Run the generated query and return the only row as a dict."""
        sql = dataset_view_sql_query(
            self.view_latest, 0, 4, 1,
            bbox_param='TileBBox(0, 0, 0, 3857)',
            intersects_param='TileBBox(0, 0, 0, 4326)'
        )
        with connection.cursor() as cursor:
            cursor.execute(sql)
            columns = [col[0] for col in cursor.description]
            rows = cursor.fetchall()
        self.assertEqual(len(rows), 1)
        return dict(zip(columns, rows[0]))

    def test_sql_query_special_labels(self):
        self._add_simplified()
        for idx, label in enumerate(SPECIAL_LABELS):
            self._add_name(label, idx, f'name {idx}')
        row = self._run_sql()
        for idx, label in enumerate(SPECIAL_LABELS):
            with self.subTest(label=label):
                self.assertEqual(row[label], f'name {idx}')
        self.assertNotIn('y', row)

    def test_sql_query_special_id_type(self):
        self._add_simplified()
        id_type = IdType.objects.create(name='a" , 1 as "b\'${X}')
        EntityIdF.create(
            code=id_type,
            geographical_entity=self.entity_1,
            default=False,
            value='id value'
        )
        row = self._run_sql()
        self.assertEqual(row[id_type.name], 'id value')
        self.assertNotIn('b', row)

    def test_sql_query_ordinary_labels(self):
        labels = ['Alt Name (EN)', 'name_1-a.b', 'Nom français']
        for idx, label in enumerate(labels):
            self._add_name(label, idx)
        self._add_name('', len(labels))
        sql = dataset_view_sql_query(self.view_latest, 0, 4, 1)
        for idx, label in enumerate(labels):
            join_name = f'name_{idx + 1}_0'
            self.assertIn(f'{join_name}.name as "{label}"', sql)
            self.assertIn(f"{join_name}.label='{label}'", sql)
        self.assertIn('name_4.name as "name_1"', sql)
        self.assertIn("(name_4.label='' OR name_4.label IS NULL)", sql)
        self.assertIn('.value as "PCode"', sql)
        self.assertNotIn('U&', sql)

    def test_live_tile_special_labels(self):
        self._add_simplified()
        AdminLevelTilingConfig.objects.update(simplify_tolerance=1)
        for idx, label in enumerate(SPECIAL_LABELS):
            self._add_name(label, idx)
        view_resource = DatasetViewResource.objects.get(
            dataset_view=self.view_latest,
            privacy_level=2
        )
        with mock.patch(
            'georepo.utils.vector_tile.cache'
        ) as mocked_cache:
            set_pending_tile_cache_keys(view_resource)
        sqls = mocked_cache.set.call_args[0][1]
        tile = bytes(TileAPIView().do_run_query(0, 0, 0, sqls))
        for label in SPECIAL_LABELS:
            with self.subTest(label=label):
                self.assertIn(label.encode(), tile)

    def test_configuration_file_special_labels(self):
        for idx, label in enumerate(SPECIAL_LABELS):
            self._add_name(label, idx)
        view_resource = DatasetViewResource.objects.get(
            dataset_view=self.view_latest,
            privacy_level=4
        )
        with mock.patch(
            'georepo.utils.vector_tile.open',
            mock.mock_open()
        ) as mocked_file:
            create_view_configuration_files(view_resource)
        content = mocked_file().write.call_args[0][0]
        layer = toml.loads(content)['providers'][0]['layers'][0]
        self.assertNotIn('${', layer['sql'])
        self.assertNotIn('!ZOOM!', layer['sql'])
        # escapes are still the same after reading the file
        self.assertIn("U&'O\\0027Brien'", layer['sql'])
