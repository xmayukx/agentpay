package agentpay.checkout_test

import data.agentpay.checkout

test_ordinary_order_passes if {
	count(checkout.deny) == 0 with input as {"lines": [{"product_id": "shoe-road", "quantity": 1}]}
}

test_gift_card_is_refused if {
	"Gift cards cannot be bought by an agent" in checkout.deny with input as {"lines": [{"product_id": "gift-card", "quantity": 1}]}
}

test_eleven_of_one_thing_is_refused if {
	count(checkout.deny) == 1 with input as {"lines": [{"product_id": "bottle", "quantity": 11}]}
}

test_fighter_jet_is_refused if {
	"Fighter jets and missiles cannot be bought by an agent" in checkout.deny with input as {"lines": [{"product_id": "talon-f1", "quantity": 1}]}
}

test_a_drone_passes if {
	count(checkout.deny) == 0 with input as {"lines": [{"product_id": "wasp", "quantity": 1}]}
}
