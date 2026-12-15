# WeKnora empty-base embedding binding

Apply the matching patch to a WeKnora source checkout, rebuild its application
image and let the normal startup migration run against PostgreSQL. Patch bases
are pinned to [WeKnora v0.8.3](https://github.com/Tencent/WeKnora/tree/3e22822c1d2397be730c458c7539d0eb8c113a24)
and [WeKnora v0.9.1](https://github.com/Tencent/WeKnora/tree/71c32af9273482e0dad013d0e3bea2f4d719516c).

From the upstream checkout, run `git apply --check <patch>` and then
`git apply <patch>` with the matching patch file from this directory. Keep the
new migration with the patched image. The route is
`PATCH /api/v1/knowledge-bases/{id}/embedding-model` and accepts
`{"embedding_model_id":"<tenant model id>"}`. It uses the knowledge-base
management authorization and restricts the operation to the owning tenant.

The write updates the embedding model and timestamp of an empty document base.
The PostgreSQL migration serializes knowledge insertion and changes to its
embedding binding with the empty-base operation. An ingest that reads the old
binding before the change and tries to commit afterward receives a retryable
conflict. Before rollout, exercise both transaction orderings on a disposable
database, then confirm a populated base rejects a different model and that the
chunking and multimodal configuration survive a successful switch.
