"""HG-159: the permission «اعتماد بيانات أصل مشترى» (``fixed_assets.approve_purchase_details``).

Used only when the owner chose «المحاسب» as the one who approves the details of a fixed asset bought on a purchase invoice. It
completes and approves those details on a draft invoice; it does not open the invoice, its payment or its posting. Seeded for
the **owner only**: no existing role gains or loses anything, and the owner adds it to a role if they want someone else to approve.
"""

from django.db import migrations

#: code, Arabic, English, module
PERMISSION = ("fixed_assets.approve_purchase_details", "اعتماد بيانات أصل مشترى", "Approve a purchased asset's details", "purchases")
GRANTED = ("owner",)


def seed(apps, schema_editor):
    Permission = apps.get_model("permissions", "Permission")
    Role = apps.get_model("permissions", "Role")
    RolePermission = apps.get_model("permissions", "RolePermission")
    code, name_ar, name_en, module = PERMISSION
    permission, _ = Permission.objects.update_or_create(code=code, defaults={
        "name_ar": name_ar, "name_en": name_en, "module": module, "is_report_permission": False,
        "is_sensitive_finance": False, "active": True})
    for holder in Role.objects.filter(code__in=GRANTED, is_system_role=True):
        RolePermission.objects.update_or_create(role=holder, permission=permission, defaults={"allow": True})


def unseed(apps, schema_editor):
    Permission = apps.get_model("permissions", "Permission")
    RolePermission = apps.get_model("permissions", "RolePermission")
    RolePermission.objects.filter(permission__code=PERMISSION[0]).delete()
    Permission.objects.filter(code=PERMISSION[0]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("permissions", "0015_hg157_attendance_only_role"),
    ]

    operations = [migrations.RunPython(seed, unseed)]
