# Services of one host share through the cache database

| | |
|--|--|
| **Status** | Not started; build only when the load is measured to matter |
| **Today** | [spec/commands/serve.md](../../spec/commands/serve.md), [Server-load.md](../../Server-load.md) |

Today every editor window polls the listings and holds its own event-stream connection; only
change details are shared, through the cache. If that load becomes a problem, the services can
share the rest without a new process:

- **A lease per host:** a row in the cache database that its holder keeps renewing. Only the
  holder follows the event stream. When the holder exits, the lease runs out and another
  service takes over. A holder whose ssh fails gives the lease up.
- **Listings cached with a short trust window**, so the polls of several windows add up to about
  one Gerrit request.
- **A shared activity counter** in the database tells the other services to wake their clients.

Events still only invalidate ([ADR-0012](../../adr/0012-events-invalidate-never-populate.md)).
Before building this, check how the cache behaves under several writers.
