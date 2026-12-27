"""Platform RAG knowledge seed: WCAG 2.2, Nielsen heuristics,
Arabic RTL rules, and Testify fix patterns.

Platform-owned chunks (``user_id IS NULL``, ``standards`` / ``fixes``
namespaces) that every customer report may cite — which is why users
can never write to these namespaces (see app.rag.router) and why
content stays factual and checkable: real WCAG criteria, the real
Nielsen heuristics, and fix guidance whose wording matches the
deterministic templates in app.engine.enrich, so retrieval and
template fallback tell the same story.

Seeding is an upsert keyed by (namespace, title, source): re-running
on an existing database inserts only new chunks, updates/re-embeds
changed ones, removes duplicate platform rows for a seed key, never
touches user documents, and returns rows inserted+updated (0 when
already current). The function keeps its historical name/signature
for ``POST /api/rag/seed``.
"""

from __future__ import annotations

from typing import Any, Callable

from sqlalchemy.orm import Session

from app.db.models import RagDocument
from app.rag.embeddings import embed_texts


def _c(namespace: str, title: str, source: str, content: str) -> dict:
    return {
        "namespace": namespace,
        "title": title,
        "source": source,
        "content": " ".join(content.split()),
    }


KNOWLEDGE_SEED = [
    # -- WCAG 2.2 success criteria (standards) -------------------------
    _c("standards", "WCAG 2.2 Non-text Content (1.1.1): image alt text",
       "WCAG 2.2 SC 1.1.1",
       """Every informative image needs a text alternative (image alt
       text) describing its purpose, e.g. alt="Obsidian mechanical
       keyboard, top view". Decorative images get empty alt="" plus
       aria-hidden="true" so screen readers skip them. Icon-only
       buttons need an accessible name (aria-label) saying what they
       do, never the icon's file name. Fix: audit img tags missing
       alt, write purpose-based alt text, never "image of" or keyword
       stuffing."""),
    _c("standards", "WCAG 2.2 Info and Relationships (1.3.1): headings, labels, structure",
       "WCAG 2.2 SC 1.3.1",
       """Information conveyed visually must exist programmatically:
       one h1 naming the page topic, headings in order without
       skipping levels for looks, form fields with a real <label
       for="..."> (placeholder text is not a label), lists as lists,
       tables with header cells. Fix: semantic HTML first (header,
       nav, main, h1-h6, label, button); add ARIA only where native
       semantics cannot express the widget."""),
    _c("standards", "WCAG 2.2 Use of Color (1.4.1): never color alone",
       "WCAG 2.2 SC 1.4.1",
       """Color must not be the only way information is conveyed: an
       error field needs text/icon in addition to a red border, a
       required field more than a red asterisk, links in paragraphs
       an underline or another non-color cue. Fix: pair every color
       signal with text, icon, underline, or pattern so color-blind
       and grayscale users get the same information."""),
    _c("standards", "WCAG 2.2 Contrast Minimum (1.4.3)",
       "WCAG 2.2 SC 1.4.3",
       """Text and images of text must have a contrast ratio of at
       least 4.5:1 against their background (or 3:1 for large text
       >= 18pt / 14pt bold). Low contrast copy like light gray on
       light gray fails accessibility. Fix: darken the text or
       lighten the background until the ratio passes (e.g. #1f2937 on
       #ffffff is 14.7:1), verify with a contrast checker, and check
       placeholder, disabled, and hover states too."""),
    _c("standards", "WCAG 2.2 Resize Text (1.4.4) and Reflow (1.4.10): no horizontal overflow",
       "WCAG 2.2 SC 1.4.10",
       """Content must reflow without horizontal scrolling at a
       320px-wide viewport (400% zoom): no fixed pixel widths wider
       than the screen, no unbreakable white-space: nowrap on cards,
       images/tables constrained with max-width: 100%. Text must
       survive 200% resize without clipping. Fix: fluid layouts,
       box-sizing: border-box, minmax()/flex-wrap grids; test at
       390px and 320px including Arabic RTL pages, where long words
       overflow first."""),
    _c("standards", "WCAG 2.2 Non-text Contrast (1.4.11): UI components and focus indicators",
       "WCAG 2.2 SC 1.4.11",
       """Essential UI boundaries need 3:1 contrast against adjacent
       colors: input borders, button outlines, toggle states, chart
       lines, keyboard focus indicator. A pale gray input border on
       white fails even when label text passes 1.4.3. Fix: darken
       component borders to at least 3:1 (e.g. #6b7280 on white) and
       give focus a visible 2px outline with offset."""),
    _c("standards", "WCAG 2.2 Keyboard (2.1.1): everything operable without a mouse",
       "WCAG 2.2 SC 2.1.1",
       """All functionality must be keyboard operable: menus, dialogs,
       carousels, custom dropdowns, click handlers on divs. Fix:
       native <button>/<a> elements are focusable and Enter/Space
       activated for free; custom widgets need tabindex="0", key
       handlers (Enter/Space/Escape/arrows), focus trapped in modal
       dialogs and returned to the trigger on close. Never tabindex
       above 0."""),
    _c("standards", "WCAG 2.2 Link Purpose (2.4.4): no vague 'click here' labels",
       "WCAG 2.2 SC 2.4.4",
       """Vague button and link labels such as 'Click Here', 'Submit',
       'More', 'OK' fail: purpose must be clear from label plus
       context. Fix: label the outcome with a clear CTA verb and
       object — 'Download the pricing guide (PDF)', 'Pay 450 EGP',
       'Delete this address' — and make repeated links to different
       places read differently; screen-reader users list links out of
       context."""),
    _c("standards", "WCAG 2.2 Headings and Labels (2.4.6): descriptive headings and labels",
       "WCAG 2.2 SC 2.4.6",
       """Headings and form labels must describe topic or purpose. No
       h1 heading, or 'Welcome' above a checkout form, leaves
       screen-reader and search users guessing. Fix: exactly one h1
       naming the page's main topic ('Developer Gear Store',
       'Checkout'), section headings summarizing what follows, field
       labels naming the expected input including format ('Phone
       (01xxxxxxxxx)')."""),
    _c("standards", "WCAG 2.2 Focus Visible (2.4.7): never remove the focus outline",
       "WCAG 2.2 SC 2.4.7",
       """Keyboard focus must be visible on every interactive element;
       outline: none without replacement makes keyboard navigation
       invisible. Fix: :focus-visible with a clear outline (2px
       solid, offset 2px, 3:1 contrast per 1.4.11) on links,
       buttons, inputs, custom widgets; keep mouse focus subtle via
       :focus-visible rather than removing focus styles entirely."""),
    _c("standards", "WCAG 2.2 Label in Name (2.5.3): visible label inside accessible name",
       "WCAG 2.2 SC 2.5.3",
       """For controls with visible text, the accessible name must
       contain that text so voice-control users can say what they
       see. A button reading 'Pay now' with aria-label="submit-order"
       breaks voice control. Fix: prefer visible text as the
       accessible name; append context ('Pay now, total 450 EGP')
       instead of replacing the label."""),
    _c("standards", "WCAG 2.2 Target Size Minimum (2.5.8): tap targets at least 24px, aim 44px",
       "WCAG 2.2 SC 2.5.8",
       """Tap target size on mobile: interactive targets need at
       least 24x24 CSS px (WCAG 2.2 AA 2.5.8); Apple HIG 44pt /
       Material 48dp is the practical bar for primary controls. Tiny
       icon buttons and packed links cause mis-taps. Fix: min-height:
       44px, padding 12px 16px on buttons/inputs under 480px —
       padding grows the touch target without growing text — and
       space adjacent targets at least 8px apart."""),
    _c("standards", "WCAG 2.2 Error Identification (3.3.1): say what is wrong, in text",
       "WCAG 2.2 SC 3.3.1",
       """Form validation errors must be identified in text next to
       the field, not only by color or a generic 'invalid input'
       banner. Invalid input passing validation silently, or a submit
       that does nothing, leaves users stuck. Fix: validate on input
       and submit, specific message ('Enter a valid email, e.g.
       name@example.com') linked with aria-describedby,
       aria-invalid="true", focus to first error, re-validate
       server-side."""),
    _c("standards", "WCAG 2.2 Labels or Instructions (3.3.2): every field labelled",
       "WCAG 2.2 SC 3.3.2",
       """Every form field needs a visible, programmatic label and
       format instructions before entry. Unlabeled fields with only
       placeholder text fail: placeholder vanishes while typing and
       is not an accessible name. Fix: <label for="qty">Quantity
       </label> with <input id="qty" type="number" min="1">,
       persistent hints for formats (dates, phone, coupon rules),
       required marked in text, not color alone."""),
    _c("standards", "WCAG 2.2 Error Suggestion (3.3.3): suggest the correction",
       "WCAG 2.2 SC 3.3.3",
       """When an input error is detected and a correction is known,
       suggest it: 'Did you mean name@gmail.com?', accepted date
       format with an example, 'Quantity must be at least 1'. Fix:
       pair each validation rule with a human correction message,
       preserve entered values after a failed submit (never clear the
       form), keep suggestions in text associated with the field."""),
    _c("standards", "WCAG 2.2 Name Role Value (4.1.2): custom widgets expose state",
       "WCAG 2.2 SC 4.1.2",
       """Custom components must expose name, role, and state: a div
       toggle needs role="switch" and aria-checked that updates;
       tabs/accordions/menus need aria-expanded/selected kept in
       sync. Fix: prefer native elements (button, select, checkbox)
       with built-in name/role/value; custom widgets need the full
       ARIA pattern including keyboard support, not just the role."""),
    # -- Nielsen's 10 heuristics (standards) ----------------------------
    _c("standards", "Nielsen Heuristic #1: Visibility of System Status",
       "Nielsen Usability Heuristics",
       """Keep users informed: loading spinners that resolve, progress
       on multi-step flows, confirmation after saving, visible result
       for every click. A dead button, stuck loading state, or blank
       screen breaks this. Fix: observable feedback within ~100ms
       (state change, spinner, message), progress for long
       operations, retryable error instead of silence on failure."""),
    _c("standards", "Nielsen Heuristic #2: Match Between System and the Real World",
       "Nielsen Usability Heuristics",
       """Use the user's language and real-world conventions, not
       internal jargon: 'Your cart is empty' beats '0 line items';
       dates, currency (EGP), phone formats follow local convention.
       Vague labels like 'Submit' fail here too — say what happens in
       the user's words ('Place order', 'Book appointment'). Fix:
       name actions by real-world outcome, order information as users
       expect."""),
    _c("standards", "Nielsen Heuristic #3: User Control and Freedom",
       "Nielsen Usability Heuristics",
       """Users need an emergency exit: cancel a dialog, undo a
       delete, go back without losing entered data, remove a cart
       item. Trapping users, clearing a form on error, or a back
       button corrupting state violates this. Fix: confirm
       destructive actions, offer undo, preserve form input across
       navigation and failed submits, Escape/back always safe."""),
    _c("standards", "Nielsen Heuristic #4: Consistency and Standards / Clear CTAs",
       "Nielsen Usability Heuristics",
       """Avoid vague button labels such as 'Click Here' or 'Submit'.
       Use specific action verbs describing the outcome, and
       eliminate duplicate/redundant CTAs competing for the same
       action in the same viewport. Same action, same look and words
       everywhere: one primary CTA style, consistent placement
       (including mirrored placement in RTL), platform conventions
       for back/search/cart icons."""),
    _c("standards", "Nielsen Heuristic #5: Error Prevention",
       "Nielsen Usability Heuristics",
       """Prevent errors before users make them: constrain inputs
       (quantity min=1, date pickers, formatted phone), disable
       invalid actions with an explanation, confirm irreversible
       actions, make double-submit impossible (disable while
       submitting plus server idempotency key). Negative quantities,
       duplicate orders, corrupted totals are error-prevention
       failures. Validate client for speed, server for truth; never
       trust client totals."""),
    _c("standards", "Nielsen Heuristic #6: Recognition Rather Than Recall",
       "Nielsen Usability Heuristics",
       """Make options, actions, and context visible instead of
       forcing memory: cart contents at checkout, filters with active
       state visible, icons labelled with text, recently viewed
       items. Hidden gestures and icon-only toolbars tax memory. Fix:
       persistent navigation, visible selected states, breadcrumbs,
       summaries of prior steps in multi-step flows."""),
    _c("standards", "Nielsen Heuristic #7: Flexibility and Efficiency of Use",
       "Nielsen Usability Heuristics",
       """Serve novices and experts: search with filters/sorting,
       keyboard shortcuts, saved addresses/payment, one-tap reorder,
       sensible defaults. Forcing returning users through the novice
       flow wastes time. Fix: accelerators invisible to beginners —
       autocomplete attributes (email, tel, street-address) are the
       cheapest win — plus bulk actions where lists are managed."""),
    _c("standards", "Nielsen Heuristic #8: Aesthetic and Minimalist Design",
       "Nielsen Usability Heuristics",
       """Every extra element competes with the relevant ones:
       duplicate CTAs, competing banners, a hero with three calls to
       action, decorative clutter weakening visual hierarchy. Fix:
       one primary action per viewport, demote/remove duplicate CTAs,
       generous spacing around the main message, cut copy until each
       screen answers one question. Minimal means nothing fights the
       main task."""),
    _c("standards", "Nielsen Heuristic #9: Help Users Recognize, Diagnose, and Recover from Errors",
       "Nielsen Usability Heuristics",
       """Plain-language errors stating problem and fix: 'That coupon
       expired on 1 Dec — remove it or enter another code', not
       'Error 422'. Blank screens, console-only failures, NaN totals
       give nothing to recover with. Fix: specific message near the
       cause, concrete next step (retry/edit/contact), preserved
       input, working path back — an error page with navigation beats
       a dead end."""),
    _c("standards", "Nielsen Heuristic #10: Help and Documentation",
       "Nielsen Usability Heuristics",
       """Searchable help at the point of confusion: password rules
       before typing, delivery-fee explanation at checkout, FAQs in
       user language, support contact findable in one tap. Fix:
       inline microcopy first, then help organized by user tasks
       ('Track my order') not internal feature names, in the user's
       language including Arabic."""),
    # -- Arabic RTL rules (standards) -----------------------------------
    _c("standards", "Arabic RTL UX & Mobile Overflow Prevention",
       "Arabic RTL UX Guidelines",
       """In RTL layouts (dir='rtl'), never use fixed pixel widths
       wider than mobile viewports (390px) or unbreakable
       white-space: nowrap on product cards. Use CSS logical
       properties (margin-inline-start, padding-inline-end,
       inset-inline-start, text-align: start) and max-width: 100% so
       layout mirrors instead of overflowing. Test Arabic pages at
       390px/320px: long Arabic words and prices overflow first."""),
    _c("standards", "Arabic RTL: declare lang and dir on the html element",
       "Arabic RTL UX Guidelines",
       """Arabic pages must declare <html lang="ar" dir="rtl">
       (English lang="en" dir="ltr") so browsers, screen readers, and
       CSS agree on direction; Arabic text without dir=rtl breaks
       punctuation placement, list order, and mirroring. Fix: set
       lang/dir server-side from locale, never guess from content,
       dir="auto" on user-generated blocks of unknown language."""),
    _c("standards", "Arabic RTL mirroring: what flips and what must not",
       "Arabic RTL UX Guidelines",
       """Mirror layout, navigation order, progress bars, back/forward
       arrows, directional icons (send, reply, chevrons) in RTL. Do
       NOT mirror media playback controls, clocks, time-axis charts,
       logos, phone numbers, photographs. Fix: logical properties so
       mirroring is automatic, flip directional icons with
       transform: scaleX(-1) under [dir="rtl"], explicitly exempt
       non-directional assets."""),
    _c("standards", "Arabic RTL bidi: numbers, prices, and phone numbers",
       "Arabic RTL UX Guidelines",
       """Embedded LTR runs inside Arabic text — prices (450 EGP),
       phone numbers, order ids, emails, percentages — reorder
       visually without bidi isolation. Fix: wrap each in <bdi> or
       unicode-bidi: isolate, dir="ltr" on phone/email/OTP inputs
       with RTL labels, one consistent digit system, and test strings
       like 'الإجمالي 450 جنيه (شامل الشحن)' for scrambled
       punctuation before shipping."""),
    _c("standards", "Arabic typography: fonts, line height, and numerals",
       "Arabic RTL UX Guidelines",
       """Arabic needs a font with proper coverage (IBM Plex Sans
       Arabic, Cairo, Tajawal), line-height 1.7-1.9 for
       ascenders/diacritics, no letter-spacing (breaks letter
       joining), no uppercase transforms. Fix: load the Arabic subset
       with font-display: swap, per-script line-height, no fixed
       heights truncating Arabic, numerals/prices in one consistent
       digit system product-wide."""),
    _c("standards", "Arabic RTL forms: alignment, inputs, and validation messages",
       "Arabic RTL UX Guidelines",
       """RTL forms align labels/inputs to the start (right), but
       email, phone, password, URL, card-number fields stay LTR
       inside with text-align: left. Validation messages in Arabic
       next to the field, required/error markers at the start edge,
       primary submit following mirrored action order. Fix: per-field
       dir attributes, logical CSS properties, Arabic error copy
       written for users, not translated error codes."""),
    # -- Fix patterns (fixes) -------------------------------------------
    _c("fixes", "Preventing Double-Submit Race Conditions in React/Next.js",
       "Testify Fix Pattern #1",
       """Disable the submit button immediately while isSubmitting is
       true, and enforce an idempotency key header on the backend
       POST /api/orders endpoint so rapid double-clicks never create
       duplicate orders. Client: submitting flag + disabled button
       reset in finally. Server: store the Idempotency-Key, return
       the original order for a repeat POST with the same key. Either
       layer alone still races — ship both."""),
    _c("fixes", "Validating Positive Cart Quantities on Client & Server",
       "Testify Fix Pattern #2",
       """Enforce min={1} on quantity inputs and validate quantity
       >= 1 with Pydantic (Field(ge=1)) on the backend before
       computing totals. Negative quantity validation also caps
       absurd quantities, rejects non-integers, and recomputes the
       cart total server-side from validated quantities and catalog
       prices — never trust a client-sent total. Correction in text:
       'Quantity must be at least 1'."""),
    _c("fixes", "Handling Slow Network & Timeouts Gracefully",
       "Testify Fix Pattern #3",
       """Wrap fetch calls with AbortController timeout and
       try/catch/finally so loading spinners always clear and users
       see a retryable error state under 3G throttling or network
       drops. Every loading state needs a timeout (e.g. 8s), an error
       path with retry, and a finally clearing the spinner; stuck
       loading with no way out is a bug, not a slow page. Skeleton
       screens for perceived speed."""),
    _c("fixes", "Dead Button Fix: every control must do something observable",
       "Testify Fix Pattern #4",
       """A dead button (no handler, click does nothing, no feedback)
       destroys trust. Fix: handler acts, navigates, or explains why
       not yet ('Enter a code first', 'Sold out'); pending state
       during async work, result message after. Feature not ready?
       Remove or visibly disable with a reason — never ship a
       clickable-looking element that silently ignores clicks. Audit
       with a click test on every button/link."""),
    _c("fixes", "Corrupted Cart State Fix: NaN totals and stale state after navigation",
       "Testify Fix Pattern #5",
       """Corrupted cart state (NaN total, undefined prices, wrong
       totals after navigation) comes from persisting computed values
       and trusting restored state. Fix: derive totals from source
       items every render with Number(...) || 0 guards, validate
       localStorage/history shape before trusting it (fall back to
       clean state), version persisted schemas, recompute totals
       server-side at checkout."""),
    _c("fixes", "Load Bottleneck Fix: breaking point, p95 latency, and error rate",
       "Testify Fix Pattern #6",
       """When load testing finds a breaking point (p95 latency
       exploding, error rate rising past a few concurrent users),
       profile before scaling hardware: N+1 queries, missing database
       indexes, unpaginated list endpoints, synchronous work in the
       request path, no caching. Fix: paginate, index filtered/sorted
       columns, cache hot reads, queue email/image work, size
       connection pools deliberately, re-test the same ramp to prove
       the breaking point moved."""),
    _c("fixes", "Small Tap Target Fix: 44px touch targets on mobile",
       "Testify Fix Pattern #7",
       """Tap targets under ~44px on mobile (icon buttons, quantity
       steppers, close X, footer links) cause mis-taps. Fix:
       min-height/min-width 44px with padding on buttons/inputs/
       selects under 480px; enlarge hit area via padding or
       pseudo-element without enlarging the icon; at least 8px
       between adjacent targets; verify at 390px with real thumbs."""),
    _c("fixes", "Low Contrast Fix: reach 4.5:1 without wrecking the design",
       "Testify Fix Pattern #8",
       """Darken foreground or lighten background until body text
       reaches 4.5:1 (3:1 large): light gray #9ca3af on white
       (2.5:1) becomes #4b5563 (7.5:1), same hierarchy. Check
       placeholders, muted captions, disabled states, text over
       images (add a scrim), hover/focus states. Encode passing pairs
       as design tokens so regressions show in review."""),
    _c("fixes", "Vague Label Fix: label the outcome, not the gesture",
       "Testify Fix Pattern #9",
       """Replace vague labels ('Click Here', 'Submit', 'OK', 'More')
       with outcome labels: 'Download the pricing guide (PDF)',
       'Place order — 450 EGP', 'Delete address'. One primary CTA per
       viewport; demote duplicate CTAs competing for the same action.
       Destructive actions name the object. Arabic: same verb+object
       clarity ('تأكيد الطلب'), not a bare 'موافق'."""),
    _c("fixes", "Missing H1 and Viewport Meta Fix",
       "Testify Fix Pattern #10",
       """No h1 heading hurts screen-reader navigation and search;
       missing meta viewport makes phones render desktop layout
       shrunk to fit. Fix: one <h1> naming the page topic (style
       freely, don't skip heading levels for looks) and <meta
       name="viewport" content="width=device-width, initial-scale=1">
       in every head. Put both in the base template plus a CI check
       so new pages cannot regress."""),
    _c("fixes", "Console Errors and Uncaught JS Errors on Page Load Fix",
       "Testify Fix Pattern #11",
       """Console errors on page load usually mean a failed request,
       missing element, or broken third-party script; an uncaught
       JavaScript error can stop every script after it. Fix the
       cause, don't silence the log: guard optional features (if (el)
       initWidget(el)), try/catch third-party inits with a
       user-visible fallback, window error reporting to telemetry, CI
       smoke tests failing on new console errors."""),
    _c("fixes", "Blank Screen Fix: route changes must render something",
       "Testify Fix Pattern #12",
       """Blank screen after navigation: async render raced, route
       component threw, or data never arrived. Fix: every route
       renders content, a loading skeleton, or an error with retry
       and a way back; navigation token guarding async renders so
       stale responses cannot overwrite the current page; error
       boundary per route so one widget never blanks the screen."""),
    _c("fixes", "Unhandled Network Error Fix: no fetch without a catch",
       "Testify Fix Pattern #13",
       """Unhandled fetch errors leave spinners forever or fail
       silently in the console. Fix: try/catch on every request, HTTP
       status check (fetch does not reject on 404/500),
       user-visible retryable message ('Something went wrong loading
       this. Retry?'), offline detection where it matters. Empty
       results ('No products match') are not errors — different copy,
       different next step."""),
    _c("fixes", "Failed Asset Fix: 404 images, scripts, and stylesheets",
       "Testify Fix Pattern #14",
       """Assets failing to load (404/5xx images, scripts, CSS) mean
       moved files, wrong paths, incomplete deploy; missing
       stylesheet/script breaks layout and interactions. Fix: correct
       path or restore file, hashed asset names with deploy manifest,
       CI link/asset check, images with width/height against layout
       shift and alt text so a failed image still communicates."""),
    _c("fixes", "Duplicate CTA Fix: one primary action per viewport",
       "Testify Fix Pattern #15",
       """Duplicate CTAs competing in one viewport (two 'Sign up'
       buttons, sticky bar plus hero plus popup) split attention and
       clicks. Fix: strongest instance stays the single primary
       action, repeats demoted to text links or removed, sticky
       header/footer must not reintroduce a second primary button
       over mobile content. Measure click share before/after if
       analytics exist."""),
    _c("fixes", "Unlabeled Field Fix: programmatic labels for every input",
       "Testify Fix Pattern #16",
       """Unlabeled form fields (placeholder-only, icon-only, nearby
       div that is not a label) fail screen readers and voice
       control. Fix: <label for="email">Email</label> paired by id,
       persistent format hints, autocomplete attributes (email, tel,
       name, street-address), error text via aria-describedby.
       Placeholder is an example, never the label."""),
    _c("fixes", "Invalid Input Fix: validate on client and server, keep user data",
       "Testify Fix Pattern #17",
       """Invalid input passing validation (bad emails, negative
       amounts, past dates, oversized text) must be caught twice:
       client for instant specific feedback, server because client
       checks are bypassable. Fix: shared rules, per-field messages
       with corrections, focus to first error, entered values
       preserved, server responses naming offending fields instead of
       a bare 422."""),
    _c("fixes", "Search and Empty-State Fix: no results is not an error",
       "Testify Fix Pattern #18",
       """Search/filter needs three states: results, genuine empty
       state ('No products match "xyz" — clear filters or browse
       categories' with working reset), error with retry. Blank area
       or endless spinner for zero results reads as broken. Fix:
       empty state echoing the query, suggested alternatives, one-tap
       filter clearing, search box editable throughout."""),
    _c("fixes", "Optimistic UI Rollback Fix: failed actions must visibly revert",
       "Testify Fix Pattern #19",
       """Optimistic updates (cart count, like, toggle) failing on
       the server but staying changed on screen corrupt trust and
       state. Fix: keep previous value, roll back on error with a
       plain message ('Could not add to cart — try again'), reconcile
       with server response on success, disable repeat taps in
       flight. Server response is truth; optimistic state is a loan."""),
    _c("fixes", "Pagination and Long-List Fix: never render everything at once",
       "Testify Fix Pattern #20",
       """Unbounded lists (all products/orders) slow first paint,
       break mobile scrolling, overload the API. Fix: server-side
       pagination or cursor infinite scroll with loading indicator
       and end-of-list state, page size 20-50, indexes supporting
       sort order, lazy-loaded images with fixed aspect ratios
       against layout shift, filter state in URL so back restores
       place."""),
    # -- Knowledge packs per check class (2026-12-26) -------------------
    # Method + standard together, retrieved with the finding so the
    # report cites how the check works and what it is judged against.
    _c("fixes", "Knowledge pack: double-submit and duplicate orders",
       "Testify knowledge pack",
       """Method: the Double Clicker double-clicks submit controls and
       watches for duplicate POSTs, duplicate order signals, and
       buttons that stay enabled in flight; Enter-key implicit
       submission and dead controls are probed the same way. Standard:
       idempotency — one user intent, one server effect (Nielsen
       heuristic 5, error prevention). Fix: disable in flight,
       idempotency keys server-side, unique constraint per intent."""),
    _c("fixes", "Knowledge pack: Arabic RTL and bidi isolation",
       "Testify knowledge pack",
       """Method: the RTL Breaker renders Arabic at mobile width,
       checks horizontal overflow, dir inheritance, truncated mixed
       Arabic/English text, and phone/date/number runs without bidi
       isolation. Standard: Unicode bidi algorithm + WCAG 1.3.2
       meaningful sequence. Fix: dir=rtl on Arabic containers,
       dir=ltr or <bdi> around phone numbers and dates, logical CSS
       properties instead of left/right."""),
    _c("fixes", "Knowledge pack: network failure and HTTP 500 handling",
       "Testify knowledge pack",
       """Method: Flaky Network aborts XHR/fetch, then fulfils it with
       HTTP 500, and watches for stuck loading states, uncaught
       errors, and missing user-facing messages or retry. Standard:
       Nielsen heuristic 9 — help users recognise, diagnose, recover
       from errors. Fix: catch every fetch, clear loading in finally,
       plain-language error with a retry action."""),
    _c("fixes", "Knowledge pack: input boundaries and reflected markup",
       "Testify knowledge pack",
       """Method: Input Fuzzer sends negative and zero quantities,
       malformed email/phone/URL, oversized and unicode values, and —
       only on demo/verified domains — an inert markup marker to see
       if search reflects raw HTML. Standard: OWASP input validation;
       validate on server, encode on output. Fix: range checks both
       sides, textContent instead of innerHTML for user input."""),
    _c("fixes", "Knowledge pack: keyboard journey and focus traps",
       "Testify knowledge pack",
       """Method: Impatient Nav tabs through the page recording the
       focus trail; the same element swallowing Tab repeatedly is a
       focus trap. Rapid navigation, back/forward and reload check
       for corrupted state. Standard: WCAG 2.1.1 keyboard, 2.1.2 no
       keyboard trap, 2.4.7 focus visible. Fix: never preventDefault
       Tab outside a modal, and modals return focus on close."""),
    _c("fixes", "Knowledge pack: security headers, cookies, exposed secrets",
       "Testify knowledge pack",
       """Method: the Security Auditor passively reads document
       response headers (CSP, X-Content-Type-Options, Referrer-Policy,
       frame protection, HSTS on HTTPS), Set-Cookie flags (HttpOnly,
       Secure, SameSite), mixed content, and public JavaScript for
       exposed-secret patterns — values never recorded. Standard:
       OWASP ASVS and secure-headers guidance. Fix: set headers at
       the edge, flag cookies, keep secrets server-side."""),
    _c("fixes", "Knowledge pack: broken internal links and entry gates",
       "Testify knowledge pack",
       """Method: discovery follows same-origin links; a followed link
       answering 4xx/5xx is a broken internal link finding, and
       country/language/cookie gates are passed deterministically
       (Egypt, then Arabic) with the choice recorded as repro step 0.
       Standard: Nielsen heuristic 1, visibility of system status.
       Fix: redirect retired URLs, keep the sitemap honest."""),
    _c("fixes", "Knowledge pack: requirement coverage from the PRD",
       "Testify knowledge pack",
       """Method: acceptance criteria are extracted from the owner's
       uploaded documents with structured output, mapped to checks
       that actually executed, and reported pass only when the mapped
       check ran with no matching verified finding, fail on a
       Verified 2/2 match, and not tested otherwise. Standard:
       traceability — absence of evidence is never a pass."""),
]

# Guard the upsert key at import: a duplicated (namespace, title,
# source) in the seed would silently shadow a chunk on every DB.
_keys = [(i["namespace"], i["title"], i["source"]) for i in KNOWLEDGE_SEED]
if len(set(_keys)) != len(_keys):  # pragma: no cover - authoring guard
    raise RuntimeError("duplicate (namespace, title, source) in KNOWLEDGE_SEED")


def seed_standards_if_empty(
    db: Session,
    *,
    embedder: Callable[[list[str]], list[list[float]]] | None = None,
) -> int:
    """Upsert the platform knowledge seed; return rows changed.

    Name/signature kept for ``POST /api/rag/seed`` — it no longer
    only seeds when empty. Keyed by (namespace, title, source) among
    platform rows (user_id IS NULL): new chunks inserted, changed
    chunks updated + re-embedded, duplicate platform rows for a seed
    key removed, user documents never touched. Twice in a row: the
    second call returns 0. ``embedder`` is injectable so tests never
    load the embedding model.
    """
    existing = db.query(RagDocument).filter(RagDocument.user_id.is_(None)).all()
    by_key: dict[tuple[str, str, str], RagDocument] = {}
    duplicates: list[RagDocument] = []
    seed_keys = set(_keys)
    for row in existing:
        key = (row.namespace, row.title, row.source)
        if key not in seed_keys:
            continue  # platform row we do not own; leave it alone
        if key in by_key:
            duplicates.append(row)
        else:
            by_key[key] = row

    # Plan first, embed once, then mutate: an embedding failure
    # leaves the database exactly as it was.
    planned: list[tuple[RagDocument | None, dict[str, Any]]] = []
    for item in KNOWLEDGE_SEED:
        row = by_key.get((item["namespace"], item["title"], item["source"]))
        if row is None:
            planned.append((None, item))
        elif row.content != item["content"]:
            planned.append((row, item))
    if not planned and not duplicates:
        return 0
    vectors: list[list[float]] = []
    if planned:
        vectors = (embedder or embed_texts)(
            [item["content"] for _row, item in planned]
        )
        if len(vectors) != len(planned):
            raise RuntimeError("embedder returned wrong number of vectors")
    try:
        for (row, item), vec in zip(planned, vectors):
            if row is None:
                db.add(RagDocument(
                    user_id=None,
                    namespace=item["namespace"],
                    title=item["title"],
                    source=item["source"],
                    content=item["content"],
                    embedding=vec,
                ))
            else:
                row.content = item["content"]
                row.embedding = vec
        for row in duplicates:
            db.delete(row)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return len(planned)
