import datetime as dt

import pytest
from marshmallow import ValidationError

from environs.fields import TimeDelta


@pytest.mark.parametrize("value", ["P", "PT", "+P", "-P", "P "])
def test_iso8601_duration_requires_a_component(value):
    field = TimeDelta(format="iso8601")

    with pytest.raises(ValidationError):
        field.deserialize(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("P1D", dt.timedelta(days=1)),
        ("PT30M", dt.timedelta(minutes=30)),
        ("P1W", dt.timedelta(weeks=1)),
        ("P0D", dt.timedelta(0)),
    ],
)
def test_iso8601_duration_with_component(value, expected):
    field = TimeDelta(format="iso8601")

    assert field.deserialize(value) == expected
