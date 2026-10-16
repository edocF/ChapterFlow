import pytest

from chapterflow.db.checkpoint import CheckpointProvider


@pytest.mark.parametrize("schema", ["chapterflow", "public", "pg_catalog", "", "a" * 64])
def test_checkpoint_provider_rejects_product_and_invalid_schemas(schema: str) -> None:
    with pytest.raises(ValueError, match="schema"):
        CheckpointProvider("postgresql://unused", schema=schema)
