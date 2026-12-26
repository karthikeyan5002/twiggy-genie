# Supabase database

The schema is versioned in `supabase/migrations/` and matches `api/schema.sql`.

| Tables | Relationships |
| --- | --- |
| `users`, `tokens` | Users own tokens, one cart, previews, orders, and order events. |
| `restaurants`, `dishes` | Restaurants own dishes and are referenced by carts and orders. |
| `carts`, `cart_items` | Each cart belongs to one user; items reference dishes. |
| `previews`, `orders`, `order_events` | Orders reference a single-use preview; events reference orders. |

RLS is enabled on all nine tables. Browser roles have no table privileges. FastAPI uses the `twiggy_api` role, which has CRUD access to app tables only and no schema or ownership privileges. The project contains 120 restaurants and 3,000 dishes.

FastAPI's server-only `DATABASE_URL` is configured in the ignored root `.env`. The `twiggy_api` password is provisioned separately from migrations; the browser never receives the database credential. Deployments should set the same URL as a server environment secret.
