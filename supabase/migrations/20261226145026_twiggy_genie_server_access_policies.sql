-- Keep the complete application schema available only to the FastAPI database owner.
-- Browser roles have no table grants; RLS is enabled on every public application table.
CREATE POLICY twiggy_fastapi_owner_access ON public.users FOR ALL TO postgres USING (true) WITH CHECK (true);
CREATE POLICY twiggy_fastapi_owner_access ON public.tokens FOR ALL TO postgres USING (true) WITH CHECK (true);
CREATE POLICY twiggy_fastapi_owner_access ON public.restaurants FOR ALL TO postgres USING (true) WITH CHECK (true);
CREATE POLICY twiggy_fastapi_owner_access ON public.dishes FOR ALL TO postgres USING (true) WITH CHECK (true);
CREATE POLICY twiggy_fastapi_owner_access ON public.carts FOR ALL TO postgres USING (true) WITH CHECK (true);
CREATE POLICY twiggy_fastapi_owner_access ON public.cart_items FOR ALL TO postgres USING (true) WITH CHECK (true);
CREATE POLICY twiggy_fastapi_owner_access ON public.previews FOR ALL TO postgres USING (true) WITH CHECK (true);
CREATE POLICY twiggy_fastapi_owner_access ON public.orders FOR ALL TO postgres USING (true) WITH CHECK (true);
CREATE POLICY twiggy_fastapi_owner_access ON public.order_events FOR ALL TO postgres USING (true) WITH CHECK (true);
