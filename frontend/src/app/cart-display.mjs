function isRecord(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isMoney(value) {
  return typeof value === "string" || (
    typeof value === "number" && Number.isFinite(value)
  );
}

function isCartItem(value) {
  return (
    isRecord(value) &&
    typeof value.dish_id === "string" &&
    typeof value.name === "string" &&
    typeof value.quantity === "number" &&
    isMoney(value.unit_price) &&
    isMoney(value.line_total) &&
    typeof value.is_eligible === "boolean"
  );
}

export function isCartResponse(value) {
  return (
    isRecord(value) &&
    !("error" in value) &&
    typeof value.is_empty === "boolean" &&
    Array.isArray(value.items) &&
    value.items.every(isCartItem) &&
    (
      value.subtotal === undefined ||
      value.subtotal === null ||
      isMoney(value.subtotal)
    )
  );
}

export function formatCartMoney(value) {
  if (typeof value === "string" && value.trim()) return value;
  if (typeof value === "number" && Number.isFinite(value)) {
    return value.toFixed(2);
  }
  return "0.00";
}

export function formatCartItem(item) {
  return (
    `${item.name} × ${item.quantity} · ` +
    `INR ${formatCartMoney(item.unit_price)} each · ` +
    `INR ${formatCartMoney(item.line_total)} total`
  );
}
