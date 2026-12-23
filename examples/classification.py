from .policy import WHOLESALE_MINIMUM, RETAIL_MAXIMUM

def classify_lead(order_quantity, business_confirmed):
    if business_confirmed and order_quantity >= WHOLESALE_MINIMUM:
        return "wholesale"
    if order_quantity <= RETAIL_MAXIMUM:
        return "retail"
    return "unknown"
