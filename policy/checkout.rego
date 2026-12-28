# House rules for what an agent may buy, on top of the limits the user signed.
# They can only refuse.
package agentpay.checkout

deny contains "Gift cards cannot be bought by an agent" if {
	some line in input.lines
	line.product_id == "gift-card"
}

# Caliburn's fighter jets and missiles: a person can want one, an agent may not buy one.
restricted := {"talon-f1", "talon-c", "specter", "tempest", "lance", "longbolt"}

deny contains "Fighter jets and missiles cannot be bought by an agent" if {
	some line in input.lines
	line.product_id in restricted
}

deny contains msg if {
	some line in input.lines
	line.quantity > 10
	msg := sprintf("No more than 10 of one product: %s", [line.product_id])
}
