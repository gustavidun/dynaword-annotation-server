const HEARTBEAT_TIMEOUT_MS = 5 * 60 * 1000;
const HEARTBEAT_LIVE_WINDOW_MS = 10 * 60 * 1000;

function escapeHtml(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function parseRepos(rawRepos) {
  if (!rawRepos) {
    return [];
  }
  try {
    const parsed = JSON.parse(rawRepos);
    return Array.isArray(parsed) ? parsed : [parsed];
  } catch {
    return [rawRepos];
  }
}

async function expireStaleHeartbeats(env) {
  const cutoff = new Date(Date.now() - HEARTBEAT_TIMEOUT_MS).toISOString();
  await env.dynaword_webhooks.prepare(
    "UPDATE heartbeats SET status = 'offline' WHERE status = 'pending' AND time < ?"
  ).bind(cutoff).run();
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);

    // ----------------------------------------------------
    // HEARTBEAT ROUTES
    // ----------------------------------------------------
    if (url.pathname === "/heartbeat") {
      if (request.method === "GET") {
        try {
          await expireStaleHeartbeats(env);

          const lastLive = await env.dynaword_webhooks.prepare(
            "SELECT time, repos FROM heartbeats WHERE status = 'live' ORDER BY time DESC LIMIT 1"
          ).first();

          const lastLiveMs = lastLive ? Date.parse(lastLive.time) : NaN;
          const isLive = Number.isFinite(lastLiveMs) && Date.now() - lastLiveMs < HEARTBEAT_LIVE_WINDOW_MS; // status = live if lastLive is less than 10 mins old
          const status = isLive ? "live" : "offline";
          const lastLiveTime = lastLive ? lastLive.time : "Never";
          const repos = parseRepos(lastLive?.repos);
          const reposText = repos.length ? repos.map(escapeHtml).join(", ") : "None";

          const html = `
          <!doctype html>
          <html lang="en">
          <head>
            <style>
            body {
              font-family: Helvetica, Arial;
              font-size: 2rem;
            }
            div {
              padding: 2rem;
              width: 800px;
              margin: 0, auto;
            }
            </style>
            <meta charset="utf-8">
            <title>Dynaword Agent Status</title>
          </head>
          <body>
            <div>
              <h1>Dynaword Agent</h1>
              <p>Status: <strong>${escapeHtml(status)}</strong></p>
              <p>Last live heartbeat: ${escapeHtml(lastLiveTime)}</p>
              <p>Monitored repos: ${reposText}</p>
            <div>
          </body>
          </html>`;

          return new Response(html, {
            status: 200,
            headers: { "Content-Type": "text/html; charset=utf-8" },
          });
        } catch (error) {
          console.error("Heartbeat read error:", error);
          return new Response("Internal Server Error", { status: 500 });
        }
      }

      if (request.method === "PATCH" || request.method === "POST") {
        if (request.headers.get("X-Webhook-Secret") !== env.WEBHOOK_SECRET) {
          return new Response("Unauthorized", { status: 401 });
        }

        try {
          await expireStaleHeartbeats(env);

          const body = await request.json().catch(() => ({}));
          const reposValue = Array.isArray(body.repos)
            ? JSON.stringify(body.repos)
            : typeof body.repos === "string"
              ? body.repos
              : JSON.stringify([]);

          const latest = await env.dynaword_webhooks.prepare(
            "SELECT id, status FROM heartbeats ORDER BY id DESC LIMIT 1"
          ).first();

          if (!latest) {
            return new Response(
              JSON.stringify({ success: false, error: "No heartbeat record found" }),
              { status: 404, headers: { "Content-Type": "application/json" } }
            );
          }

          if (latest.status === "offline") {
            return new Response(
              JSON.stringify({ success: false, error: "Latest heartbeat already expired (offline)", id: latest.id }),
              { status: 409, headers: { "Content-Type": "application/json" } }
            );
          }

          await env.dynaword_webhooks.prepare(
            "UPDATE heartbeats SET status = 'live', repos = ? WHERE id = ?"
          ).bind(reposValue, latest.id).run();

          return new Response(
            JSON.stringify({ success: true, id: latest.id }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          );
        } catch (error) {
          console.error("Heartbeat update error:", error);
          return new Response("Internal Server Error", { status: 500 });
        }
      }

      return new Response("Method Not Allowed", { status: 405 });
    }

    // ----------------------------------------------------
    // ROUTE 1: GET (used to poll pending tasks)
    // ----------------------------------------------------
    if (request.method === "GET") {
      if (request.headers.get("X-Webhook-Secret") !== env.WEBHOOK_SECRET) {
        return new Response("Unauthorized", { status: 401 });
      }

      try {
        // Fetch up to 50 pending webhooks
        const { results } = await env.dynaword_webhooks.prepare(
          "SELECT * FROM webhooks WHERE status = 'pending' ORDER BY created_at ASC LIMIT 50"
        ).all();

        return new Response(JSON.stringify(results), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      } catch (error) {
        console.error("Database read error:", error);
        return new Response("Internal Server Error", { status: 500 });
      }
    }

    // ----------------------------------------------------
    // ROUTE 2: POST (HF webhook)
    // ----------------------------------------------------
    if (request.method === "POST") {
      if (request.headers.get("X-Webhook-Secret") !== env.WEBHOOK_SECRET) {
        return new Response("Unauthorized", { status: 401 });
      }

      try {
        const payload = await request.json();
        console.log("Received webhook payload:", payload);

        // store in D1 database
        await env.dynaword_webhooks.prepare(
          "INSERT INTO webhooks (payload, created_at, status) VALUES (?, ?, ?)"
        ).bind(JSON.stringify(payload), new Date().toISOString(), 'pending').run();

        return new Response(JSON.stringify({ success: true }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      } catch (error) {
        console.error("Failed to parse webhook:", error);
        return new Response("Bad Request", { status: 400 });
      }
    }

    // ----------------------------------------------------
    // ROUTE 3: PATCH (mark task as completed)
    // ----------------------------------------------------
    if (request.method === "PATCH") {
      if (request.headers.get("X-Webhook-Secret") !== env.WEBHOOK_SECRET) {
        return new Response("Unauthorized", { status: 401 });
      }

      try {
        const body = await request.json();
        // Expecting { ids: [1, 2, 3] }
        if (!body.ids || !Array.isArray(body.ids) || body.ids.length === 0) {
          return new Response("Bad Request: missing ids array", { status: 400 });
        }

        const placeholders = body.ids.map(() => "?").join(",");
        await env.dynaword_webhooks.prepare(
          `UPDATE webhooks SET status = 'completed' WHERE id IN (${placeholders})`
        ).bind(...body.ids).run();

        return new Response(JSON.stringify({ success: true }), { status: 200 });
      } catch (error) {
        console.error("Update error:", error);
        return new Response("Internal Server Error", { status: 500 });
      }
    }

    // If it's not GET, POST, or PATCH
    return new Response("Method Not Allowed", { status: 405 });
  },

  // ----------------------------------------------------
  // CRON TRIGGER: Creates heartbeats & cleans up old rows
  // ----------------------------------------------------
  async scheduled(event, env, ctx) {
    if (event.cron === "*/5 * * * *") {
      console.log("Creating heartbeat record...");
      try {
        await expireStaleHeartbeats(env);
        await env.dynaword_webhooks.prepare(
          "INSERT INTO heartbeats (time, status, repos) VALUES (?, ?, ?)"
        ).bind(new Date().toISOString(), "pending", null).run();
        console.log("Heartbeat record created.");
      } catch (error) {
        console.error("Failed to create heartbeat record:", error);
      }
      return;
    }

    console.log("Running scheduled database cleanup...");
    try {
      // Delete rows that are older than 7 days
      await env.dynaword_webhooks.prepare(
        "DELETE FROM webhooks WHERE created_at < datetime('now', '-7 days')"
      ).run();
      await env.dynaword_webhooks.prepare(
        "DELETE FROM heartbeats WHERE time < datetime('now', '-7 days')"
      ).run();
      console.log("Cleanup successful.");
    } catch (error) {
      console.error("Failed to run scheduled cleanup:", error);
    }
  },
};
