\set ON_ERROR_STOP on
BEGIN;

-- Move bindings after checking that this installation has no stored files.
DO $$
BEGIN
    IF EXISTS (SELECT FROM knowledges WHERE NULLIF(file_path, '') IS NOT NULL)
       OR EXISTS (SELECT FROM resources)
       OR EXISTS (SELECT FROM chunk_images)
       OR EXISTS (SELECT FROM chunks WHERE image_info::text LIKE '%local://%')
       OR EXISTS (SELECT FROM messages WHERE attachments::text NOT IN ('null', '[]', '{}'))
       OR EXISTS (SELECT FROM temporary_documents)
       OR EXISTS (SELECT FROM message_artifacts)
       OR EXISTS (SELECT FROM tenant_skills WHERE bundle_ref ~ '^(local|storage|resource)://')
       OR EXISTS (SELECT FROM tenant_skill_catalog WHERE bundle_ref ~ '^(local|storage|resource)://') THEN
        RAISE EXCEPTION 'Existing file references must be migrated before switching storage';
    END IF;
    IF EXISTS (
        SELECT FROM tenants t WHERE (
            SELECT count(*) FROM storage_backends b
            WHERE b.tenant_id = t.id AND b.provider = 'minio' AND b.source = 'env'
              AND b.status = 'active' AND b.deleted_at IS NULL
        ) <> 1
    ) THEN
        RAISE EXCEPTION 'Expected one active environment MinIO backend per workspace';
    END IF;
END $$;

UPDATE tenants t SET default_storage_backend_id = b.id
FROM storage_backends b
WHERE b.tenant_id = t.id AND b.provider = 'minio' AND b.source = 'env'
  AND b.status = 'active' AND b.deleted_at IS NULL
  AND t.default_storage_backend_id IS DISTINCT FROM b.id;

UPDATE knowledge_bases k SET storage_backend_id = t.default_storage_backend_id,
    storage_provider_config = jsonb_set(COALESCE(k.storage_provider_config, '{}'::jsonb), '{provider}', '"minio"')
FROM tenants t
WHERE t.id = k.tenant_id AND (
    k.storage_backend_id IS DISTINCT FROM t.default_storage_backend_id
    OR k.storage_provider_config->>'provider' IS DISTINCT FROM 'minio'
);

COMMIT;
