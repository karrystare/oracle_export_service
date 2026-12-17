"""Finding the :name Parameters a Definition's SQL needs."""

import pytest

from export_service.domain.definitions import sql_parameters


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("select * from t where a = :a and b = :B_2", ["a", "B_2"]),
        ("where a = :p or b = :P or c = :p", ["p"]),
        ("where to_char(d, 'HH24:MI:SS') = :t", ["t"]),
        ("where x = 'it''s :not a bind' and y = :yes", ["yes"]),
        ("-- :commented\nselect /* :also\n :this */ :real from dual", ["real"]),
        ('select "odd:name" from t where x = :x', ["x"]),
        ("select q'[it's :quoted]' || :after from dual", ["after"]),
        ("select q'{a}' || q'<b>' || q'!c:!' from dual where z = :z", ["z"]),
        ("select 1 from dual", []),
        ("where period = TO_DATE(:period, 'YYYY-MM') and region = :region", ["period", "region"]),
    ],
    ids=[
        "two-binds",
        "case-insensitive-duplicates",
        "colons-in-a-string",
        "escaped-quote",
        "comments",
        "quoted-identifier",
        "q-quote",
        "q-quote-delimiters",
        "none",
        "date-parameter",
    ],
)
def test_parameters_are_the_bind_placeholders_outside_strings_and_comments(sql, expected):
    assert sql_parameters(sql) == expected
