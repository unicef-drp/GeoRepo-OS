"""Validate the SQL query of a dataset view and limit it to its dataset.

The query is parsed and then rendered again from the parsed tree, so what
reaches the database only holds the elements that are allowed here.
"""
from contextlib import contextmanager
from functools import lru_cache
from typing import List

import sqlglot
from django.db import connection, transaction
from sqlglot import exp
from sqlglot.errors import SqlglotError

DIALECT = 'postgres'
MAX_QUERY_LENGTH = 20000
QUERY_TIMEOUT_MS = 30000
ENTITY_TABLE = 'georepo_geographicalentity'
# allowed tables, with the column that refers to the entity table
RELATED_TABLES = {
    'georepo_entityname': 'geographical_entity_id',
    'georepo_entitycode': 'entity_id'
}
SHORT_TABLE_NAMES = {
    table.replace('georepo_', '', 1): table
    for table in [ENTITY_TABLE, *RELATED_TABLES]
}

ALLOWED_NODES = (
    # query structure
    exp.Select, exp.SetOperation, exp.Subquery, exp.With, exp.CTE,
    exp.From, exp.Join, exp.Lateral, exp.Where, exp.Group, exp.Having,
    exp.Order, exp.Ordered, exp.Limit, exp.Offset, exp.Distinct,
    exp.Table, exp.TableAlias, exp.Alias, exp.Column, exp.Identifier,
    exp.Star,
    # values
    exp.Literal, exp.Boolean, exp.Null, exp.Interval, exp.Var,
    exp.DataType, exp.DataTypeParam, exp.Tuple,
    # expressions
    exp.Paren, exp.Not, exp.Neg, exp.Binary, exp.In, exp.Between,
    exp.Any, exp.All, exp.Filter, exp.Window, exp.WindowSpec
)
# functions that sqlglot has a class for
ALLOWED_FUNCTIONS = (
    # syntax that sqlglot handles as a function
    exp.And, exp.Or, exp.Case, exp.If, exp.Cast, exp.Exists, exp.Array,
    exp.Extract, exp.RegexpLike, exp.RegexpILike, exp.ArrayContainsAll,
    exp.ArrayContainedBy, exp.ArrayOverlaps,
    # general
    exp.Coalesce, exp.Nullif, exp.Greatest, exp.Least,
    # text
    exp.Lower, exp.Upper, exp.Initcap, exp.Length, exp.Trim, exp.Concat,
    exp.ConcatWs, exp.Left, exp.Right, exp.Substring, exp.StrPosition,
    exp.Replace, exp.SplitPart, exp.StartsWith, exp.RegexpReplace,
    # number
    exp.Abs, exp.Round, exp.Floor, exp.Ceil,
    # date
    exp.CurrentDate, exp.CurrentTimestamp, exp.TimestampTrunc,
    exp.DateTrunc, exp.TimeToStr, exp.StrToTime, exp.StrToDate,
    # aggregate
    exp.Count, exp.Min, exp.Max, exp.Sum, exp.Avg, exp.ArrayAgg,
    exp.GroupConcat, exp.RowNumber
)
# functions that sqlglot only knows by name
ALLOWED_FUNCTION_NAMES = {
    'btrim', 'ltrim', 'rtrim', 'char_length', 'strpos', 'unaccent', 'age',
    'date_part', 'to_char', 'to_date', 'similarity',
    'st_area', 'st_centroid', 'st_contains', 'st_coveredby', 'st_covers',
    'st_crosses', 'st_disjoint', 'st_distance', 'st_dwithin', 'st_envelope',
    'st_equals', 'st_geometrytype', 'st_geomfromtext', 'st_intersects',
    'st_isempty', 'st_isvalid', 'st_length', 'st_makeenvelope',
    'st_makepoint', 'st_npoints', 'st_overlaps', 'st_perimeter', 'st_point',
    'st_pointonsurface', 'st_setsrid', 'st_srid', 'st_touches',
    'st_transform', 'st_within', 'st_x', 'st_xmax', 'st_xmin', 'st_y',
    'st_ymax', 'st_ymin'
}
# table options that may be set, others such as ONLY are rejected
ALLOWED_TABLE_ARGS = {'this', 'alias', 'joins'}


class InvalidViewQuery(ValueError):
    """The query is not allowed for a dataset view."""


def _parse(query: str) -> exp.Expression:
    if not query or not query.strip():
        raise InvalidViewQuery('The query is empty')
    if len(query) > MAX_QUERY_LENGTH:
        raise InvalidViewQuery('The query is too long')
    try:
        statements = [
            statement for statement in sqlglot.parse(query, read=DIALECT)
            if statement is not None and
            not isinstance(statement, exp.Semicolon)
        ]
    except (SqlglotError, RecursionError) as ex:
        raise InvalidViewQuery('The query cannot be parsed') from ex
    if len(statements) != 1:
        raise InvalidViewQuery('Only one statement is allowed')
    if not isinstance(statements[0], (exp.Select, exp.SetOperation)):
        raise InvalidViewQuery('Only a SELECT query is allowed')
    return statements[0]


def _render(tree: exp.Expression) -> str:
    return tree.sql(dialect=DIALECT, comments=False)


def _use_full_table_names(tree: exp.Expression):
    """Add the georepo prefix to the short table names."""
    for node in tree.find_all(exp.Table, exp.Column, exp.TableAlias):
        key = 'table' if isinstance(node, exp.Column) else 'this'
        identifier = node.args.get(key)
        if isinstance(identifier, exp.Identifier):
            full_name = SHORT_TABLE_NAMES.get(identifier.name.lower())
            if full_name:
                identifier.set('this', full_name)


def _table_name(node) -> str:
    if (
        not isinstance(node, exp.Table) or
        not isinstance(node.this, exp.Identifier)
    ):
        return ''
    # postgres only folds the case of a name without quotes
    return node.name if node.this.args.get('quoted') else node.name.lower()


def _validate_ctes(tree: exp.Expression) -> set:
    """Only allow WITH at the start, so its names are valid everywhere."""
    names = set()
    for node in tree.find_all(exp.With):
        if node.parent is not tree or node.args.get('recursive'):
            raise InvalidViewQuery('This use of WITH is not allowed')
        for cte in node.expressions:
            # a table in the CTE can only refer to the previous CTEs
            for table in cte.this.find_all(exp.Table):
                _validate_table(table, names)
            name = cte.alias.lower()
            if name == ENTITY_TABLE or name in RELATED_TABLES:
                raise InvalidViewQuery(f'{name} is a reserved name')
            names.add(name)
    return names


def _validate_table(table: exp.Table, cte_names: set):
    used_args = {key for key, value in table.args.items() if value}
    name = _table_name(table)
    if used_args - ALLOWED_TABLE_ARGS or not (
        name == ENTITY_TABLE or name in RELATED_TABLES or name in cte_names
    ):
        raise InvalidViewQuery(f'Table {_render(table)} is not allowed')


def _validate(tree: exp.Expression):
    cte_names = _validate_ctes(tree)
    for node in tree.walk():
        if isinstance(node, exp.Anonymous):
            allowed = node.name.lower() in ALLOWED_FUNCTION_NAMES
        elif isinstance(node, exp.Func):
            allowed = isinstance(node, ALLOWED_FUNCTIONS)
        else:
            # a function with a schema name is parsed as Dot
            allowed = (
                isinstance(node, ALLOWED_NODES) and
                not isinstance(node, exp.Dot)
            )
        if not allowed:
            raise InvalidViewQuery(f'{_render(node)} is not allowed')
        if isinstance(node, exp.Table):
            _validate_table(node, cte_names)


def _filtered_table(name: str, dataset_id: int) -> exp.Subquery:
    condition = exp.column('dataset_id').eq(dataset_id)
    if name != ENTITY_TABLE:
        entities = exp.select('id').from_(ENTITY_TABLE).where(condition)
        condition = exp.column(RELATED_TABLES[name]).isin(query=entities)
    return exp.select('*').from_(name).where(condition).subquery()


def _replace_source(old: exp.Expression, new: exp.Expression):
    for key in ('alias', 'joins'):
        if old.args.get(key):
            new.set(key, old.args[key])
    old.replace(new)


def _can_filter_in_where(select: exp.Expression, table: exp.Table) -> bool:
    """Check if WHERE has the same result as a filter on the table itself."""
    joins = [*(select.args.get('joins') or []),
             *(table.args.get('joins') or [])]
    return _table_name(table) == ENTITY_TABLE and not any(
        join.side in ('RIGHT', 'FULL') for join in joins
    )


def _main_tables(tree: exp.Expression):
    """Find the first table of each SELECT."""
    for select in list(tree.find_all(exp.Select)):
        source = select.args.get('from_')
        if source and isinstance(source.this, exp.Table):
            yield select, source.this


def _add_dataset_filter(tree: exp.Expression, dataset_id: int):
    in_where = {}
    for select, table in _main_tables(tree):
        if _can_filter_in_where(select, table):
            in_where[id(table)] = select
    for table in list(tree.find_all(exp.Table)):
        name = _table_name(table)
        if name != ENTITY_TABLE and name not in RELATED_TABLES:
            continue
        select = in_where.get(id(table))
        if select is None:
            if not table.alias:
                table.set('alias', exp.TableAlias(
                    this=exp.to_identifier(name)))
            _replace_source(table, _filtered_table(name, dataset_id))
            continue
        alias = table.args.get('alias')
        qualifier = alias.this if alias and alias.this else table.this
        condition = exp.EQ(
            this=exp.Column(
                this=exp.to_identifier('dataset_id'),
                table=qualifier.copy()
            ),
            expression=exp.Literal.number(dataset_id)
        )
        where = select.args.get('where')
        # exp.and_ puts brackets around the existing condition
        select.set('where', exp.Where(
            this=exp.and_(where.this, condition) if where else condition
        ))


def _conditions(node: exp.Expression) -> List[exp.Expression]:
    """Split the conditions that are joined by AND."""
    node = node.unnest()
    if isinstance(node, exp.And):
        return _conditions(node.left) + _conditions(node.right)
    return [node]


def _remove_dataset_filter(tree: exp.Expression, dataset_id: int):
    filtered_tables = {
        _render(_filtered_table(name, dataset_id)): name
        for name in [ENTITY_TABLE, *RELATED_TABLES]
    }
    for subquery in list(tree.find_all(exp.Subquery)):
        plain = exp.Subquery(this=subquery.this.copy())
        name = filtered_tables.get(_render(plain))
        if name:
            alias = subquery.args.get('alias')
            if alias and alias.name == name and not alias.columns:
                subquery.set('alias', None)
            _replace_source(subquery, exp.to_table(name, dialect=DIALECT))
    for select, table in _main_tables(tree):
        where = select.args.get('where')
        if _table_name(table) != ENTITY_TABLE or not where:
            continue
        conditions = _conditions(where.this)
        remaining = [
            condition for condition in conditions if not (
                isinstance(condition, exp.EQ) and
                isinstance(condition.left, exp.Column) and
                condition.left.name.lower() == 'dataset_id' and
                condition.left.table in ('', table.alias_or_name) and
                condition.right == exp.Literal.number(dataset_id)
            )
        ]
        if len(remaining) == len(conditions):
            continue
        select.set('where', exp.Where(
            this=exp.and_(*remaining)) if remaining else None)


@lru_cache(maxsize=512)
def secure_view_query(query: str, dataset_id: int) -> str:
    """
    Validate a query and limit every table in it to the dataset.

    The result can be passed to this function again without being changed.
    :raises InvalidViewQuery: if the query is not allowed
    """
    try:
        tree = _parse(query)
        _use_full_table_names(tree)
        _remove_dataset_filter(tree, int(dataset_id))
        _validate(tree)
        _add_dataset_filter(tree, int(dataset_id))
        return _render(tree)
    except (SqlglotError, RecursionError) as ex:
        raise InvalidViewQuery('The query is not supported') from ex


def remove_dataset_filter(query: str, dataset_id: int) -> str:
    """Return the query as the user wrote it, without the dataset filter."""
    try:
        tree = _parse(query)
        _remove_dataset_filter(tree, dataset_id)
        return _render(tree)
    except (SqlglotError, RecursionError) as ex:
        raise InvalidViewQuery('The query is not supported') from ex


def expand_joined_columns(query: str, columns: List[str]) -> str:
    """
    Replace * with the columns of the first table if the query has a join.

    A view cannot have the duplicate column names from the joined tables.
    """
    tree = _parse(query)
    selects = [tree]
    while selects:
        node = selects.pop().unnest()
        if isinstance(node, exp.SetOperation):
            selects.extend([node.left, node.right])
            continue
        source = node.args.get('from_')
        if not source or not node.args.get('joins'):
            continue
        expressions = []
        for expression in node.expressions:
            if isinstance(expression, exp.Star):
                expressions.extend(
                    exp.column(column, table=source.this.alias_or_name)
                    for column in columns
                )
            else:
                expressions.append(expression)
        node.set('expressions', expressions)
    return _render(tree)


@contextmanager
def read_only_cursor():
    """Open a cursor that cannot write and has a time limit."""
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute('SET TRANSACTION READ ONLY')
            cursor.execute(
                'SELECT set_config(%s, %s, true)',
                ['statement_timeout', str(QUERY_TIMEOUT_MS)]
            )
            yield cursor
        # nothing to save, and this also restores both settings when it
        # runs inside another transaction
        transaction.set_rollback(True)


def count_view_query(query: str, dataset_id: int) -> int:
    """
    Count the rows of a query in the dataset.

    :raises InvalidViewQuery: if the query is not allowed
    """
    secured = secure_view_query(query, dataset_id)
    with read_only_cursor() as cursor:
        cursor.execute(
            # validated by secure_view_query
            f'SELECT COUNT(*) FROM ({secured}) AS custom_view'  # nosec B608
        )
        return cursor.fetchone()[0]
