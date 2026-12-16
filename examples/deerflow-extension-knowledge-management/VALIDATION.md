# Knowledge management validation

Run the offline suite from the repository root.

```sh
uv run --no-sync --project backend pytest backend/tests/test_knowledge_management_extension.py -q --override-ini=addopts=
```

The test provider exercises the HTTP contract, admission, request limits and failure handling. Validate ingestion and retrieval against the separately installed provider before relying on its processing capabilities.
