"""R-BUTCHER-001: «نسخة المطبخ», which dishes go to the kitchen and whether the counter prints the ticket by itself.

Three settings, kept in ``settings_core.SystemSetting`` (no schema):

* ``restaurant.no_kitchen_items``: a JSON list of item ids that do NOT go to the kitchen (a kilo of meat the butcher weighs
  and wraps, a bottle of water). Empty or missing: everything goes, as before;
* ``restaurant.auto_print_kitchen``: print the kitchen ticket by itself after «ادفع وابعت للمطبخ» (missing = ON);
* ``restaurant.auto_print_receipt``: the same for the receipt (missing = OFF).

The rule that keeps the accounting untouched: ``services.send_to_kitchen`` is NOT changed. A no-kitchen dish is still sent (its
line still gets its ticket, so pay, close, void and merge behave exactly as before). The setting only decides what is SHOWN: the
printed ticket and the kitchen screen leave out those dishes (with their add-ons), and a ticket left with no dish at all is neither
printed nor shown (and the counter does not print it by itself). Read on every screen, so changing the list changes the next
print, with nothing to migrate.
"""

import json

from django.db.models import Exists, OuterRef

from audit.models import AuditEventType, AuditLog

ITEMS_KEY = "restaurant.no_kitchen_items"
KITCHEN_KEY = "restaurant.auto_print_kitchen"
RECEIPT_KEY = "restaurant.auto_print_receipt"
#: A sane ceiling on the list, so one bad save cannot grow a setting without end.
MAX_IDS = 2000


def _raw(key):
    from settings_core.models import SystemSetting

    return SystemSetting.objects.filter(key=key, active=True).values_list("value", flat=True).first()


def _save(key, value, data_type, description):
    from settings_core.models import SystemSetting

    SystemSetting.objects.update_or_create(key=key, defaults={"value": value, "data_type": data_type, "active": True, "description": description})


def no_kitchen_ids():
    """The item ids that do not go to the kitchen, as a set (empty when the setting was never saved or is not a list)."""

    try:
        ids = json.loads(_raw(ITEMS_KEY) or "[]")
    except ValueError:
        return set()
    return {int(one) for one in ids if isinstance(one, int) or str(one).isdigit()} if isinstance(ids, list) else set()


def auto_print_kitchen():
    return (_raw(KITCHEN_KEY) or "1") != "0"  # on until someone switches it off


def auto_print_receipt():
    return _raw(RECEIPT_KEY) == "1"  # off until someone switches it on


def save(no_kitchen, kitchen_on, receipt_on, user):
    """Save the three settings together and leave one audit entry with what changed."""

    from settings_core.models import SystemSetting

    before = {"no_kitchen": sorted(no_kitchen_ids()), "auto_print_kitchen": auto_print_kitchen(), "auto_print_receipt": auto_print_receipt()}
    ids = sorted({int(one) for one in no_kitchen})[:MAX_IDS]
    _save(ITEMS_KEY, json.dumps(ids), SystemSetting.DataType.JSON, "R-BUTCHER-001: item ids that do not go to the kitchen (left off its ticket and screen).")
    _save(KITCHEN_KEY, "1" if kitchen_on else "0", SystemSetting.DataType.BOOLEAN, "R-BUTCHER-001: print the kitchen ticket by itself after the counter's pay-and-send.")
    _save(RECEIPT_KEY, "1" if receipt_on else "0", SystemSetting.DataType.BOOLEAN, "R-BUTCHER-001: print the receipt by itself after the counter's pay-and-send.")
    after = {"no_kitchen": ids, "auto_print_kitchen": bool(kitchen_on), "auto_print_receipt": bool(receipt_on)}
    AuditLog.objects.create(event_type=AuditEventType.UPDATE, actor=user, module="restaurant", action="save_kitchen_copy",
                            object_type="settings_core.SystemSetting", object_id=ITEMS_KEY, before_data=before, after_data=after)
    return after


# --- what a ticket shows --------------------------------------------------------------------------------------------------

def has_kitchen_dish(ticket, skip=None):
    """True when the ticket holds at least one dish (an add-on never counts on its own) the kitchen is to see."""

    skip = no_kitchen_ids() if skip is None else skip
    lines = ticket.lines.filter(parent__isnull=True)
    return lines.exclude(item_id__in=skip).exists() if skip else lines.exists()


def printable(tickets, skip=None):
    """True when any of ``tickets`` has something to print."""

    skip = no_kitchen_ids() if skip is None else skip
    return any(has_kitchen_dish(ticket, skip) for ticket in tickets)


def only_kitchen(queryset, skip=None):
    """``queryset`` of KitchenTicket narrowed to the tickets that hold a dish for the kitchen (unchanged when nothing is off the kitchen)."""

    from .models import OrderLine

    skip = no_kitchen_ids() if skip is None else skip
    if not skip:
        return queryset
    return queryset.filter(Exists(OrderLine.objects.filter(ticket=OuterRef("pk"), parent__isnull=True).exclude(item_id__in=skip)))


def is_off(line, skip):
    """A dish the kitchen does not see. An add-on follows its dish, so it is judged with it (callers pass dishes)."""

    return line.item_id in skip
