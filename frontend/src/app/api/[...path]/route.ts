// Runtime proxy: browser -> Next.js /api/* -> backend. BACKEND_URL is read at request time,
// so the same build works locally and in Docker. No secrets pass through here.
import type { NextRequest } from "next/server";

const HOP_BY_HOP = new Set(["connection", "keep-alive", "transfer-encoding", "upgrade", "host", "content-length"]);

// Changes (settings, alerts, deletes) may only come from this app's own pages, so another website
// open in the same browser cannot silently change e.g. where alert emails go.
function crossSite(req: NextRequest): boolean {
  if (["GET", "HEAD"].includes(req.method)) return false;
  if (req.headers.get("sec-fetch-site") === "cross-site") return true;
  const origin = req.headers.get("origin");
  if (!origin) return false;
  try {
    return new URL(origin).host !== req.headers.get("host");
  } catch {
    return true;
  }
}

async function proxy(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  if (crossSite(req)) return Response.json({ detail: "Cross-site request blocked." }, { status: 403 });
  const { path } = await ctx.params;
  const backend = (process.env.BACKEND_URL ?? "http://localhost:8000").replace(/\/$/, "");
  const target = `${backend}/api/${path.map(encodeURIComponent).join("/")}${req.nextUrl.search}`;
  const headers = new Headers();
  req.headers.forEach((v, k) => {
    if (!HOP_BY_HOP.has(k.toLowerCase())) headers.set(k, v);
  });
  const hasBody = !["GET", "HEAD"].includes(req.method);
  try {
    const res = await fetch(target, {
      method: req.method,
      headers,
      body: hasBody ? await req.arrayBuffer() : undefined,
      cache: "no-store",
      redirect: "manual",
    });
    const out = new Headers();
    res.headers.forEach((v, k) => {
      if (!HOP_BY_HOP.has(k.toLowerCase()) && k.toLowerCase() !== "content-encoding") out.set(k, v);
    });
    return new Response(res.status === 204 ? null : await res.arrayBuffer(), { status: res.status, headers: out });
  } catch {
    return Response.json({ detail: "The tracker backend is unreachable." }, { status: 502 });
  }
}

export { proxy as GET, proxy as POST, proxy as PATCH, proxy as PUT, proxy as DELETE };
