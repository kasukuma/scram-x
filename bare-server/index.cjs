"use strict";

const dns = require("node:dns").promises;
const http = require("node:http");
const net = require("node:net");
const ipaddr = require("ipaddr.js");
const { createBareServer } = require("@tomphttp/bare-server-node");

const HOST = process.env.HOST || "0.0.0.0";
const PORT = Number(process.env.PORT || 8081);
const BARE_PATH = "/bare/";
const MAX_ACTIVE_PER_CLIENT = 128;
const ALLOWED_ORIGINS = new Set(
  String(process.env.BARE_ALLOWED_ORIGINS || "")
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean),
);
const dnsCache = new Map();
const activeByClient = new Map();

function clientKey(req) {
  const forwarded = req.headers["x-forwarded-for"];
  if (typeof forwarded === "string" && forwarded.trim()) {
    return forwarded.split(",")[0].trim();
  }
  return req.socket.remoteAddress || "unknown";
}

function originAllowed(req) {
  const origin = req.headers.origin;
  return typeof origin === "string" && ALLOWED_ORIGINS.has(origin);
}

function isGlobalAddress(address) {
  try {
    const parsed = ipaddr.process(address);
    return parsed.range() === "unicast";
  } catch (_) {
    return false;
  }
}

function normalizedHost(hostname) {
  return String(hostname || "").replace(/^\[|\]$/g, "").replace(/\.$/, "").toLowerCase();
}

async function resolvePublic(hostname) {
  const host = normalizedHost(hostname);
  if (!host || host === "localhost" || host.endsWith(".localhost") || host.endsWith(".local") || host.endsWith(".internal")) {
    throw new Error("Blocked non-public hostname");
  }
  const literalFamily = net.isIP(host);
  if (literalFamily) {
    if (!isGlobalAddress(host)) throw new Error("Blocked non-public IP address");
    return [{ address: host, family: literalFamily }];
  }
  if (!host.includes(".")) throw new Error("Blocked single-label hostname");

  const cached = dnsCache.get(host);
  if (cached && cached.expiresAt > Date.now()) return cached.records;
  const records = await dns.lookup(host, { all: true, verbatim: true });
  if (!records.length || records.some((record) => !isGlobalAddress(record.address))) {
    dnsCache.delete(host);
    throw new Error("Destination must resolve exclusively to public/global IP addresses");
  }
  const safeRecords = records.map(({ address, family }) => ({ address, family }));
  if (dnsCache.size > 2048) dnsCache.clear();
  dnsCache.set(host, { records: safeRecords, expiresAt: Date.now() + 30_000 });
  return safeRecords;
}

function secureLookup(hostname, options, callback) {
  if (typeof options === "function") {
    callback = options;
    options = {};
  }
  const family = Number(options && options.family) || 0;
  resolvePublic(hostname)
    .then((records) => {
      const filtered = family ? records.filter((record) => record.family === family) : records;
      if (!filtered.length) throw new Error("No public address for requested IP family");
      if (options && options.all) callback(null, filtered);
      else callback(null, filtered[0].address, filtered[0].family);
    })
    .catch((error) => callback(error));
}

async function filterRemote(remote) {
  if (!(remote instanceof URL) || !["http:", "https:", "ws:", "wss:"].includes(remote.protocol)) {
    throw new Error("Only HTTP, HTTPS, WS and WSS destinations are supported");
  }
  if (remote.username || remote.password) throw new Error("Credentials in destination URLs are blocked");
  const defaultPort = remote.protocol === "http:" || remote.protocol === "ws:" ? 80 : 443;
  const port = remote.port ? Number(remote.port) : defaultPort;
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error("Invalid destination port");
  await resolvePublic(remote.hostname);
}

function reserve(req) {
  const key = clientKey(req);
  const current = activeByClient.get(key) || 0;
  if (current >= MAX_ACTIVE_PER_CLIENT) return null;
  activeByClient.set(key, current + 1);
  let released = false;
  return () => {
    if (released) return;
    released = true;
    const remaining = (activeByClient.get(key) || 1) - 1;
    if (remaining > 0) activeByClient.set(key, remaining);
    else activeByClient.delete(key);
  };
}

const bare = createBareServer(BARE_PATH, {
  blockLocal: true,
  legacySupport: false,
  logErrors: false,
  filterRemote,
  lookup: secureLookup,
  // The package limiter is request-rate based; concurrent streams are capped below.
  connectionLimiter: { maxConnectionsPerIP: 5000, windowDuration: 60, blockDuration: 10 },
});

const server = http.createServer();
server.on("request", async (req, res) => {
  if (req.url === "/healthz") {
    res.writeHead(200, { "content-type": "application/json", "cache-control": "no-store" });
    res.end(JSON.stringify({ ok: true, service: "bare-server-node", path: BARE_PATH }));
    return;
  }
  if (!originAllowed(req)) {
    res.writeHead(403, { "cache-control": "no-store" });
    res.end("Origin is not allowed");
    return;
  }
  if (!bare.shouldRoute(req)) {
    res.writeHead(404, { "cache-control": "no-store" });
    res.end("Not found");
    return;
  }
  const release = reserve(req);
  if (!release) {
    res.writeHead(429, { "cache-control": "no-store", "retry-after": "2" });
    res.end("Too many active proxy streams");
    return;
  }
  res.once("close", release);
  try {
    await bare.routeRequest(req, res);
  } catch (_) {
    if (!res.headersSent) res.writeHead(502, { "cache-control": "no-store" });
    if (!res.writableEnded) res.end("Bare request failed");
    release();
  }
});

server.on("upgrade", async (req, socket, head) => {
  if (!originAllowed(req)) {
    socket.write("HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n");
    socket.destroy();
    return;
  }
  if (!bare.shouldRoute(req)) {
    socket.write("HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n");
    socket.destroy();
    return;
  }
  const release = reserve(req);
  if (!release) {
    socket.write("HTTP/1.1 429 Too Many Requests\r\nConnection: close\r\nRetry-After: 2\r\n\r\n");
    socket.destroy();
    return;
  }
  socket.once("close", release);
  try {
    await bare.routeUpgrade(req, socket, head);
  } catch (_) {
    release();
    socket.destroy();
  }
});

server.on("clientError", (_error, socket) => {
  if (socket.writable) socket.end("HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n");
});

server.listen(PORT, HOST, () => {
  console.log(`Bare Server listening on ${HOST}:${PORT}${BARE_PATH}`);
  if (!ALLOWED_ORIGINS.size) console.warn("BARE_ALLOWED_ORIGINS is empty; all proxy requests will be denied.");
});

function shutdown() {
  bare.close();
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(1), 5000).unref();
}
process.on("SIGTERM", shutdown);
process.on("SIGINT", shutdown);
