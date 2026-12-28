"""Draws the README's diagrams as SVG, in the project's colours: python docs/diagrams/draw.py"""

from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).parent
NIGHT, STEEL, BONE, SMOKE = "#0a0a0a", "#141414", "#f2f2f0", "#9a9a96"
HAZARD, PAID, WAIT, NO, EDGE = "#f5c518", "#7fd1a4", "#e8b45a", "#ef8a8a", "#5c5c58"
FONT = "Archivo, 'Helvetica Neue', Arial, sans-serif"


class Drawing:
    def __init__(self, width: int, height: int, about: str):
        self.width, self.height, self.about = width, height, about
        self.parts: list[str] = []

    def text(self, x, y, words, size=13, color=SMOKE, anchor="start", bold=False):
        weight = ' font-weight="600" font-stretch="125%"' if bold else ""
        self.parts.append(
            f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" text-anchor="{anchor}"'
            f"{weight}>{escape(words)}</text>"
        )

    def rect(self, x, y, w, h, stroke="#3a3a3a", fill=STEEL, sw=1, dash=False):
        dashed = ' stroke-dasharray="6 5"' if dash else ""
        self.parts.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="{sw}"{dashed}/>'
        )

    def box(self, x, y, w, title, *lines, stroke="#3a3a3a", h=None):
        h = h or 40 + 18 * len(lines)
        self.rect(x, y, w, h, stroke=stroke, sw=2 if stroke != "#3a3a3a" else 1)
        self.text(x + 14, y + 27, title, 15, BONE, bold=True)
        for number, line in enumerate(lines):
            self.text(x + 14, y + 47 + 18 * number, line, 12)

    def arrow(self, *points, color=EDGE, dash=False):
        path = "M" + " L".join(f"{x} {y}" for x, y in points)
        dashed = ' stroke-dasharray="6 5"' if dash else ""
        self.parts.append(
            f'<path d="{path}" fill="none" stroke="{color}" stroke-width="1.5"{dashed} '
            f'marker-end="url(#{color[1:]})"/>'
        )

    def save(self, name: str):
        heads = "".join(
            f'<marker id="{c[1:]}" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="8" '
            f'markerHeight="8" orient="auto"><path d="M0 0l8 4-8 4z" fill="{c}"/></marker>'
            for c in (EDGE, PAID, WAIT, NO, HAZARD)
        )
        (OUT / f"{name}.svg").write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.width} {self.height}" '
            f'width="{self.width}" height="{self.height}" font-family="{FONT}" role="img" '
            f'aria-label="{escape(self.about)}"><defs>{heads}</defs>'
            f'<rect width="100%" height="100%" fill="{NIGHT}"/>{"".join(self.parts)}</svg>\n',
            encoding="utf-8",
        )


def sequence(name, about, actors, steps, width=1000):
    """actors: (name, under it). steps: (from, to, words[, color]) or a note: (words, color)."""
    height = 110 + 46 * len(steps) + 20
    d = Drawing(width, height, about)
    gap = width / len(actors)
    at = {actor: gap * (i + 0.5) for i, (actor, _) in enumerate(actors)}
    for actor, sub in actors:
        x, w = at[actor], min(gap - 16, 170)
        d.parts.append(
            f'<path d="M{x} 78V{height - 12}" stroke="#2e2e2e" stroke-width="1" fill="none"/>'
        )
        d.rect(x - w / 2, 18, w, 58, stroke=HAZARD if actor == "Guard" else "#3a3a3a")
        d.text(x, 43, actor, 14, BONE, "middle", bold=True)
        d.text(x, 63, sub, 11, anchor="middle")
    y = 118
    for step in steps:
        if len(step) == 2:  # a note across the diagram
            words, color = step
            d.rect(20, y - 22, width - 40, 30, stroke=color, fill=NIGHT)
            d.text(width / 2, y - 2, words, 12, color, "middle")
        else:
            start, end, words, *rest = step
            color = rest[0] if rest else EDGE
            label = BONE if color == EDGE else color
            if start == end:
                x = at[start]
                d.arrow((x, y - 12), (x + 34, y - 12), (x + 34, y + 8), (x + 4, y + 8), color=color)
                left = x > width - 300
                d.text(
                    x - 10 if left else x + 44, y + 2, words, 12, label, "end" if left else "start"
                )
            else:
                d.arrow((at[start], y), (at[end], y), color=color)
                d.text((at[start] + at[end]) / 2, y - 7, words, 12, label, "middle")
        y += 46
    d.save(name)


def architecture():
    d = Drawing(1100, 620, "AgentPay's services and how they talk to each other")
    d.box(30, 30, 190, "Your browser", "signing key that", "cannot be exported")
    d.box(330, 30, 190, "Web app", "Next.js, :3000", "the store and the pages")
    d.box(30, 250, 190, "Chat server", "Claude picks the tools", "no payment key")
    d.box(330, 250, 190, "Shop", "FastAPI, :8100", "products, carts, orders")
    d.rect(645, 12, 230, 440, stroke=HAZARD, fill=NIGHT, dash=True)
    d.box(
        660,
        30,
        200,
        "Guard: your API",
        ":8200, sign-in, limits,",
        "approvals, orders",
        stroke=HAZARD,
    )
    d.box(
        660,
        190,
        200,
        "Guard: checkout",
        ":8201, the only thing",
        "the agent may ask",
        stroke=HAZARD,
    )
    d.box(
        660,
        350,
        200,
        "Guard: worker",
        "finishes approved and",
        "interrupted payments",
        stroke=HAZARD,
    )
    d.box(920, 270, 160, "Conduit", "payments API", "test money only")
    d.box(330, 470, 190, "Shop database", "Postgres")
    d.box(660, 470, 200, "Guard database", "Postgres: limits, orders,", "audit chain")
    d.box(920, 30, 160, "OPA", "house rules that", "can only refuse")
    d.box(920, 470, 160, "Checkpoints", "signed audit hashes,", "outside the database")
    d.arrow((220, 66), (330, 66))
    d.text(230, 56, "pages")
    d.arrow((520, 66), (660, 66))
    d.text(534, 56, "a short list of calls")
    d.arrow((330, 100), (260, 100), (260, 270), (220, 270))
    d.text(268, 190, "chat")
    d.arrow((425, 106), (425, 250))
    d.text(433, 190, "catalogue")
    d.arrow((220, 310), (330, 310))
    d.text(228, 300, "find, fill cart")
    d.arrow((125, 326), (125, 420), (600, 420), (600, 230), (660, 230))
    d.text(140, 440, "asks to check out: a cart and a limit, never a price", 12, BONE)
    d.arrow((660, 260), (560, 260), (560, 290), (520, 290))
    d.text(532, 234, "lock price,")
    d.text(532, 250, "mark paid")
    d.arrow((860, 230), (890, 230), (890, 296), (920, 296), color=PAID)
    d.arrow((860, 390), (890, 390), (890, 326), (920, 326), color=PAID)
    d.text(900, 254, "pays", 12, PAID)
    d.arrow((425, 326), (425, 470))
    d.arrow((760, 452), (760, 470))
    d.arrow((860, 200), (880, 200), (880, 96), (920, 96))
    d.arrow((860, 66), (920, 66))
    d.arrow((875, 430), (898, 430), (898, 506), (920, 506))
    d.text(
        30,
        576,
        "Yellow: the Guard, ordinary code with no model in it. "
        "Its services share one database and audit log.",
    )
    d.text(30, 598, "Green: money moves.")
    d.save("architecture")


def purchase():
    sequence(
        "purchase",
        "One purchase within the limit, from the chat to a captured payment",
        [
            ("You", "browser"),
            ("Agent", "Claude"),
            ("Shop", "carts and prices"),
            ("Guard", "rules and payment"),
            ("Conduit", "test money"),
        ],
        [
            ("You", "Agent", "“Buy one Wasp”"),
            ("Agent", "Shop", "search, add to cart"),
            ("Agent", "Guard", "check out this cart under limit L"),
            ("Guard", "Shop", "lock the cart: fix contents and price"),
            ("Guard", "Guard", "signature, expiry, shop, budget, house rules"),
            ("Guard", "Guard", "reserve the money, write the audit entry"),
            ("Guard", "Conduit", "create payment (idempotency key from the cart)", PAID),
            ("Guard", "Conduit", "ask how it stands, then capture", PAID),
            ("Guard", "Shop", "mark the order paid"),
            ("Guard", "Agent", "paid", PAID),
            ("Agent", "You", "“Bought, $4,800”"),
        ],
    )


def approval():
    sequence(
        "approval",
        "An order over the per-order limit waits until your browser signs a yes",
        [
            ("You", "browser"),
            ("Agent", "Claude"),
            ("Guard", "rules and payment"),
            ("Worker", "part of the Guard"),
            ("Conduit", "test money"),
        ],
        [
            ("Agent", "Guard", "check out a $265,000 cart"),
            ("Guard", "Agent", "approval needed: over $250,000 for one order", WAIT),
            ("You", "Guard", "what is waiting?"),
            ("Guard", "You", "exact items, total and content hash"),
            ("You", "You", "sign that order with your key"),
            ("You", "Guard", "signed approval", WAIT),
            ("Guard", "Guard", "verify, reserve, record"),
            ("Worker", "Guard", "picks it up within seconds"),
            ("Worker", "Conduit", "create and capture", PAID),
            ("An approval lifts only the per-order limit, works once, and expires.", WAIT),
        ],
    )


def states():
    d = Drawing(1000, 430, "The states an order can be in")
    d.box(30, 180, 170, "asked", "the agent's request", h=64)
    d.box(330, 40, 200, "approval needed", "over one order's limit", stroke=WAIT, h=64)
    d.box(330, 180, 200, "reserved", "budget is held", stroke=HAZARD, h=64)
    d.box(330, 330, 200, "refused", "with the reasons", stroke=NO, h=64)
    d.box(760, 180, 210, "paid", "money captured", stroke=PAID, h=64)
    d.box(760, 40, 210, "rejected", "you said no", stroke=NO, h=64)
    d.box(760, 330, 210, "failed", "budget is free again", stroke=NO, h=64)
    d.arrow((200, 212), (330, 212), color=HAZARD)
    d.text(215, 202, "within limits")
    d.arrow((115, 180), (115, 72), (330, 72), color=WAIT)
    d.text(130, 62, "over per-order limit")
    d.arrow((115, 244), (115, 362), (330, 362), color=NO)
    d.text(130, 352, "budget, shop or rule")
    d.arrow((430, 104), (430, 180), color=WAIT)
    d.text(440, 147, "your signed yes")
    d.arrow((530, 72), (760, 72), color=NO)
    d.text(590, 62, "your no")
    d.arrow((530, 212), (760, 212), color=PAID)
    d.text(580, 202, "Conduit captured it")
    d.arrow((530, 232), (640, 232), (640, 362), (760, 362), color=NO)
    d.text(650, 284, "declined, canceled,")
    d.text(650, 301, "or no longer allowed")
    d.text(
        30,
        418,
        "Asking again re-checks an order that was refused or is still waiting. "
        "Reserved and paid orders hold budget.",
    )
    d.save("order-states")


def boundaries():
    d = Drawing(1100, 500, "Who holds which key, and what the agent cannot reach")
    for x, title, color in (
        (20, "Yours", BONE),
        (290, "Can only ask", WAIT),
        (600, "Decides and pays", HAZARD),
        (900, "Moves money", PAID),
    ):
        d.text(x, 34, title, 16, color, bold=True)
    d.rect(20, 50, 230, 380, fill=NIGHT, dash=True)
    d.rect(290, 50, 260, 380, stroke=WAIT, fill=NIGHT, dash=True)
    d.rect(600, 50, 260, 380, stroke=HAZARD, fill=NIGHT, dash=True)
    d.rect(900, 50, 180, 380, stroke=PAID, fill=NIGHT, dash=True)
    d.box(35, 70, 200, "Signing key", "made in your browser;", "never leaves it")
    d.box(35, 180, 200, "Password", "opens your API on the", "Guard, not the agent's")
    d.box(
        305,
        70,
        230,
        "Agent and chat server",
        "shop agent key: fill carts",
        "guard agent key: ask",
        "model sign-in",
        "chat ticket key",
    )
    d.box(305, 220, 230, "A product page", "untrusted text the model", "reads; may carry orders")
    d.box(
        615,
        70,
        230,
        "Guard",
        "shop guard key: fix prices",
        "Conduit key: pay",
        "audit key: sign the log",
        stroke=HAZARD,
    )
    d.box(615, 220, 230, "Guard database", "for the Guard only;", "not published in the demo")
    d.box(915, 70, 150, "Conduit", "accepts only", "the Guard's key", stroke=PAID)
    d.arrow((535, 130), (615, 130), color=WAIT)
    d.text(575, 120, "ask", 12, WAIT, "middle")
    d.arrow((845, 130), (915, 130), color=PAID)
    d.text(880, 120, "pay", 12, PAID, "middle")
    d.text(305, 355, "Has no password, signing key,", 13, NO)
    d.text(305, 375, "Conduit key or database.", 13, NO)
    d.text(
        20,
        462,
        "On Linux, separate Docker networks also fence the chat server off. Docker "
        "Desktop lets any container reach published ports,",
    )
    d.text(
        20,
        482,
        "so there the protection is the missing keys and passwords, "
        "and the demo publishes no database.",
    )
    d.save("boundaries")


def recovery():
    sequence(
        "recovery",
        "Conduit stops answering in the middle of a purchase, and the money is taken once",
        [
            ("Agent", "Claude"),
            ("Guard", "rules and payment"),
            ("Worker", "part of the Guard"),
            ("Conduit", "test money"),
        ],
        [
            ("Agent", "Guard", "check out"),
            ("Guard", "Guard", "reserve, record"),
            ("Guard", "Conduit", "create payment, key K"),
            ("Conduit does not answer. Did money move? Unknown, so the reservation stays.", NO),
            ("Guard", "Agent", "reserved", WAIT),
            ("Worker", "Worker", "retry with growing delays, at most 5 minutes apart"),
            ("Conduit is back.", PAID),
            ("Worker", "Conduit", "create payment, the same key K", PAID),
            ("Conduit", "Worker", "the same payment, never a second one", PAID),
            ("Worker", "Conduit", "capture, once", PAID),
        ],
    )


def telemetry():
    d = Drawing(1100, 430, "How metrics and traces get from the services to the screens")
    names = [
        ("Shop", ":8100"),
        ("Guard: your API", ":8200"),
        ("Guard: checkout", ":8201"),
        ("Guard: worker", ":9100"),
        ("Chat server", ":8300"),
        ("Conduit", ":8000"),
    ]
    for i, (name, port) in enumerate(names):
        d.box(30, 20 + i * 66, 220, name, h=52, stroke=HAZARD if "Guard" in name else "#3a3a3a")
        d.text(236, 52 + i * 66, port, 12, anchor="end")
        d.arrow((250, 38 + i * 66), (330, 38 + i * 66), (380, 100), (440, 100))
        d.arrow((250, 56 + i * 66), (300, 56 + i * 66), (380, 320), (440, 320), color=HAZARD)
    d.box(440, 66, 220, "Prometheus", "reads /metrics every 5 s", ":9090")
    d.box(440, 286, 220, "Jaeger", "receives OTLP traces", ":16686")
    d.box(840, 66, 230, "Grafana", "the dashboard", ":3001")
    d.arrow((840, 105), (660, 105))
    d.text(750, 95, "queries", anchor="middle")
    d.arrow((955, 142), (955, 320), (660, 320), color=EDGE, dash=True)
    d.text(810, 310, "trace search", anchor="middle")
    d.text(440, 185, "Grey: numbers, pulled by Prometheus.")
    d.text(440, 207, "Yellow: traces, sent by each service.", 13, HAZARD)
    d.text(440, 229, "Paid at once: one trace, chat to Conduit.")
    d.save("telemetry")


for draw in (architecture, purchase, approval, states, boundaries, recovery, telemetry):
    draw()
