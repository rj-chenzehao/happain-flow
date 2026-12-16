# Optional knowledge management extension

This package implements the first management slice of [#6269's second stage](https://github.com/bytedance/deer-flow/issues/6269#issuecomment-6336870813): document ingestion and provider-owned processing. It installs no frontend, model tools, database, parser, embedding model or index. Existing retrieval works without this package.

## Installation and authorization

From the repository root:

```sh
make extension-install SOURCE=./examples/deerflow-extension-knowledge-management
```

Installation alone does not expose management routes. Configure the installed plugin's `config` in operator-owned `config.yaml`, then restart Gateway:

```yaml
plugins:
  - use: deerflow_extension_knowledge_management:install
    config:
      enabled: true
      provider_factory: trusted_knowledge_provider:production_factory
      provider_config: {}  # Use the configuration expected by the installed provider.
```

Configure the provider's credentials in the Gateway environment and limit its upstream access to the intended bases. Disable the routes by setting `config.enabled: false` or removing the plugin, then restart Gateway.

Every route requires all of:

1. Gateway authentication and its normal CSRF protection for writes.
2. Host `plugin_management` read/write authorization for `knowledge-management`.
3. A host-resolved administrator principal, excluding internal callers.
4. An explicit operator grant matching the exact host user, connection, native knowledge base and operation.
5. Upstream resource authorization using that connection's key. Existing documents must also belong to the selected base before processing mutations.

This initial authorization mode is **explicit administrator resource grants with service credentials**. It does not claim upstream user impersonation, general organization RBAC, Agent-delegated writes, or platform-space authorization. A retrieval grant and a management grant each authorize only their own operations. Client-provided user, Agent, tenant and space fields are rejected. Future multi-user/space management must supply a separately reviewed authorization implementation; do not remove the administrator floor to imply those capabilities exist.

To retain the registered `knowledge-management` namespace for space-routed authorization while disabling these direct routes, set `enabled: true` and `routes_enabled: false`. In that mode no Provider factory is instantiated; the platform extension supplies its own operator-configured Provider. The default `routes_enabled: true` preserves existing installations.

## HTTP contract, version 1

All routes have this prefix:

```text
/api/extensions/knowledge-management/connections/{connection}/bases/{base}
```

`connection` is the operator-defined connection ID; `base` is the native Provider base ID. Browser clients use DeerFlow's authenticated API and normal CSRF mechanism.

| Method and suffix | Request | Result |
| --- | --- | --- |
| `GET /capabilities` | None | Allowed operations, processing options, provider-managed stages |
| `POST /documents` | URL or manual JSON below | `202` with document processing snapshot |
| `POST /files?filename=guide.txt` | Raw `application/octet-stream`, at most 16 MiB | `202` with snapshot |
| `GET /documents/{document}` | None | Current upstream document processing snapshot |
| `POST /documents/{document}/reprocess` | Processing options object, or `{}` | `202` with upstream snapshot |
| `POST /documents/{document}/cancel` | `{}` | `202` with upstream snapshot |

Manual ingestion explicitly publishes the source, so it enters the upstream processing pipeline instead of remaining a draft:

```json
{"kind":"manual","title":"Guide","content":"Cedar evidence","processing":{"chunk_size":512,"chunk_overlap":64}}
```

The configured provider validates URL ingestion requests and fetches the content:

```json
{"kind":"url","url":"https://example.com/guide","title":"Guide"}
```

File ingestion optionally accepts `X-Processing-Options` containing the same JSON processing options. JSON requests are limited to 2 MiB; manual text is limited to 1,000,000 characters. Filenames cannot contain path separators or header control characters. No client filesystem path is accepted.

The snapshot contains `version`, `provider`, `connection_id`, `dataset_id`, `document_id`, `state`, `provider_state`, and `searchable`. The provider uses the same `dataset_id` as the configured retrieval adapter for that resource. A completed document can therefore be selected in the existing chat scope selector when the separately configured retrieval connection authorizes it.

States are `queued`, `running`, `completed`, `failed`, `cancelled`, or `unknown`. New upstream statuses stay `unknown`; they are never interpreted as successful. `finalizing` is `running` and may already be searchable, matching the existing retrieval contract. Cancellation is not deletion or rollback of already written chunks. `202` confirms a provider response, not completed processing. A document's terminal parse status does **not** establish that every Wiki/graph enrichment succeeded.

Error semantics: `403` denied, `404` missing resource, `409` conflict, `413` size limit, `415` upload media type, `422` invalid/unsupported input, `502` upstream failure, `503` missing/invalid local management credential (no upstream request made). Raw upstream bodies and credentials are never returned. No writes are automatically retried, including on timeout, cancellation, malformed response or conflict. If delivery is uncertain, reconcile using the upstream catalog before resubmitting; this version does not promise exactly-once ingestion or persist admission records.

## Processing scope

| Pipeline part | Adapter behavior |
| --- | --- |
| Parse and chunk | Performed by upstream ingestion/reparse; bounded chunk size/overlap overrides |
| Vector indexing | Uses the upstream base's model and indexing configuration; capability describes availability |
| Summary | Optional `summary_enabled` override |
| Knowledge entry generation/update | Upstream Wiki pipeline of a Wiki-enabled base during ingestion/reparse; no standalone Wiki editing endpoint |
| Entity extraction, relations and graph indexing | Upstream graph pipeline; `graph_enabled: true` requires that the base already supports graph extraction |
| Retry/cancel | Explicit reprocess/cancel operations; no automatic retry or local worker |

Missing optional stages are reported as `unsupported`. Graph controls require graph support. Chunk overrides require a provider and base that support them. The provider controls parser credentials, models and base-wide policies. An empty reprocess options object keeps existing upstream policy.

Platform connections/spaces, resource-sharing UI, a knowledge center, Trace persistence, Wiki page lifecycle editing and multi-hop graph algorithms remain separate work. Processing snapshots contain no raw Trace, source content or model prompts.

## Provider integration and tests

The router only consumes `contracts.ManagementProvider`. An operator sets `provider_factory` to a trusted `module:factory` implementing the management contract. This executable setting is not API-writable. Providers must enforce their own resource grants and upstream authorization in every operation and explicitly reject unsupported operations. See [CONTRACT.md](CONTRACT.md) for the handoff boundary.

Run offline tests from the repository root:

```sh
uv run --no-sync --project backend pytest backend/tests/test_knowledge_management_extension.py -q --override-ini=addopts=
```

Tests use an in-memory provider implementing the management contract. They cover host authorization, input limits, malformed requests, delegated operations, provider error mapping and optional installation. For live validation, use the installed provider's test fixtures and verify processing and retrieval independently.
