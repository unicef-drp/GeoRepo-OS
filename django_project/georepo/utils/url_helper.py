from rest_framework.exceptions import ValidationError

from core.models.preferences import SitePreferences

# maximum value of integer column in the database
MAX_INTEGER = 2147483647
MAX_ZOOM_LEVEL = 30


def parse_int_param(name: str, value, min_value: int = None,
                    max_value: int = MAX_INTEGER):
    """
    Parse integer from request parameter

    :raises ValidationError: if it is not an integer or is out of range
    """
    try:
        result = int(value)
    except (TypeError, ValueError):
        raise ValidationError({'detail': f'Invalid {name}.'})
    if (
        result > max_value or
        result < (-MAX_INTEGER if min_value is None else min_value)
    ):
        raise ValidationError({'detail': f'Invalid {name}.'})
    return result


def get_int_param(request, name: str, default: int = None,
                  min_value: int = None):
    """
    Get integer from query parameter, it is required if there is no default
    """
    return parse_int_param(name, request.GET.get(name, default), min_value)


def validate_tile_params(params: dict):
    """
    Validate numbers in the url of a tile, the url accepts any digits
    """
    parse_int_param('z', params.get('z'), 0, MAX_ZOOM_LEVEL)
    for name in ['x', 'y']:
        parse_int_param(name, params.get(name), 0)
    for name in ['level', 'revision']:
        if params.get(name) is not None:
            parse_int_param(name, params.get(name), 0)


def get_ucode_from_url_path(url_path: str, slice_idx: int):
    """
    Parse ucode from url path
    e.g.
    - url_path = /ZAK/NC_0003_V1/2014-12-05/
      ucode = ZAK/NC_0003_V1
      slice_idx = -1
      data = [2014-12-05]
    - url_path = /ZAK/NC_0003_V1/level/0/
      ucode = ZAK/NC_0003_V1
      slice_idx = -2
      data = [level, 0]
    """
    if slice_idx >= 0:
        raise ValueError('slice_idx parameter must be negative index')
    data = []
    ucode = None
    splits = url_path.split('/')
    splits = [x for x in splits if x]
    if len(splits) > 1:
        ucode = '/'.join(splits[:slice_idx])
        idx = slice_idx
        while idx < 0:
            data.append(splits[idx])
            idx += 1
    else:
        ucode = splits[0]
    return ucode, data


def get_page_size(request):
    """
    Get page size from request if exists
    if it does not exist in request, then get default from SitePreferences
    if over the maximum allowed size, then returns the maximum
    """
    config = SitePreferences.preferences().api_config
    page_size = request.GET.get('page_size', None)
    if page_size is None:
        page_size = (
            config['default_page_size'] if 'default_page_size' in config
            else 50
        )
    else:
        page_size = parse_int_param('page_size', page_size, 1)
    max_size = config['max_page_size'] if 'max_page_size' in config else 50
    if page_size > max_size:
        page_size = max_size
    return page_size
