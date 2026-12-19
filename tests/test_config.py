import pytest
from pydantic import ValidationError

from app.config import Settings


def test_an_empty_password_is_refused() -> None:
    with pytest.raises(ValidationError, match="db_app_password"):
        Settings(_env_file=None, db_host="127.0.0.1", db_name="docnalyze_rag", db_app_password="")


def test_passwords_are_not_printed() -> None:
    settings = Settings(_env_file=None, db_host="127.0.0.1", db_name="docnalyze_rag", db_app_password="hidden")

    assert "hidden" not in repr(settings)
