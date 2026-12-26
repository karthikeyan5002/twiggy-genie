INSERT INTO storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
VALUES (
    'twiggy-avatars',
    'twiggy-avatars',
    false,
    3145728,
    ARRAY['image/jpeg', 'image/png', 'image/webp']::text[]
)
ON CONFLICT (id) DO UPDATE
SET public = false,
    file_size_limit = EXCLUDED.file_size_limit,
    allowed_mime_types = EXCLUDED.allowed_mime_types;

DROP POLICY IF EXISTS twiggy_avatar_read_own ON storage.objects;
CREATE POLICY twiggy_avatar_read_own
ON storage.objects
FOR SELECT
TO authenticated
USING (
    bucket_id = 'twiggy-avatars'
    AND (storage.foldername(name))[1] = (SELECT auth.uid()::text)
);

DROP POLICY IF EXISTS twiggy_avatar_upload_own ON storage.objects;
CREATE POLICY twiggy_avatar_upload_own
ON storage.objects
FOR INSERT
TO authenticated
WITH CHECK (
    bucket_id = 'twiggy-avatars'
    AND (storage.foldername(name))[1] = (SELECT auth.uid()::text)
);

DROP POLICY IF EXISTS twiggy_avatar_update_own ON storage.objects;
CREATE POLICY twiggy_avatar_update_own
ON storage.objects
FOR UPDATE
TO authenticated
USING (
    bucket_id = 'twiggy-avatars'
    AND (storage.foldername(name))[1] = (SELECT auth.uid()::text)
)
WITH CHECK (
    bucket_id = 'twiggy-avatars'
    AND (storage.foldername(name))[1] = (SELECT auth.uid()::text)
);
