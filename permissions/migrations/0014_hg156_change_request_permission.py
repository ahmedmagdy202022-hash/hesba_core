"""HG-156: the permission «طلب تعديل» (``change_requests.submit``): a user who holds it sees the request button on every screen.

Seeded for the **owner only**. The owner turns it on for anyone else by giving them a role that holds it (a role of their own,
«الأدوار»); nobody hands out a permission they do not hold, so the manager and the other seeded roles have it off until the
owner decides. It lets its holder write a request to the team; it opens no data and changes none. The module is an existing
one (``settings``), so no field's choices change.
"""

from django.db import migrations

#: code, Arabic, English, module
PERMISSION = ("change_requests.submit", "طلب تعديل: يكتب طلب تعديل من أي شاشة", "Request a change from any screen", "settings")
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
        ("permissions", "0013_hg140_production_worker"),
    ]

    operations = [migrations.RunPython(seed, unseed)]
