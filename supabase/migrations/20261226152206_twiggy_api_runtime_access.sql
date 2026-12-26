-- Provision the server-only role without keeping its password in migrations.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'twiggy_api') THEN
        CREATE ROLE twiggy_api NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION;
    END IF;
END
$$;

GRANT CONNECT ON DATABASE postgres TO twiggy_api;
GRANT USAGE ON SCHEMA public TO twiggy_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE
    public.users, public.tokens, public.restaurants, public.dishes,
    public.carts, public.cart_items, public.previews, public.orders,
    public.order_events
TO twiggy_api;

DO $$
DECLARE
    table_name text;
BEGIN
    FOREACH table_name IN ARRAY ARRAY[
        'users', 'tokens', 'restaurants', 'dishes', 'carts',
        'cart_items', 'previews', 'orders', 'order_events'
    ]
    LOOP
        IF NOT EXISTS (
            SELECT 1 FROM pg_policies
            WHERE schemaname = 'public'
              AND tablename = table_name
              AND policyname = 'twiggy_api_service_access'
        ) THEN
            EXECUTE format(
                'CREATE POLICY twiggy_api_service_access ON public.%I FOR ALL TO twiggy_api USING (true) WITH CHECK (true)',
                table_name
            );
        END IF;
    END LOOP;
END
$$;
