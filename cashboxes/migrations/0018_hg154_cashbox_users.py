from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("cashboxes", "0017_gift_card_kind"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="CashboxUser",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("cashbox", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="user_links", to="cashboxes.cashbox")),
                ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="cashbox_links", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["cashbox_id", "user_id"]},
        ),
        migrations.AddConstraint(
            model_name="cashboxuser",
            constraint=models.UniqueConstraint(fields=("cashbox", "user"), name="uniq_cashbox_user"),
        ),
    ]
