# House rules for what an agent may buy, on top of the limits the user signed.
# They can only refuse.
package agentpay.checkout

deny contains "Gift cards cannot be bought by an agent" if {
	some line in input.lines
	line.product_id == "gift-card"
}

deny contains msg if {
	some line in input.lines
	line.quantity > 10
	msg := sprintf("No more than 10 of one product: %s", [line.product_id])
}
