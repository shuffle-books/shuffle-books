// Gutenberg Shuffle — visit counter (Cloudflare Worker + D1)
//
//   POST /visits  → count one visit for the visitor's country, return totals
//   GET  /visits  → return totals without counting
//
// Totals look like: {"total": 2418, "countries": [{"country": "IN", "count": 1102}, ...]}
//
// The country comes from Cloudflare (request.cf.country). No IP addresses,
// cookies or other visitor details are stored — only one row per country.
//
// Setup: bind a D1 database as "DB" and create the table with schema.sql.
// Optional: set an ALLOWED_ORIGINS variable (comma-separated) to change which
// websites may use the counter.

const DEFAULT_ALLOWED_ORIGINS = ["https://shuffle-books.github.io"];

export default {
  async fetch(request, env) {
    const allowed = env.ALLOWED_ORIGINS
      ? env.ALLOWED_ORIGINS.split(",").map((s) => s.trim()).filter(Boolean)
      : DEFAULT_ALLOWED_ORIGINS;
    const origin = request.headers.get("Origin") || "";
    const cors = {
      "Access-Control-Allow-Origin": allowed.includes(origin) ? origin : allowed[0],
      "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
      "Access-Control-Max-Age": "86400",
      "Vary": "Origin",
    };

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: cors });
    }

    const url = new URL(request.url);
    if (url.pathname !== "/visits") {
      return new Response("Not found", { status: 404, headers: cors });
    }
    if (request.method !== "GET" && request.method !== "POST") {
      return new Response("Method not allowed", { status: 405, headers: cors });
    }

    try {
      if (request.method === "POST") {
        // Only count visits made from the site itself.
        if (!allowed.includes(origin)) {
          return new Response("Forbidden", { status: 403, headers: cors });
        }
        let country = (request.cf && request.cf.country) || "XX";
        if (!/^[A-Z]{2}$/.test(country)) country = "XX"; // unknown, Tor ("T1"), etc.
        await env.DB.prepare(
          "INSERT INTO visits (country, count) VALUES (?, 1) " +
          "ON CONFLICT(country) DO UPDATE SET count = count + 1"
        ).bind(country).run();
      }

      const { results } = await env.DB.prepare(
        "SELECT country, count FROM visits ORDER BY count DESC, country"
      ).all();
      const total = results.reduce((sum, row) => sum + row.count, 0);
      return Response.json(
        { total, countries: results },
        { headers: { ...cors, "Cache-Control": "no-store" } }
      );
    } catch (err) {
      console.error(err);
      return Response.json({ error: "unavailable" }, { status: 503, headers: cors });
    }
  },
};
