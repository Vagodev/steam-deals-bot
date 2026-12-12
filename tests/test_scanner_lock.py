from sqlalchemy import BigInteger

from app.scanner import _SCANNER_ADVISORY_LOCK_KEY, _SCANNER_LOCK_OWNER_SQL


def test_scanner_lock_owner_query_binds_lock_key_as_bigint():
    """The advisory-lock key exceeds int32 and must be sent as PostgreSQL bigint."""
    parameter = _SCANNER_LOCK_OWNER_SQL._bindparams["lock_key"]

    assert _SCANNER_ADVISORY_LOCK_KEY == 73190420261210
    assert isinstance(parameter.type, BigInteger)
