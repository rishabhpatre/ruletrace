from .policy import UNKNOWN_EXPIRY_HOURS, CONFIRMED_EXPIRY_HOURS
from .classification import classify_lead

def expiry_hours(lead_type):
    if lead_type == "unknown":
        return UNKNOWN_EXPIRY_HOURS
    return CONFIRMED_EXPIRY_HOURS

def process_lead(order_quantity, business_confirmed):
    lead_type = classify_lead(order_quantity, business_confirmed)
    return {"type": lead_type, "expiry_hours": expiry_hours(lead_type)}
