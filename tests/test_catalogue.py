import re
from pathlib import Path

from agentpay.shop.seed import PRODUCTS

RULES = Path(__file__).parent.parent / "policy" / "checkout.rego"


def test_every_jet_and_missile_is_restricted_and_nothing_else_is():
    listed = re.search(r"restricted := \{(.*?)\}", RULES.read_text()).group(1)
    restricted = set(re.findall(r'"([^"]+)"', listed))
    assert restricted == {p[0] for p in PRODUCTS if p[4] in ("Fighter jets", "Missiles")}


def test_the_catalogue_can_be_charged():
    assert len({p[0] for p in PRODUCTS}) == len(PRODUCTS) == 20
    assert len(PRODUCTS) <= 50  # the web app shows one page of the shop's answer
    assert all(0 < p[3] <= 99_999_999 for p in PRODUCTS)  # Stripe's largest charge
