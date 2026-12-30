import re
import os
import shutil
import datetime
import logging
import zipfile
from typing import Union
from django.db import connection
import xml.etree.ElementTree as ET
from rest_framework.reverse import reverse
from django.contrib.sites.models import Site
from django.db.models.expressions import RawSQL
from django.db.models.functions import Concat
from django.db.models import (
    FilteredRelation,
    Q,
    F,
    Max,
    Exists,
    OuterRef,
    Value as V,
    CharField
)
from django.contrib.gis.db.models.functions import AsGeoJSON
from core.models.preferences import SitePreferences
from django.conf import settings
from django.utils import timezone
from georepo.models import (
    EntityId, EntityName, GeographicalEntity,
    DatasetView, Dataset
)
from georepo.utils.custom_geo_functions import ForcePolygonCCW
from core.settings.utils import absolute_path
from georepo.serializers.entity import ExportGeojsonSerializer
from georepo.utils.azure_blob_storage import (
    StorageContainerClient,
    DirectoryClient
)
from georepo.utils.permission import (
    get_view_permission_privacy_level
)
from georepo.utils.entity_query import validate_datetime
from georepo.models.base_task_request import (
    PROCESSING,
    DONE,
    ERROR
)
from georepo.models.export_request import (
    ExportRequestBase,
    ExportRequest,
    DatasetExportRequest,
    ExportRequestStatusText,
    GEOJSON_EXPORT_TYPE
)
from georepo.utils.tile_configs import (
    get_view_tiling_configs,
    get_admin_level_tiling_config,
    get_dataset_tiling_configs
)


logger = logging.getLogger(__name__)


PROPERTY_INT_VALUES = ['admin_level']
PROPERTY_BOOL_VALUES = ['is_latest']
METADATA_TEMPLATE_PATH = absolute_path(
    'georepo', 'utils', 'metadata_template.xml'
)
EXCLUDED_FILTER_KEYS = [
    'updated_at', 'points'
]


def get_property_type(property: str):
    for val in PROPERTY_BOOL_VALUES:
        if val in property:
            return 'bool'
    for val in PROPERTY_INT_VALUES:
        if val in property:
            return 'int'
    return 'str'


def get_dataset_exported_file_name(level: int,
                                   adm0: GeographicalEntity = None):
    exported_name = f'all_adm{level}'
    if adm0:
        exported_name = f'{adm0.unique_code}_adm{level}'
    return exported_name


def has_array_filter(filters, filter_key):
    return filter_key in filters and len(filters[filter_key]) > 0


class ResourceExporterBase(object):
    """Base class to export Dataset or DatasetView."""

    def __init__(self, request: ExportRequestBase,
                 is_temp: bool = False,
                 ref = None) -> None:
        self.request = request
        self.is_temp = is_temp
        self.format = self.request.format if not is_temp else 'geojson'
        self.dataset = (
            request.dataset if isinstance(request, DatasetExportRequest) else
            request.dataset_view.dataset
        )
        self.dataset_view = (
            request.dataset_view if
            isinstance(request, ExportRequest) else
            None
        )
        self.total_progress = 0
        self.progress_count = 0
        self.generated_files = []
        self.levels = []
        self.privacy_level = get_view_permission_privacy_level(
            request.submitted_by, self.dataset,
            self.dataset_view
        )
        # self.view_resource = DatasetViewResource.objects.filter(
        #     dataset_view=self.dataset_view,
        #     privacy_level=self.privacy_level
        # ).get()
        self.tiling_configs = []
        self.has_custom_tiling_config = False
        self.exporter_ref = ref

    @property
    def data(self) -> Union[Dataset, DatasetView]:
        """Return Dataset or DatasetView."""
        return (
            self.request.dataset_view if
            isinstance(self.request, ExportRequest) else
            self.request.dataset
        )

    @property
    def data_type(self) -> str:
        return 'DatasetView' if self.dataset_view else 'Dataset'

    def find_bbox(self):
        raise NotImplementedError('find_bbox')

    def get_exported_file_name(self, level: int):
        exported_name = f'adm{level}'
        return exported_name

    def generate_queryset(self):
        entities = GeographicalEntity.objects.filter(
            dataset=self.dataset,
            is_approved=True,
            privacy_level__lte=self.privacy_level
        )
        # raw_sql to view to select id
        raw_sql = None
        if self.dataset_view:
            raw_sql = (
                # only the UUID of the view is inserted
                'SELECT id from "{}"'  # nosec B608
            ).format(str(self.dataset_view.uuid))
            entities = entities.filter(
                id__in=RawSQL(raw_sql, [])  # nosec B611
            )

        entities = entities.annotate(
            ucode_filter=Concat('unique_code', V('_V'), 'unique_code_version',
                                output_field=CharField())
        )
        # do other filters
        if has_array_filter(self.request.filters, 'country'):
            entities = entities.filter(
                Q(ancestor__label__in=self.request.filters['country']) |
                (
                    Q(ancestor__isnull=True) &
                    Q(label__in=self.request.filters['country'])
                )
            )
        if has_array_filter(self.request.filters, 'privacy_level'):
            entities = entities.filter(
                privacy_level__in=self.request.filters['privacy_level']
            )
        if has_array_filter(self.request.filters, 'level'):
            entities = entities.filter(
                level__in=self.request.filters['level']
            )
        if has_array_filter(self.request.filters, 'admin_level_name'):
            entities = entities.filter(
                admin_level_name__in=self.request.filters['admin_level_name']
            )
        if has_array_filter(self.request.filters, 'type'):
            entities = entities.filter(
                type__label__in=self.request.filters['type']
            )
        if has_array_filter(self.request.filters, 'revision'):
            entities = entities.filter(
                revision_number__in=self.request.filters['revision']
            )
        if has_array_filter(self.request.filters, 'source'):
            entities = entities.filter(
                source__in=self.request.filters['source']
            )
        if 'valid_from' in self.request.filters:
            valid_from = validate_datetime(self.request.filters['valid_from'])
            if valid_from:
                entities = entities.filter(
                    start_date__lte=valid_from
                )
                entities = entities.filter(
                    Q(end_date__isnull=True) | Q(end_date__gte=valid_from)
                )
        if has_array_filter(self.request.filters, 'name'):
            entity_name_qs = EntityName.objects.filter(
                geographical_entity=OuterRef('pk'),
                name__in=self.request.filters['name']
            )
            entities = entities.filter(Exists(entity_name_qs))
        if has_array_filter(self.request.filters, 'ucode'):
            entities = entities.filter(
                ucode_filter__in=self.request.filters['ucode']
            )
        if (
            'search_text' in self.request.filters and
            len(self.request.filters['search_text']) > 0
        ):
            entity_id_qs = EntityId.objects.filter(
                geographical_entity=OuterRef('pk'),
                value__icontains=self.request.filters['search_text']
            )
            entity_name_qs = EntityName.objects.filter(
                geographical_entity=OuterRef('pk'),
                name__icontains=self.request.filters['search_text']
            )
            entities = entities.filter(
                Q(label__icontains=self.request.filters['search_text']) |
                Q(
                    unique_code__icontains=self.request.filters['search_text']
                ) |
                Q(
                    concept_ucode__icontains=(
                        self.request.filters['search_text']
                    )
                ) |
                Q(
                    internal_code__icontains=(
                        self.request.filters['search_text']
                    )
                ) |
                Q(
                    source__icontains=self.request.filters['search_text']
                ) |
                Q(
                    admin_level_name__icontains=(
                        self.request.filters['search_text']
                    )
                ) |
                Q(
                    ancestor__label__icontains=(
                        self.request.filters['search_text']
                    )
                ) |
                Q(Exists(entity_id_qs)) |
                Q(Exists(entity_name_qs))
            )
        return entities

    def init_exporter(self):
        self.total_progress = 0
        self.progress_count = 0
        self.generated_files = []
        self.levels = []
        self.tiling_configs = []
        self.has_custom_tiling_config = False
        if self.request.is_simplified_entities:
            if self.dataset_view:
                self.tiling_configs, self.has_custom_tiling_config = (
                    get_view_tiling_configs(
                        self.dataset_view,
                        self.request.simplification_zoom_level
                    )
                )
            else:
                self.tiling_configs, self.has_custom_tiling_config = (
                    get_dataset_tiling_configs(
                        self.dataset, self.request.simplification_zoom_level
                    )
                )
        # check if view at privacy level has data
        entities = self.generate_queryset()
        # count levels
        entity_levels = entities.order_by('level').values_list(
            'level',
            flat=True
        ).distinct()
        for admin_level in entity_levels:
            if self.request.is_simplified_entities:
                # check if this admin level is included in tiling config
                is_included, _ = get_admin_level_tiling_config(
                    admin_level,
                    self.tiling_configs,
                    self.request.simplification_zoom_level
                )
                if is_included:
                    self.levels.append(admin_level)
            else:
                self.levels.append(admin_level)
        self.total_progress = len(self.levels) + 3
        if self.request.format != GEOJSON_EXPORT_TYPE:
            self.total_progress += len(self.levels) + 1
        # update the request status
        self.request.status = PROCESSING
        self.request.started_at = timezone.now()
        self.request.finished_at = None
        self.request.progress = 0
        self.request.errors = None
        self.request.status_text = str(ExportRequestStatusText.RUNNING)
        self.request.save(update_fields=[
            'status', 'status_text', 'started_at',
            'finished_at', 'progress', 'errors'
        ])
        self.update_progress()

    def get_simplification_condition_qs(self, admin_level):
        _, tolerance = get_admin_level_tiling_config(
            admin_level,
            self.tiling_configs,
            self.request.simplification_zoom_level
        )
        if self.has_custom_tiling_config:
            return (
                Q(entitysimplified__simplify_tolerance=tolerance) &
                Q(entitysimplified__dataset_view=self.dataset_view)
            )
        return (
            Q(entitysimplified__simplify_tolerance=tolerance) &
            Q(entitysimplified__dataset_view__isnull=True)
        )

    def get_serializer(self):
        if self.exporter_ref:
            # use custom serializer from the reference exporter
            # e.g. different attribute for shapefile exporter
            return self.exporter_ref.get_serializer()
        return ExportGeojsonSerializer

    def get_extracted_on(self):
        return (
            self.request.submitted_on if self.request.submitted_on else
            datetime.datetime.now()
        )

    def write_entities(self, entities, context,
                       exported_name, tmp_output_dir,
                       tmp_metadata_file) -> str:
        raise NotImplementedError

    def get_base_output_dir(self) -> str:
        if self.exporter_ref:
            return self.exporter_ref.get_base_output_dir()
        return settings.EXPORT_FOLDER_OUTPUT

    def get_tmp_output_dir(self) -> str:
        tmp_output_dir = os.path.join(
            self.get_base_output_dir(),
            f'temp_{str(self.request.uuid)}'
        )
        if not os.path.exists(tmp_output_dir):
            os.makedirs(tmp_output_dir)
        return tmp_output_dir

    def update_progress(self, inc_progress = 1):
        if self.is_temp:
            if self.exporter_ref:
                self.exporter_ref.update_progress()
            return
        self.progress_count += inc_progress
        self.request.progress = (
            (self.progress_count * 100) / self.total_progress
        ) if self.total_progress > 0 else 0
        self.request.save(update_fields=['progress'])

    def update_progress_text(self, status_text):
        if self.is_temp:
            return
        self.request.status_text = str(status_text)
        self.request.save(update_fields=['status_text'])

    def run(self):
        logger.info(
            f'Exporting {self.format} from {self.data_type} {self.data.name} '
        )
        tmp_output_dir = self.get_tmp_output_dir()
        # export for each admin level
        for level in self.levels:
            logger.info(
                f'Exporting {self.format} of level {level} from '
                f'{self.data.name} - {self.privacy_level} '
                f'({self.request.progress} %)'
            )
            self.do_export(level, tmp_output_dir)
            self.update_progress()
        # export readme
        if not self.is_temp:
            self.export_readme(tmp_output_dir)
            self.do_export_post_process()
        logger.info(
            f'Exporting {self.format} is finished '
            f'from {self.data.name} '
        )
        logger.info(self.generated_files)

    def do_export(self, level: int,
                  tmp_output_dir: str):
        exported_name = self.get_exported_file_name(level)
        entities = self.generate_queryset()
        entities, max_level, ids, names = self.get_dataset_entity_query(
            entities,
            level
        )
        if entities.count() == 0:
            return None
        context = {
            'max_level': max_level,
            'ids': ids,
            'names': names
        }
        # export metadata file
        tmp_metadata_file = self.export_metadata_level(level, tmp_output_dir)
        exported_file_path = self.write_entities(
            entities,
            context,
            exported_name,
            tmp_output_dir,
            tmp_metadata_file
        )
        if exported_file_path and os.path.exists(exported_file_path):
            self.generated_files.append(exported_file_path)
        else:
            logger.error(f'Failed to generate {self.format} at level {level}')

    def get_dataset_entity_query(self, entities, level: int):
        # initial fields to select
        values = [
            'id', 'label', 'internal_code',
            'unique_code', 'unique_code_version',
            'uuid', 'uuid_revision',
            'type__label', 'level', 'start_date', 'end_date',
            'is_latest', 'admin_level_name'
        ]
        entities = entities.filter(
            level=level
        )
        geom_field = 'geometry'
        if self.request.is_simplified_entities:
            entities = entities.annotate(
                simplified=FilteredRelation(
                    'entitysimplified',
                    condition=self.get_simplification_condition_qs(level)
                )
            )
            entities = entities.exclude(
                simplified__simplified_geometry__isnull=True
            )
            geom_field = 'simplified__simplified_geometry'
        entities = entities.annotate(
            rhr_geom=AsGeoJSON(ForcePolygonCCW(F(geom_field)))
        )
        values.append('rhr_geom')
        # get max levels
        max_level = 0
        max_level_entity = entities.order_by(
                'level'
        ).last()
        if max_level_entity:
            max_level = max_level_entity.level
        related = ''
        for i in range(max_level):
            related = related + (
                '__parent' if i > 0 else 'parent'
            )
            # fetch parent's default code
            values.append(f'{related}__internal_code')
            values.append(f'{related}__unique_code')
            values.append(f'{related}__unique_code_version')
            values.append(f'{related}__level')
            values.append(f'{related}__type__label')
        # raw_sql to view to select id
        raw_sql = None
        if self.dataset_view:
            raw_sql = (
                # only the UUID of the view is inserted
                'SELECT id from "{}"'  # nosec B608
            ).format(str(self.dataset_view.uuid))
        # retrieve all ids in current dataset
        ids = EntityId.objects.filter(
            geographical_entity__dataset__id=self.dataset.id,
            geographical_entity__is_approved=True,
            geographical_entity__level=level
        )
        if raw_sql:
            ids = ids.filter(
                geographical_entity__id__in=RawSQL(raw_sql, [])  # nosec B611
            )
        ids = ids.order_by('code').values(
            'code__id', 'code__name', 'default'
        ).distinct('code__id')
        # conditional join to entity id for each id
        for id in ids:
            field_key = f"id_{id['code__id']}"
            annotations = {
                field_key: FilteredRelation(
                    'entity_ids',
                    condition=Q(entity_ids__code__id=id['code__id'])
                )
            }
            entities = entities.annotate(**annotations)
            values.append(f'{field_key}__value')
        names = EntityName.objects.filter(
            geographical_entity__dataset__id=self.dataset.id,
            geographical_entity__is_approved=True,
            geographical_entity__level=level
        )
        if raw_sql:
            names = names.filter(
                geographical_entity__id__in=RawSQL(raw_sql, [])  # nosec B611
            )
        # get max idx in the names
        names_max_idx = names.aggregate(
            Max('idx')
        )
        if names_max_idx['idx__max'] is not None:
            for name_idx in range(names_max_idx['idx__max'] + 1):
                field_key = f"name_{name_idx}"
                annotations = {
                    field_key: FilteredRelation(
                        'entity_names',
                        condition=Q(
                            entity_names__idx=name_idx
                        )
                    )
                }
                entities = entities.annotate(**annotations)
                values.append(f'{field_key}__name')
                values.append(f'{field_key}__language__code')
                values.append(f'{field_key}__label')
        entities = entities.values(*values)
        return entities, max_level, ids, names_max_idx

    def export_readme(self, tmp_output_dir: str):
        logger.info('Generating readme file')
        simplification_zoom_level = (
            str(self.request.simplification_zoom_level) if
            self.request.is_simplified_entities else '-'
        )
        lines = [
            'Readme',
            f'Dataset: {self.dataset.label}',
            f'Description: {self.dataset.description}',
            f"Extracted on {self.get_extracted_on().strftime('%d-%m-%Y')}"
        ]

        if self.dataset_view:
            lines = lines + [
                '',
                f'View: {self.dataset_view.name}',
                f'View Description: {self.dataset_view.description}',
                f'View UUID: {self.dataset_view.uuid}',
                f'View Query: {self.dataset_view.query_string}',
            ]

        lines = lines + [
            '',
            f'Is Simplified Entities: {self.request.is_simplified_entities}',
            f'Simplification Zoom Level: {simplification_zoom_level}',
        ]

        if self.request.filters:
            lines.append('Filters:')
            for key, value in self.request.filters.items():
                if key not in EXCLUDED_FILTER_KEYS and value:
                    lines.append(f'{key}: {str(value)}')
        else:
            lines.append('Filters: -')
        lines.append('')
        readme_filepath = os.path.join(
            tmp_output_dir,
            'readme.txt'
        )
        with open(readme_filepath, 'w') as f:
            for line in lines:
                f.write(line)
                f.write('\n')
        self.generated_files.append(readme_filepath)

    def export_metadata(self, tmp_output_dir: str):
        raise NotImplementedError(
            'ResourceExporterBase not implementing export_metadata'
        )

    def export_metadata_level(self, level, tmp_output_dir: str):
        adm_name = self.get_exported_file_name(level)
        view_name = f'{self.data.name} - {adm_name}'
        # read xml template
        tree = ET.parse(METADATA_TEMPLATE_PATH)
        root = tree.getroot()
        nsmap = {
            'gml': 'http://www.opengis.net/gml',
            'gmd': 'http://www.isotc211.org/2005/gmd',
            'gco': 'http://www.isotc211.org/2005/gco'
        }
        for key in nsmap:
            ET.register_namespace(key, nsmap[key])
        # read configs
        config = SitePreferences.preferences().metadata_xml_config
        apiLatestVersion = SitePreferences.preferences().api_latest_version
        # replace view uuid
        xml_path = 'gmd:fileIdentifier/gco:CharacterString'
        xml_el = root.find(xml_path, nsmap)
        xml_el.text = str(self.data.uuid)
        # replace contact name
        xml_path = (
            './/gmd:CI_ResponsibleParty/gmd:individualName/gco:CharacterString'
        )
        for name in root.findall(xml_path, nsmap):
            name.text = config['ContactName']
        # replace contact org
        xml_path = (
            './/gmd:CI_ResponsibleParty/gmd:organisationName/'
            'gco:CharacterString'
        )
        for org in root.findall(xml_path, nsmap):
            org.text = config['ContactOrg']
        # replace contact position
        xml_path = (
            './/gmd:CI_ResponsibleParty/gmd:positionName/gco:CharacterString'
        )
        for org in root.findall(xml_path, nsmap):
            org.text = config['ContactPosition']
        # replace License
        xml_path = (
            'gmd:identificationInfo/'
            'gmd:MD_DataIdentification/gmd:resourceConstraints/'
            'gmd:MD_LegalConstraints/gmd:otherConstraints/gco:CharacterString'
        )
        xml_el = root.find(xml_path, nsmap)
        xml_el.text = config['License']
        # replace date time
        xml_path = (
            'gmd:dateStamp/gco:DateTime'
        )
        xml_el = root.find(xml_path, nsmap)
        xml_el.text = self.get_extracted_on().isoformat()
        # replace view name
        xml_path = (
            'gmd:identificationInfo/'
            'gmd:MD_DataIdentification/gmd:citation/'
            'gmd:CI_Citation/gmd:title/gco:CharacterString'
        )
        xml_el = root.find(xml_path, nsmap)
        xml_el.text = view_name
        # replace view desc
        xml_path = (
            'gmd:identificationInfo/'
            'gmd:MD_DataIdentification/gmd:abstract/gco:CharacterString'
        )
        xml_el = root.find(xml_path, nsmap)
        view_desc = (
            self.data.description + '\r\n' if
            self.data.description else ''
        )
        xml_el.text = (
            view_desc +
            'Query: ' + '\r\n' +
            self.dataset_view.query_string if self.dataset_view else ''
        )
        # replace distribution URL
        xml_path = (
            'gmd:distributionInfo/gmd:MD_Distribution/'
            'gmd:transferOptions/gmd:MD_DigitalTransferOptions/gmd:onLine/'
            'gmd:CI_OnlineResource/gmd:linkage/gmd:URL'
        )
        xml_el = root.find(xml_path, nsmap)
        current_site = Site.objects.get_current()
        scheme = 'https://'
        api_id = (
            'search-view-entity-by-level' if self.dataset_view else
            'search-entity-by-level'
        )
        url = reverse(
            f'{apiLatestVersion}:{api_id}',
            kwargs={
                'uuid': str(self.data.uuid),
                'admin_level': level
            }
        )
        xml_el.text = (
            f'{scheme}{current_site.domain}{url}'
        )
        # replace distribution view name
        xml_path = (
            'gmd:distributionInfo/gmd:MD_Distribution/'
            'gmd:transferOptions/gmd:MD_DigitalTransferOptions/gmd:onLine/'
            'gmd:CI_OnlineResource/gmd:name/gco:CharacterString'
        )
        xml_el = root.find(xml_path, nsmap)
        xml_el.text = view_name
        # replace distribution desc
        xml_path = (
            'gmd:distributionInfo/gmd:MD_Distribution/'
            'gmd:transferOptions/gmd:MD_DigitalTransferOptions/gmd:onLine/'
            'gmd:CI_OnlineResource/gmd:description/gco:CharacterString'
        )
        xml_el = root.find(xml_path, nsmap)
        xml_el.text = f'URL to {view_name}'
        # replace bbox if exists in view
        bbox = self.find_bbox()
        if bbox:
            # write bbox (west, south, east, north)
            xml_path = (
                'gmd:identificationInfo/gmd:MD_DataIdentification/gmd:extent/'
                'gmd:EX_Extent/gmd:geographicElement/'
                'gmd:EX_GeographicBoundingBox/'
                'gmd:westBoundLongitude/gco:Decimal'
            )
            xml_el = root.find(xml_path, nsmap)
            xml_el.text = bbox[0]
            xml_path = (
                'gmd:identificationInfo/gmd:MD_DataIdentification/gmd:extent/'
                'gmd:EX_Extent/gmd:geographicElement/'
                'gmd:EX_GeographicBoundingBox/'
                'gmd:southBoundLatitude/gco:Decimal'
            )
            xml_el = root.find(xml_path, nsmap)
            xml_el.text = bbox[1]
            xml_path = (
                'gmd:identificationInfo/gmd:MD_DataIdentification/gmd:extent/'
                'gmd:EX_Extent/gmd:geographicElement/'
                'gmd:EX_GeographicBoundingBox/'
                'gmd:eastBoundLongitude/gco:Decimal'
            )
            xml_el = root.find(xml_path, nsmap)
            xml_el.text = bbox[2]
            xml_path = (
                'gmd:identificationInfo/gmd:MD_DataIdentification/gmd:extent/'
                'gmd:EX_Extent/gmd:geographicElement/'
                'gmd:EX_GeographicBoundingBox/'
                'gmd:northBoundLatitude/gco:Decimal'
            )
            xml_el = root.find(xml_path, nsmap)
            xml_el.text = bbox[3]
        # write to output dir
        metadata_filepath = os.path.join(
            tmp_output_dir,
            f'{adm_name}.xml'
        )
        tree.write(metadata_filepath,
                   xml_declaration=True,
                   encoding='utf-8',
                   method="xml")
        # return template file path
        return metadata_filepath

    def do_export_post_process(self):
        if self.is_temp:
            return
        self.update_progress_text(
            ExportRequestStatusText.CREATING_ZIP_ARCHIVE
        )
        tmp_output_dir = self.get_tmp_output_dir()
        # zip all files inside generated_files
        zip_file_path = os.path.join(
            tmp_output_dir,
            f'{self.data.name}'
        ) + '.zip'
        with zipfile.ZipFile(
                zip_file_path, 'w', zipfile.ZIP_DEFLATED) as archive:
            for result_file in self.generated_files:
                archive.write(
                    result_file,
                    arcname=os.path.basename(result_file)
                )
        file_stats = os.stat(zip_file_path)
        with open(zip_file_path, 'rb') as zip_file:
            self.request.output_file.save(
                os.path.basename(zip_file_path),
                zip_file
            )
        self.do_remove_temp_dir()
        self.update_progress()
        # generate download link and expiry
        expired_on = (
            timezone.now() +
            datetime.timedelta(hours=settings.EXPORT_DATA_EXPIRY_IN_HOURS)
        )
        download_link = None
        if settings.USE_AZURE:
            file_path = f'media/{self.request.output_file.name}'
            bc = StorageContainerClient.get_blob_client(blob=file_path)
            if bc.exists():
                # generate temporary url with sas token
                client = DirectoryClient(settings.AZURE_STORAGE,
                                         settings.AZURE_STORAGE_CONTAINER)
                download_link = client.generate_url_for_file(
                    file_path, settings.EXPORT_DATA_EXPIRY_IN_HOURS)
            else:
                expired_on = None
        else:
            current_site = Site.objects.get_current()
            scheme = 'https://'
            domain = current_site.domain
            if not domain.endswith('/'):
                domain = domain + '/'
            download_link = (
                f'{scheme}{domain}{self.request.output_file.url}'
            )
        self.request.download_link_expired_on = expired_on
        self.request.download_link = download_link
        is_success = download_link is not None
        if is_success:
            self.request.status = DONE
            self.request.status_text = str(ExportRequestStatusText.READY)
            self.request.errors = None
            self.request.file_output_size = file_stats.st_size
        else:
            self.request.status = ERROR
            self.request.status_text = str(ExportRequestStatusText.ABORTED)
            self.request.errors = (
                'Unable to generate download link for the zip archive!'
            )
            self.request.file_output_size = 0
        self.request.finished_at = timezone.now()
        self.request.progress = 100
        self.request.save(
            update_fields=[
                'download_link', 'download_link_expired_on', 'status',
                'status_text', 'errors', 'finished_at', 'progress',
                'file_output_size'
            ]
        )

    def do_remove_temp_dir(self):
        tmp_output_dir = self.get_tmp_output_dir()
        if os.path.exists(tmp_output_dir):
            shutil.rmtree(tmp_output_dir)


class DatasetViewExporterBase(ResourceExporterBase):
    """Exporter for DatasetView."""

    def find_bbox(self):
        bbox = []
        if self.dataset_view.bbox:
            _bbox = self.dataset_view.bbox.split(',')
            for coord in _bbox:
                bbox.append(str(round(float(coord), 5)))
        else:
            with connection.cursor() as cursor:
                sql_view = str(self.dataset_view.uuid)
                cursor.execute(
                    # only the UUID of the view is inserted
                    'SELECT ST_Extent(geometry) as bextent '  # nosec B608
                    f'FROM "{sql_view}"'
                )
                extent = cursor.fetchone()
                if extent:
                    try:
                        _bbox = (
                            re.findall(r'[-+]?(?:\d*\.\d+|\d+)', extent[0])
                        )
                        for coord in _bbox:
                            bbox.append(str(round(float(coord), 5)))
                    except TypeError:
                        pass
        return bbox

    def export_metadata(self, tmp_output_dir: str):
        logger.info('Generating metadata file')
        dataset_desc = (
            self.dataset.description if self.dataset.description else '-'
        )
        lines = [
            f'Dataset: {self.dataset.label}',
            f'Description: {dataset_desc}'
        ]
        if (
            self.dataset_view.default_ancestor_code and
            self.dataset_view.default_type ==
            DatasetView.DefaultViewType.IS_LATEST
        ):
            # find versions in the dataset
            entities = self.generate_queryset()
            revisions = entities.order_by('unique_code_version').values_list(
                'unique_code_version',
                flat=True
            ).distinct()
            if revisions and len(revisions) == 1:
                lines.append(f'Version: {revisions[0]}')
        lines.append(f'UUID: {self.dataset.uuid}')
        view_desc = (
            self.dataset_view.description if
            self.dataset_view.description else '-'
        )
        lines.extend([
            '',
            f'View: {self.dataset_view.name}',
            f'Description: {view_desc}',
            f'UUID: {self.dataset_view.uuid}',
            f'Query: {self.dataset_view.query_string}',
            '',
            f"Extracted on {self.get_extracted_on().strftime('%d-%m-%Y')}"
        ])
        metadata_filepath = os.path.join(
            tmp_output_dir,
            'metadata.txt'
        )
        with open(metadata_filepath, 'w') as f:
            for line in lines:
                f.write(line)
                f.write('\n')


class DatasetExporterBase(ResourceExporterBase):
    """Exporter for Dataset."""

    def find_bbox(self):
        return [str(round(coord, 5)) for coord in self.dataset.bbox]

    def export_metadata(self, tmp_output_dir: str):
        logger.info('Generating metadata file')
        dataset_desc = (
            self.dataset.description if self.dataset.description else '-'
        )
        lines = [
            f'Dataset: {self.dataset.label}',
            f'Description: {dataset_desc}'
        ]
        lines.append(f'UUID: {self.dataset.uuid}')
        lines.append(
            f"Extracted on {self.get_extracted_on().strftime('%d-%m-%Y')}"
        )
        metadata_filepath = os.path.join(
            tmp_output_dir,
            'metadata.txt'
        )
        with open(metadata_filepath, 'w') as f:
            for line in lines:
                f.write(line)
                f.write('\n')
