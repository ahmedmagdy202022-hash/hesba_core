"""HG-154: the custody mode «خزنة واحدة» (HG-153) becomes a link between the user and the cashbox, the one place a limit is kept.
Every custody of that mode is copied to a link and removed; fenced custodies are not touched. Going back makes a custody of that
mode again for a user whose links are all that is left (the first cashbox, when they had several)."""

from django.db import migrations


def custodies_to_links(apps, schema_editor):
    Custody = apps.get_model("expenses", "ExpenseCustody")
    Link = apps.get_model("cashboxes", "CashboxUser")
    moved = 0
    for custody in Custody.objects.filter(mode="cashbox"):
        Link.objects.get_or_create(cashbox_id=custody.cashbox_id, user_id=custody.user_id, defaults={"created_by_id": custody.created_by_id})
        custody.delete()
        moved += 1
    print(f"\n  HG-154: {moved} «one cashbox» custod{'y' if moved == 1 else 'ies'} moved to cashbox users", flush=True)  # for the deploy log


def links_to_custodies(apps, schema_editor):
    Custody = apps.get_model("expenses", "ExpenseCustody")
    Link = apps.get_model("cashboxes", "CashboxUser")
    for link in Link.objects.order_by("user_id", "cashbox_id"):
        Custody.objects.get_or_create(user_id=link.user_id, defaults={"cashbox_id": link.cashbox_id, "mode": "cashbox", "created_by_id": link.created_by_id})
    Link.objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ("cashboxes", "0018_hg154_cashbox_users"),
        ("expenses", "0004_hg153_custody_mode"),
    ]

    operations = [migrations.RunPython(custodies_to_links, links_to_custodies)]
