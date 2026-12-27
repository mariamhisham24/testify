const express = require("express");
const path = require("path");

const app = express();
const PORT = process.env.PORT || 3001;

app.use(express.json());
// Bug 22 (seeded 2026-12-26): session cookie without HttpOnly /
// SameSite flags. Bug 21: no security headers are set anywhere.
app.use((_req, res, next) => {
  res.setHeader("Set-Cookie", "session=demo-session; Path=/");
  next();
});
// Bug 23 (seeded): fake API key shipped in public JavaScript.
app.get("/public-config.js", (_req, res) => {
  res.type("application/javascript").send(
    'window.__STORE_CONFIG__ = { api_key: "demo_fake_key_1234567890abcd" };'
  );
});
app.use(express.static(path.join(__dirname, "public")));

// In-memory store for benchmark verification
const orders = [];
let activeLoadRequests = 0;
const LOAD_CONCURRENCY_LIMIT = Number(process.env.LOAD_CONCURRENCY_LIMIT || 10);

const PRODUCTS = [
  { id: 1, name: "Obsidian Mechanical Keyboard", nameAr: "لوحة مفاتيح ميكانيكية احترافية فائقة السرعة", price: 120 },
  { id: 2, name: "Precision Wireless Mouse", nameAr: "فأرة لاسلكية دقيقة للألعاب والبرمجة", price: 65 },
  { id: 3, name: "4K USB-C Developer Monitor", nameAr: "شاشة مطورين فائقة الدقة 4K مع منفذ USB-C", price: 450 },
];

app.get("/health", (_req, res) => {
  res.json({ status: "ok", service: "testify-broken-store", ordersCount: orders.length });
});

app.get("/api/products", (_req, res) => {
  res.json({ products: PRODUCTS });
});

// Bug 8: Search endpoint (can be slow under throttling/network issues)
app.get("/api/search", async (req, res) => {
  const q = String(req.query.q || "").toLowerCase().trim();
  const delayMs = Number(req.query.delay || 150);
  await new Promise((r) => setTimeout(r, delayMs));
  const matches = PRODUCTS.filter(
    (p) => p.name.toLowerCase().includes(q) || p.nameAr.includes(q)
  );
  res.json({ query: q, results: matches });
});

// Bug 1: Double-Submit Race Condition (no idempotency check, no lock)
app.post("/api/orders", async (req, res) => {
  const { items = [], total = 0 } = req.body || {};
  await new Promise((r) => setTimeout(r, 80));
  const order = {
    id: `ORD-${Date.now()}-${Math.floor(Math.random() * 1000)}`,
    items,
    total,
    createdAt: new Date().toISOString(),
  };
  orders.push(order);
  res.status(201).json({ ok: true, order, totalOrders: orders.length });
});

app.get("/api/orders", (_req, res) => {
  res.json({ orders });
});

app.post("/api/orders/reset", (_req, res) => {
  orders.length = 0;
  res.json({ ok: true });
});

// Bug 10: Simulated Load Bottleneck (>5% error rate past concurrency threshold)
app.get("/api/heavy-catalog", async (_req, res) => {
  activeLoadRequests += 1;
  try {
    const current = activeLoadRequests;
    const baseDelay = current > LOAD_CONCURRENCY_LIMIT ? 320 : 80;
    await new Promise((r) => setTimeout(r, baseDelay));

    if (current > LOAD_CONCURRENCY_LIMIT) {
      // Deterministic >5% error rate above threshold
      return res.status(503).json({
        error: "Service overloaded",
        activeRequests: current,
        limit: LOAD_CONCURRENCY_LIMIT,
      });
    }
    return res.json({ ok: true, activeRequests: current, products: PRODUCTS });
  } finally {
    activeLoadRequests = Math.max(0, activeLoadRequests - 1);
  }
});

// Bug 18: reviews endpoint (normal 200; the client crashes on 500)
app.get("/api/reviews", (_req, res) => {
  res.json({ reviews: [{ author: "Sara", text: "Great keyboard" }] });
});

app.get("/checkout", (_req, res) => {
  res.sendFile(path.join(__dirname, "public", "checkout.html"));
});

app.listen(PORT, () => {
  console.log(`Testify Broken Store running on http://localhost:${PORT}`);
});
