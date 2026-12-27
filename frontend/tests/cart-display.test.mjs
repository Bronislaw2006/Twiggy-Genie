import assert from "node:assert/strict";
import test from "node:test";

import {
  formatCartItem,
  formatCartMoney,
  isCartResponse,
} from "../src/app/cart-display.mjs";

test("empty carts render the backend subtotal or a zero fallback", () => {
  assert.equal(
    isCartResponse({ is_empty: true, items: [], subtotal: "0.00" }),
    true,
  );
  assert.equal(formatCartMoney("0.00"), "0.00");
  assert.equal(formatCartMoney(undefined), "0.00");
});

test("cart tool errors are not treated as cart responses", () => {
  assert.equal(isCartResponse({ error: "Restaurant conflict." }), false);
});

test("cart items display name, quantity, unit price, and line total", () => {
  const item = {
    dish_id: "D-test",
    name: "Vada Pav (Special)",
    quantity: 2,
    unit_price: "171.00",
    line_total: "342.00",
    is_eligible: true,
  };

  assert.equal(
    formatCartItem(item),
    "Vada Pav (Special) × 2 · INR 171.00 each · INR 342.00 total",
  );
});
