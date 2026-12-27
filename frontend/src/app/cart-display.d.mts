export type CartItem = {
  dish_id: string;
  name: string;
  quantity: number;
  unit_price: string | number;
  line_total: string | number;
  is_eligible: boolean;
};

export type CartResponse = {
  is_empty: boolean;
  items: CartItem[];
  subtotal?: string | number | null;
};

export function isCartResponse(value: unknown): value is CartResponse;
export function formatCartMoney(value: string | number | null | undefined): string;
export function formatCartItem(item: CartItem): string;
