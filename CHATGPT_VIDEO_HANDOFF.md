# ChatGPT Handoff — Testify Motion Video

Mariam wants YOU (ChatGPT) to make this video. Read this brief fully, then produce the final MP4. Do not ask for API keys, passwords, or payment. Do not push to GitHub or deploy anything — video only.

## Deliverable
- File: `testify-motion-chatgpt.mp4` in this project folder (`testfiy\`)
- 1920x1080 horizontal, ~40-50 seconds, English voiceover + English captions
- Motion graphics with elements actually moving every frame — NOT static images with zoom, NOT a presentation, NOT live website capture, NOT Blender

## Voice — critical
- Enthusiastic, energetic, hype tone — like a product launch narrator, NOT flat reading
- Fast, engaging pace; short punchy lines; music-driven cuts
- Audible electronic music bed under the voice the whole video (duck under speech, swell between lines and at the end). Music must be clearly hearable — previous versions failed this.

## Content order
1. Hook: "We break your site before your customers do."
2. Problem: real users double-click, type garbage, flip RTL, kill the network, sprint through pages
3. Five personas attack: Double Clicker, RTL Breaker, Flaky Network, Input Fuzzer, Impatient Nav — plus clarity and security auditors (7 checks total)
4. Two modes: Safe Live (public sites, no form submission/checkout/load) vs Full Chaos (verified domains only, everything except real payment)
5. PRD — give this the biggest segment: bring your PRD, Testify tests every requirement against the live site and reports PASS / FAIL / NOT TESTED with a verbatim quote from the PRD itself. Advanced RAG + structured output.
6. Verified 2/2: every bug reproduced twice in fresh browser contexts before it reaches the report
7. Measured numbers only: 24/24 seeded bugs found, 25/25 with load, 0 false positives on a clean site, RAG hit@3 = 1.0
8. End card: Testify logo, "Break it here.", trytestify.vercel.app, 4 free scans

## Hard rules
- Do NOT say "no card required" anywhere, especially not at the end
- Real numbers only — no invented testimonials, ratings, user counts, or bug totals
- No text overlapping other text; one big headline per scene, visual center, one caption bar at the bottom
- Brand: paper white/cream background, ink black text, one lime green accent, subtle square grid
- Arabic support exists in product (EN/AR RTL report) — can mention briefly

## Assets in this project
- `frontend\public\hero-robots-new.webp` — five robots attacking a store (main visual)
- `frontend\public\` — Testify logo light/dark variants (use her original logo only)
- Reference previous attempt: `testify-motion-hype.mp4` was made by mimi (46s) — beat it: more energy, louder music, stronger PRD segment

## When done
Report: file path, duration, how music/voice were made, and confirm no "no card" line and no invented numbers.
