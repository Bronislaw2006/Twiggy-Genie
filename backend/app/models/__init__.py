# Importing all models here registers them with Base.metadata.
# Any code that needs the full metadata (Alembic env.py, test fixtures, etc.)
# should import this package rather than individual model modules.
#
# Import order: parent tables before child tables to avoid forward-reference
# issues with any tooling that processes the module graph linearly.

from app.models.user import User
from app.models.web_account import WebAccount
from app.models.mcp_token import MCPToken
from app.models.address import Address
from app.models.restaurant import Restaurant
from app.models.dish import Dish
from app.models.cart import Cart
from app.models.cart_item import CartItem
from app.models.order_confirmation import OrderConfirmation

__all__ = [
    "User",
    "WebAccount",
    "MCPToken",
    "Address",
    "Restaurant",
    "Dish",
    "Cart",
    "CartItem",
    "OrderConfirmation",
]
